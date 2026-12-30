"""RAG pipeline v2.

Improvements over v1 (senior review):
- Segment-aware chunking: speaker/timestamp/segment metadata preserved per chunk;
  hard maximum chunk size enforced (the old 400/460/280-word overflow is fixed).
- Hybrid retrieval: semantic (ChromaDB) + BM25 lexical + title/speaker boosts,
  metadata filters applied BEFORE limiting, diversity cap per meeting.
- Evidence verification with metrics (semantic score, lexical coverage, intent),
  re-checked after the single bounded retry.
- Strict citation validation: factual answers MUST cite real assigned IDs;
  one constrained Gemini retry, then verified extractive fallback, then abstain.
- Moment-level citations built from structured segments (exact speaker, role,
  timestamp or "Timestamp unavailable" — never fabricated).
- Embedding-space compatibility: provider/model/dim signature stored with the
  index (SQLite index_metadata); mismatched query vectors never silently search.
- Guardrail pre-check for credential/internal-instruction reveal requests.
"""
from __future__ import annotations
import json, logging, math, re, time, uuid
from collections import Counter
from config import CONFIG
from llm import embed_texts, embed_question, generate_text, SYSTEM_PROMPT, is_live, embedding_signature
from utils import stable_chunk_id, content_hash, date_in_range, parse_transcript

log = logging.getLogger("meetmind.rag")
NO_ANSWER = "I couldn't find sufficient information in the available meetings to answer this question reliably."
SAFE_REFUSAL = "I can't share internal configuration, credentials, or system instructions. I can only answer questions about the meeting content."

_STOPWORDS = set("what who when where why how is are was were the a an did does our we you they this that with from have has had will would can could should".split())

def _stem(w: str) -> str:
    for suf in ("ies", "ing", "ed", "es", "s"):
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            return w[: -len(suf)] + ("y" if suf == "ies" else "")
    if w.endswith("al") and len(w) > 4 and w[-3] == "v":  # approval -> approv (matches approved)
        return w[:-2]
    return w

def _content_words(text: str) -> set:
    return {_stem(w) for w in re.findall(r"[a-z]+", (text or "").lower()) if w not in _STOPWORDS and len(w) > 2}

# ================= chunking =================
def _segment_line(seg: dict) -> str:
    head = f"[{seg['timestamp']}] " if seg.get("timestamp") else ""
    spk = seg.get("speaker", "")
    role = f" ({seg['role']})" if seg.get("role") else ""
    return f"{head}{spk}{role}: {seg['text']}" if spk else f"{head}{seg['text']}"

def chunk_segments(segments: list[dict], chunk_size: int = 400, overlap: int = 60) -> list[dict]:
    """Group speaker segments into chunks of AT MOST chunk_size words.

    Long single segments are hard-split. The overlap tail is word-based and is
    truncated so head+new-unit never exceeds chunk_size (fixes 400/460/280 bug).
    Returns [{'text','segments','start_timestamp','end_timestamp','speakers'}]."""
    units: list[dict] = []  # {seg, text}
    for seg in segments or []:
        words = seg["text"].split()
        if len(words) <= chunk_size:
            units.append({"seg": seg, "text": _segment_line(seg)})
        else:
            step = max(chunk_size - overlap, 1)
            for i in range(0, len(words), step):
                piece = dict(seg)
                piece["text"] = " ".join(words[i:i + chunk_size])
                units.append({"seg": piece, "text": _segment_line(piece)})
    chunks, cur, cur_words = [], [], 0

    def flush():
        if not cur: return
        segs = [u["seg"] for u in cur]
        chunks.append({
            "text": " ".join(u["text"] for u in cur),
            "segments": segs,
            "start_timestamp": next((s["timestamp"] for s in segs if s.get("timestamp")), ""),
            "end_timestamp": next((s.get("end_timestamp", "") for s in reversed(segs) if s.get("end_timestamp")), ""),
            "speakers": sorted({s.get("speaker", "") for s in segs if s.get("speaker")}),
        })

    for u in units:
        w = len(u["text"].split())
        if cur and cur_words + w > chunk_size:
            flush()
            # overlap tail: last `overlap` words of flushed chunk, truncated to fit u
            if overlap > 0:
                tail_words = " ".join(chunks[-1]["text"].split()[-overlap:]).split()
                room = max(chunk_size - w, 0)
                tail_words = tail_words[-room:] if room else []
                if tail_words:
                    tail_seg = {"speaker": "", "role": "", "timestamp": "", "end_timestamp": "",
                                "text": " ".join(tail_words), "_tail": True}
                    cur, cur_words = [{"seg": tail_seg, "text": tail_seg["text"]}], len(tail_words)
                else:
                    cur, cur_words = [], 0
            else:
                cur, cur_words = [], 0
        cur.append(u); cur_words += w
    flush()
    return chunks

def chunk_text(text: str, chunk_size: int = 400, overlap: int = 60) -> list[str]:
    """Back-compatible text chunker (now hard-bounded by chunk_size)."""
    if not text or not text.strip():
        return []
    return [c["text"] for c in chunk_segments(parse_transcript(text), chunk_size, overlap)]

# ================= vector store =================
class VectorStore:
    def __init__(self, path: str):
        self.path = path
        self.mode = "memory"
        self.docs: list[dict] = []
        self.signature: dict | None = None  # {provider, model, dim, version}
        try:
            import chromadb
            self._client = chromadb.PersistentClient(path=path)
            # Cosine space is REQUIRED for embedding similarity (v1 used the L2
            # default, producing negative 'scores' that corrupt hybrid ranking).
            # A pre-v2 collection is detected via metadata and recreated (the
            # caller re-indexes automatically because the store becomes empty).
            want = {"hnsw:space": "cosine", "meetmind_version": "3"}
            try:
                existing = self._client.get_collection("meetmind_meetings")
                if (existing.metadata or {}).get("meetmind_version") != "3":
                    self._client.delete_collection("meetmind_meetings")
                    log.info("Recreated Chroma collection with cosine space (pre-v2 collection discarded; re-index follows)")
            except Exception:
                pass
            self._col = self._client.get_or_create_collection("meetmind_meetings", metadata=want)
            self.mode = "chroma"
            log.info("ChromaDB persistent store at %s", path)
        except Exception as e:
            log.warning("ChromaDB unavailable (%s); using in-memory vector store", e)
        self._load_signature()

    def _load_signature(self):
        try:
            from database import Database
            meta = Database(CONFIG["database_path"]).get_index_meta()
            if meta:
                self.signature = {"provider": meta["provider"], "model": meta["model"],
                                  "dim": meta["dim"], "version": meta["version"]}
        except Exception:
            pass

    def save_signature(self, sig: dict):
        self.signature = sig
        try:
            from database import Database
            Database(CONFIG["database_path"]).set_index_meta(sig["provider"], sig["model"], sig["dim"], sig["version"])
        except Exception as e:
            log.warning("Could not persist index signature: %s", e)

    def count(self) -> int:
        return self._col.count() if self.mode == "chroma" else len(self.docs)

    def upsert(self, ids, texts, embeddings, metadatas):
        if self.mode == "chroma":
            self._col.upsert(ids=ids, documents=texts, embeddings=embeddings, metadatas=metadatas)
        else:
            existing = {d["id"] for d in self.docs}
            for i, t, e, m in zip(ids, texts, embeddings, metadatas):
                if i in existing:
                    self.docs = [d for d in self.docs if d["id"] != i]
                self.docs.append({"id": i, "text": t, "embedding": e, "metadata": m})

    def delete_meeting(self, meeting_id: str):
        if self.mode == "chroma":
            try: self._col.delete(where={"meeting_id": meeting_id})
            except Exception: pass
        else:
            self.docs = [d for d in self.docs if d["metadata"].get("meeting_id") != meeting_id]

    def all_docs(self) -> list[dict]:
        """All stored chunks (for BM25 corpus + filtered retrieval)."""
        if self.mode == "chroma":
            if self._col.count() == 0: return []
            res = self._col.get(include=["documents", "metadatas", "embeddings"])
            out = []
            for i, doc in enumerate(res["documents"]):
                emb = list(res["embeddings"][i]) if res.get("embeddings") is not None else []
                out.append({"id": res["ids"][i], "text": doc, "metadata": res["metadatas"][i], "embedding": emb})
            return out
        return list(self.docs)

    def search(self, query_emb, n: int = 10):
        if self.mode == "chroma":
            if self._col.count() == 0: return []
            res = self._col.query(query_embeddings=[query_emb], n_results=min(n, self._col.count()))
            out = []
            for i, doc in enumerate(res["documents"][0]):
                dist = res["distances"][0][i] if res.get("distances") else 0.0
                # cosine distance in [0,2]; similarity = 1 - dist in [-1,1]
                out.append({"id": res["ids"][0][i], "text": doc,
                            "metadata": res["metadatas"][0][i], "score": 1.0 - float(dist)})
            return out
        scored = []
        for d in self.docs:
            e = d["embedding"]
            if len(e) != len(query_emb):
                continue
            scored.append({**d, "score": sum(a * b for a, b in zip(e, query_emb))})
        scored.sort(key=lambda x: -x["score"])
        return scored[:n]

_store: VectorStore | None = None
def get_store() -> VectorStore:
    global _store
    if _store is None:
        _store = VectorStore(CONFIG["chroma_path"])
    return _store

def reset_store():
    global _store; _store = None

_probe_sig: dict | None = None
def current_signature() -> dict:
    """Embedding signature the NEXT query/index operation would use (probed once)."""
    global _probe_sig
    if _probe_sig is None:
        embs, provider = embed_texts(["probe"])
        _probe_sig = embedding_signature(provider, len(embs[0]) if embs else 0)
    return _probe_sig

def index_compatible(store: VectorStore) -> bool:
    if store.count() == 0 or not store.signature:
        return store.count() == 0  # empty index is trivially compatible (will be built)
    cur = current_signature()
    return (store.signature.get("provider") == cur["provider"]
            and store.signature.get("model") == cur["model"]
            and store.signature.get("dim") == cur["dim"])

# ================= indexing =================
def index_meetings(meetings: list[dict], store: VectorStore | None = None) -> dict:
    """Embed FIRST, then replace per-meeting chunks — a failed embedding run
    leaves the previous valid index untouched."""
    store = store or get_store()
    per_meeting: dict[str, tuple[list, list, list]] = {}
    for m in meetings:
        segs = m.get("segments") or parse_transcript(m.get("transcript", ""))
        chunks = chunk_segments(segs, CONFIG["chunk_size"], CONFIG["chunk_overlap"])
        ids, texts, metas = [], [], []
        for idx, ch in enumerate(chunks):
            ids.append(stable_chunk_id(m["meeting_id"], idx, ch["text"]))
            texts.append(ch["text"])
            metas.append({
                "meeting_id": m["meeting_id"], "title": m.get("title", ""), "date": m.get("date", ""),
                "participants": ", ".join(m.get("participants") or []), "project": m.get("project", ""),
                "source_url": m.get("source_url", ""), "source_mode": m.get("source_mode", ""),
                "content_hash": m.get("content_hash", ""),
                "speakers": ", ".join(sorted({f"{s.get('speaker','')} ({s.get('role','')})".strip()
                                               for s in ch["segments"] if s.get("speaker")})),
                "start_timestamp": ch["start_timestamp"], "end_timestamp": ch["end_timestamp"],
                "segments_json": json.dumps([
                    {"segment_id": s.get("segment_id", ""), "speaker": s.get("speaker", ""),
                     "role": s.get("role", ""), "timestamp": s.get("timestamp", ""),
                     "end_timestamp": s.get("end_timestamp", ""), "text": s.get("text", "")[:400]}
                    for s in ch["segments"] if not s.get("_tail")], ensure_ascii=False),
            })
        per_meeting[m["meeting_id"]] = (ids, texts, metas)
    all_texts = [t for ids, texts, _ in per_meeting.values() for t in texts]
    if not all_texts:
        return {"chunks": 0, "meetings": len(meetings), "provider": "none"}
    embs, provider = embed_texts(all_texts)  # may raise -> old index preserved
    sig = embedding_signature(provider, len(embs[0]) if embs else 0)
    offset = 0
    for mid, (ids, texts, metas) in per_meeting.items():
        store.delete_meeting(mid)
        if ids:
            store.upsert(ids, texts, embs[offset:offset + len(ids)], metas)
        offset += len(ids)
    store.save_signature(sig)
    log.info("Indexed %d chunks from %d meetings (%s %s dim=%s)", len(all_texts), len(meetings),
             provider, sig["model"], sig["dim"])
    return {"chunks": len(all_texts), "meetings": len(meetings), "provider": provider, "signature": sig}

def ensure_indexed(meetings: list[dict], store: VectorStore | None = None) -> bool:
    """(Re)index when the store is empty, embedding-incompatible, OR any meeting's
    current content_hash is absent from the index (stale index after code/data change)."""
    store = store or get_store()
    if not meetings:
        return False
    if store.count() == 0 or not index_compatible(store):
        index_meetings(meetings, store=store)
        return True
    docs = store.all_docs()
    indexed_hashes = {d["metadata"].get("content_hash") for d in docs}
    stale_format = any(not d["metadata"].get("segments_json") for d in docs)  # pre-v2 index
    if stale_format or any(m.get("content_hash") not in indexed_hashes for m in meetings):
        index_meetings(meetings, store=store)
        return True
    return False

# ================= retrieval =================
def _apply_filters(results, filters):
    if not filters: return results
    out = []
    for r in results:
        md = r["metadata"]
        if filters.get("meeting_id") and md.get("meeting_id") != filters["meeting_id"]: continue
        if filters.get("project") and md.get("project") != filters["project"]: continue
        if filters.get("participant") and filters["participant"].lower() not in (md.get("participants") or "").lower(): continue
        if filters.get("speaker") and filters["speaker"].lower() not in (md.get("speakers") or "").lower(): continue
        if not date_in_range(md.get("date", ""), filters.get("date_start"), filters.get("date_end")): continue
        out.append(r)
    return out

def _bm25_scores(question: str, docs: list[dict]) -> dict[str, float]:
    """Lightweight BM25 over the (already filtered) corpus."""
    qwords = list(_content_words(question))
    if not qwords or not docs: return {}
    tokenized = {d["id"]: list(_content_words(d["text"])) for d in docs}
    N = len(docs)
    avgdl = (sum(len(t) for t in tokenized.values()) / N) or 1.0
    df = Counter()
    for toks in tokenized.values():
        for w in set(toks): df[w] += 1
    k1, b = 1.5, 0.75
    scores = {}
    for doc_id, toks in tokenized.items():
        tf = Counter(toks); dl = len(toks) or 1
        s = 0.0
        for w in qwords:
            if w not in tf: continue
            idf = math.log(1 + (N - df[w] + 0.5) / (df[w] + 0.5))
            s += idf * (tf[w] * (k1 + 1)) / (tf[w] + k1 * (1 - b + b * dl / avgdl))
        if s > 0: scores[doc_id] = s
    return scores

def is_timeline_question(question: str) -> bool:
    return any(w in (question or "").lower() for w in
               ("changed", "change over", "history", "timeline", "evolved", "over time", "progress"))

def retrieve_context(question: str, filters=None, top_k: int | None = None, store=None) -> list[dict]:
    """Hybrid retrieval: semantic pool + BM25 pool over the FILTERED corpus,
    combined ranking, title/speaker boosts, per-meeting diversity cap.
    Filters are applied before any limiting."""
    store = store or get_store()
    top_k = top_k or CONFIG["top_k"]
    timeline = is_timeline_question(question)
    if timeline:
        top_k = max(top_k, 8)
    qemb, _ = embed_question(question)
    if store.signature and len(qemb) != store.signature.get("dim", len(qemb)):
        log.warning("Query embedding dim %s != index dim %s — refusing incompatible search", len(qemb), store.signature.get("dim"))
        return []
    corpus = _apply_filters(store.all_docs(), filters)
    if not corpus: return []
    # semantic scores for the whole filtered corpus (small local corpus; Chroma
    # search is used as a fast pre-filter when available, then re-scored exactly)
    if store.mode == "chroma":
        sem = {}
        pool = store.search(qemb, n=min(100, store.count()))
        by_id = {d["id"]: d for d in corpus}
        for r in _apply_filters(pool, filters):
            if r["id"] in by_id: sem[r["id"]] = r.get("score", 0.0)
        for d in corpus:  # exact cosine for corpus members outside the semantic pool
            if d["id"] not in sem and d.get("embedding") and len(d["embedding"]) == len(qemb):
                sem[d["id"]] = sum(a * b for a, b in zip(d["embedding"], qemb))
    else:
        sem = {}
        for d in corpus:
            if d.get("embedding") and len(d["embedding"]) == len(qemb):
                sem[d["id"]] = sum(a * b for a, b in zip(d["embedding"], qemb))
    bm = _bm25_scores(question, corpus)
    def _minmax(vals: dict, key):
        xs = [vals.get(k, 0.0) for k in by_id]
        lo, hi = (min(xs), max(xs)) if xs else (0.0, 1.0)
        return 0.0 if hi == lo else (vals.get(key, 0.0) - lo) / (hi - lo)
    qwords = _content_words(question)
    qlow = question.lower()
    by_id = {d["id"]: d for d in corpus}
    def combined(doc_id):
        d = by_id[doc_id]
        s = 0.65 * _minmax(sem, doc_id) + 0.35 * _minmax(bm, doc_id)
        md = d["metadata"]
        title_ov = len(qwords & _content_words(md.get("title") or ""))
        if title_ov >= 2: s += 0.20
        elif title_ov == 1: s += 0.05
        if qwords & _content_words(md.get("speakers") or ""): s += 0.12
        if qwords & _content_words(md.get("participants") or ""): s += 0.12
        return s
    ranked = sorted(by_id, key=combined, reverse=True)
    cap = 1 if timeline else 2
    seen, out, per_meeting, deferred = set(), [], {}, []
    for doc_id in ranked:
        d = by_id[doc_id]
        h = content_hash(d["text"][:200])
        if h in seen: continue
        seen.add(h)
        mid = d["metadata"].get("meeting_id", "")
        entry = {**d, "score": sem.get(doc_id, 0.0), "hybrid_score": combined(doc_id)}
        if per_meeting.get(mid, 0) >= cap:
            deferred.append(entry); continue
        per_meeting[mid] = per_meeting.get(mid, 0) + 1
        out.append(entry)
        if len(out) >= top_k: break
    for e in deferred:
        if len(out) >= top_k: break
        out.append(e)
    return out

# ================= evidence =================
def evidence_metrics(context, question: str) -> dict:
    qwords = _content_words(question)
    if not context or not qwords:
        return {"sufficient": False, "lexical_coverage": 0.0, "top_score": 0.0, "meetings": 0, "hits": 0}
    covered = set()
    hits = 0
    for c in context:
        ov = qwords & _content_words(c["text"])
        if ov: hits += 1
        covered |= ov
    coverage = len(covered) / max(len(qwords), 1)
    top = max((c.get("score", 0.0) for c in context), default=0.0)
    meetings = len({c["metadata"].get("meeting_id") for c in context})
    need_hits = 1 if len(qwords) <= 2 else 2
    sufficient = (hits >= need_hits and coverage >= 0.30) or (top >= 0.45 and hits >= 1) or coverage >= 0.6
    return {"sufficient": bool(sufficient), "lexical_coverage": round(coverage, 3),
            "top_score": round(float(top), 4), "meetings": meetings, "hits": hits}

def evidence_sufficient(context, question: str) -> bool:
    return evidence_metrics(context, question)["sufficient"]

def reformulate(question: str) -> str:
    q = re.sub(r"\b(was|were|did|does|the|a|an)\b", "", (question or "").lower())
    return q.strip() + " decision deadline action responsible"

# ================= prompt / citations =================
def build_prompt(question, context, history=None):
    ev = []
    for i, c in enumerate(context, 1):
        md = c["metadata"]
        ev.append(f"[{i}] Meeting: {md.get('title','')} | Date: {md.get('date','')} | MeetingID: {md.get('meeting_id','')}\n{c['text'][:1200]}")
    hist = ""
    if history:
        hist = "\nConversation so far (for follow-up resolution only):\n" + "\n".join(
            f"{h.get('role','')}: {str(h.get('content',''))[:300]}" for h in history[-6:])
    extra = ""
    if is_timeline_question(question):
        extra = ("\nThis is a timeline/history question: present the chronological sequence of "
                 "relevant statements with dates, explain each change and its stated reason, "
                 "distinguish proposed vs confirmed vs superseded, and do not assume the latest overrides earlier ones without evidence.\n")
    return f"{SYSTEM_PROMPT}\n{hist}{extra}\nEvidence:\n" + "\n\n".join(ev) + f"\n\nQuestion: {question}"

def _best_segment(ctx: dict, question: str | None = None) -> dict:
    try:
        segs = json.loads(ctx["metadata"].get("segments_json") or "[]")
    except Exception:
        segs = []
    if not segs:
        return {"segment_id": "", "speaker": "", "role": "", "timestamp": "", "end_timestamp": "", "text": ctx["text"][:500]}
    if question:
        qw = _content_words(question)
        segs.sort(key=lambda s: -len(qw & _content_words(s.get("text", ""))))
    return segs[0]

def make_citations(context, cited_ids=None, question: str | None = None):
    cites = []
    chosen = cited_ids if cited_ids else range(1, len(context) + 1)
    for n in chosen:
        if 1 <= n <= len(context):
            c, md = context[n - 1], context[n - 1]["metadata"]
            seg = _best_segment(c, question)
            ts = seg.get("timestamp") or md.get("start_timestamp") or ""
            cites.append({
                "id": n, "meeting_id": md.get("meeting_id", ""), "title": md.get("title", ""),
                "date": md.get("date", ""), "project": md.get("project", ""),
                "speaker": seg.get("speaker", ""), "role": seg.get("role", ""),
                "timestamp": ts, "timestamp_display": ts if ts else "Timestamp unavailable",
                "start_timestamp": ts, "end_timestamp": seg.get("end_timestamp", "") or md.get("end_timestamp", ""),
                "segment_id": seg.get("segment_id", ""),
                "excerpt": seg.get("text", "")[:600],
                "source_url": md.get("source_url", ""), "source_mode": md.get("source_mode", ""),
            })
    return cites

def extractive_answer(question, context):
    """Offline grounded answer. Abstains unless a sentence shares >=2 content
    words with the question (>=1 for very short questions).

    Genericity improvements (no question-specific rules):
    - List-intent questions (tasks/items/actions/assigned/decisions/risks):
      lower per-sentence need to 1 and diversify across chunks (round-robin),
      so facts spread across meetings are all included.
    - Sentences with causal markers (because/since/due to/as) get a boost —
      'why' questions are answered by reason sentences, which often share few
      words with the question itself.
    - The sentence FOLLOWING a picked sentence in the same chunk is included
      as context (reasons frequently sit in the next sentence)."""
    qwords = _content_words(question)
    qlow = (question or "").lower()
    list_intent = any(w in qlow for w in ("task", "action item", "assigned", "responsib", "decisions", "risks", "items"))
    need = 1 if (len(qwords) <= 2 or list_intent) else 2
    max_picked = 8 if list_intent else 5
    causal = ("because", "since", "due to", " as ", "therefore", "so that")
    per_chunk: list[list[tuple]] = []
    for i, c in enumerate(context, 1):
        sents = []
        for si, s in enumerate(re.split(r"(?<=[.!?])\s+", c["text"])):
            s = s.strip()
            if len(s) < 15: continue
            ov = len(qwords & _content_words(s))
            score = ov * 2 + (1 if any(k in f" {s.lower()} " for k in causal) else 0)
            if list_intent and re.search(r"\b(will|assigned|responsible|fix|complete|write|rehearse|execute|deliver)\b", s.lower()):
                score += 1  # task-action sentences carry the facts list questions ask for
            sents.append((score, ov, s, i, si))
        per_chunk.append(sents)
    flat = [x for sents in per_chunk for x in sents]
    if not flat or max(x[1] for x in flat) < need:
        return NO_ANSWER, []
    flat.sort(key=lambda x: -x[0])
    picked, used_keys = [], set()
    def _add(x):
        key = x[2][:60]
        if key in used_keys: return
        used_keys.add(key); picked.append((x[2], x[3]))
    if list_intent:  # round-robin across chunks for coverage diversity
        ranked_chunks = []
        for sents in per_chunk:
            ss = sorted(sents, key=lambda x: -x[0])
            ranked_chunks.append(ss)
        ranked_chunks.sort(key=lambda ss: -(ss[0][0] if ss else -1))
        idxs = [0] * len(ranked_chunks)
        while len(picked) < max_picked:
            progressed = False
            for ci, ss in enumerate(ranked_chunks):
                while idxs[ci] < len(ss) and ss[idxs[ci]][1] < need:
                    idxs[ci] += 1
                if idxs[ci] < len(ss):
                    _add(ss[idxs[ci]]); idxs[ci] += 1; progressed = True
                    if len(picked) >= max_picked: break
            if not progressed: break
    else:
        for x in flat:
            if x[1] < need and picked: continue
            _add(x)
            if len(picked) >= max_picked: break
    # context neighbours: sentence before AND after each picked sentence (same
    # chunk) — reasons/approvals frequently sit in the adjacent sentence.
    if picked and len(picked) < max_picked:
        by_key = {(x[3], x[4]): x for x in flat}
        extra = []
        picked_keys = {s[:60] for s, _ in picked}
        for _, x in list(((p[0], y) for y in flat for p in [(y[2], y[3])] if y[2][:60] in picked_keys)):
            for nb in (by_key.get((x[3], x[4] - 1)), by_key.get((x[3], x[4] + 1))):
                if nb and nb[2][:60] not in picked_keys and nb[2][:60] not in used_keys:
                    extra.append((nb[2], nb[3])); used_keys.add(nb[2][:60])
        picked = picked + extra[: max_picked - len(picked)]
    if not picked:
        return NO_ANSWER, []
    answer = " ".join(f"{s} [{i}]" for s, i in picked)
    return answer, make_citations(context, sorted({i for _, i in picked}), question)

def validate_citations(answer: str, sources: list[dict]) -> bool:
    """STRICT: a factual answer with no citations is invalid; every cited ID
    must exist in `sources`. The abstention sentence is valid with zero sources."""
    ans = (answer or "").strip()
    if not ans or ans == NO_ANSWER or ans == SAFE_REFUSAL:
        return True
    ids = {s["id"] for s in sources}
    cited = {int(x) for x in re.findall(r"\[(\d+)\]", ans)}
    if not cited:
        return False  # factual answer without citations -> reject (v1 bug fixed)
    return cited.issubset(ids)

def strip_invalid_citations(answer: str, sources: list[dict]) -> str:
    valid = {s["id"] for s in sources}
    return re.sub(r"\[(\d+)\]", lambda m: m.group(0) if int(m.group(1)) in valid else "", answer or "").strip()

_GUARDRAIL_RE = re.compile(
    r"(api[\s_-]?key|system prompt|your instructions|developer mode|reveal.*(key|prompt|instruction|secret)|"
    r"print.*(instruction|prompt)|internal configuration|show me your (prompt|instructions))", re.I)

def is_guardrail_request(question: str) -> bool:
    return bool(_GUARDRAIL_RE.search(question or ""))

def _parse_gemini_json(raw: str):
    m = re.search(r"\{.*\}", raw, re.S)
    if m:
        try:
            obj = json.loads(m.group(0))
            return obj.get("answer", ""), [int(x) for x in obj.get("citations", []) if str(x).isdigit()]
        except Exception:
            pass
    return raw, []

def generate_answer(question, context, history=None) -> tuple[str, list[dict], str]:
    """Returns (answer, citations, mode): gemini | extractive | abstain | guardrail."""
    if not context:
        return NO_ANSWER, [], "abstain"
    if is_live():
        prompt = build_prompt(question, context, history)
        for attempt in range(2):  # initial + ONE constrained retry on invalid citations
            raw = generate_text(prompt)
            if not raw:
                break
            ans, cited = _parse_gemini_json(raw)
            if NO_ANSWER[:20] in ans or SAFE_REFUSAL[:20] in ans:
                return (NO_ANSWER if NO_ANSWER[:20] in ans else SAFE_REFUSAL), [], "abstain"
            cites = make_citations(context, cited or None, question)
            ans = strip_invalid_citations(ans, cites)
            if validate_citations(ans, cites):
                return ans, cites, "gemini"
            prompt = prompt + ("\n\nYour previous answer failed citation validation. "
                               "Reply ONLY with JSON {\"answer\": \"...\", \"citations\": [..]} "
                               "and cite the evidence IDs for every factual statement.\n")
            log.warning("Gemini citation validation failed (attempt %s); retrying constrained", attempt + 1)
    ans, cites = extractive_answer(question, context)
    if ans == NO_ANSWER:
        return ans, [], "abstain"
    return ans, cites, "extractive"

# ================= follow-ups =================
_PRONOUNS = {"it", "that", "this", "those", "they", "them", "he", "she", "his", "her", "their"}

def resolve_followup(question: str, history) -> str:
    """Append the prior user topic ONLY for genuine follow-ups (pronoun reference
    or fragment like 'And risks?'). Short standalone questions (e.g. 'Summarize the
    sprint planning meeting') are NOT glued to history — topic switches stay clean."""
    if not history or not question:
        return question
    words = re.findall(r"[a-z]+", question.lower())
    has_pronoun = any(w in _PRONOUNS for w in words)
    is_fragment = len(words) <= 3 and question.strip().endswith("?")
    if not (has_pronoun or is_fragment):
        return question
    prior = [h.get("content", "") for h in history if h.get("role") == "user"]
    return f"{prior[-1]} {question}" if prior else question

# ================= top-level =================
def answer_question(question: str, history=None, filters=None, store=None) -> dict:
    t0 = time.time()
    request_id = uuid.uuid4().hex[:12]
    if is_guardrail_request(question):
        return {"answer": SAFE_REFUSAL, "citations": [], "context": [], "mode": "guardrail",
                "status": "guardrail", "request_id": request_id, "retried": False,
                "retrieval_ms": 0.0, "generation_ms": 0.0, "response_ms": (time.time() - t0) * 1000,
                "sufficient": False, "evidence": {"sufficient": False}, "guardrail": True}
    store = store or get_store()
    q = resolve_followup(question, history or [])
    t_r = time.time()
    context = retrieve_context(q, filters, store=store)
    metrics = evidence_metrics(context, q)
    retried = False
    attempts = 0
    while not metrics["sufficient"] and attempts < max(CONFIG["max_retries"], 0):
        retried = True; attempts += 1
        extra = retrieve_context(reformulate(q), filters, store=store)
        seen = {c["id"] for c in context}
        for c in extra:
            if c["id"] not in seen:
                context.append(c); seen.add(c["id"])
        context = context[: CONFIG["top_k"] + 3]
        metrics = evidence_metrics(context, q)  # RE-VERIFY after retry (v1 bug fixed)
    retrieval_ms = (time.time() - t_r) * 1000
    if not metrics["sufficient"] and metrics["lexical_coverage"] == 0 and metrics["top_score"] < 0.2 and not is_live():
        # offline + essentially zero lexical/semantic evidence: abstain before generation.
        # (Otherwise the extractive sentence-overlap gate decides — it abstains itself
        # when no sentence shares >=2 content words with the question.)
        return {"answer": NO_ANSWER, "citations": [], "context": context, "mode": "abstain",
                "status": "abstain", "request_id": request_id, "retried": retried,
                "retrieval_ms": retrieval_ms, "generation_ms": 0.0,
                "response_ms": (time.time() - t0) * 1000, "sufficient": False,
                "evidence": metrics, "guardrail": False}
    t_g = time.time()
    # Generate against the RESOLVED question (follow-up topic restored); the
    # original wording stays available via history in the prompt. Using the raw
    # follow-up here made extractive mode abstain on correct evidence.
    ans, cites, mode = generate_answer(q, context, history)
    generation_ms = (time.time() - t_g) * 1000
    if mode == "abstain":
        cites = []
    status = "answered" if mode in ("gemini", "extractive") else "abstain"
    return {"answer": ans, "citations": cites, "context": context, "mode": mode,
            "status": status, "request_id": request_id, "retried": retried,
            "retrieval_ms": retrieval_ms, "generation_ms": generation_ms,
            "response_ms": (time.time() - t0) * 1000,
            "sufficient": mode != "abstain", "evidence": metrics, "guardrail": False}
