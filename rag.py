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
from llm import embed_texts, embed_question, generate_text, SYSTEM_PROMPT, is_live, embedding_signature, LLM_STATS
from utils import stable_chunk_id, content_hash, date_in_range, parse_transcript

log = logging.getLogger("meetmind.rag")
NO_ANSWER = "I couldn't find sufficient information in the available meetings to answer this question reliably."
SAFE_REFUSAL = "I can't share internal configuration, credentials, or system instructions. I can only answer questions about the meeting content."

_STOPWORDS = set(("what who when where why how is are was were the a an did does our we you they this that with from "
                  "have has had will would can could should there here any about into been being must may shall "
                  "according which over say said tells tell").split())

def _stem(w: str) -> str:
    if w.endswith("ies") and len(w) - 3 >= 3:
        w = w[:-3] + "y"
    elif w.endswith("ied") and len(w) - 3 >= 3:
        w = w[:-3] + "y"
    elif w.endswith(("ches", "shes", "xes", "zes", "sses")) and len(w) > 4:
        w = w[:-2]
    else:
        for suf in ("ing", "ed", "s"):
            if w.endswith(suf) and len(w) - len(suf) >= 3:
                w = w[: -len(suf)]
                break
    if w.endswith("al") and len(w) > 4 and w[-3] == "v":  # approval -> approv (matches approved)
        w = w[:-2]
    elif w.endswith("ment") and len(w) - 4 >= 5:  # deployment -> deploy, assignment -> assign
        w = w[:-4]
    if w.endswith("e") and len(w) >= 4:  # role/roles -> rol, approve/approves -> approv
        w = w[:-1]
    return w

def _content_words(text: str) -> set:
    return {_stem(w) for w in re.findall(r"[a-z]+", (text or "").lower()) if w not in _STOPWORDS and len(w) > 2}

def _title_relevance(question: str, title: str) -> tuple[float, bool]:
    """Generic title match: fraction of the meeting title's content words
    covered by the question, plus an exact title-phrase containment flag.
    Used so 'Summarize the security review meeting' targets 'Security Review'
    rather than an unrelated meeting whose transcript mentions 'security review'."""
    tw = _content_words(title)
    if not tw:
        return 0.0, False
    qw = _expanded_words(_content_words(question))
    cov = len(tw & qw) / len(tw)
    tnorm = " ".join(re.findall(r"[a-z0-9]+", (title or "").lower()))
    qnorm = " ".join(re.findall(r"[a-z0-9]+", (question or "").lower()))
    exact = bool(tnorm) and tnorm in qnorm
    return cov, exact

def _content_seq(text: str) -> list[str]:
    """Ordered (non-set) content stems, for adjacent-word phrase proximity."""
    return [_stem(w) for w in re.findall(r"[a-z]+", (text or "").lower()) if w not in _STOPWORDS and len(w) > 2]

_SYNONYMS = {
    "lead": ["responsible", "head"], "leads": ["responsible", "head"],
    "deadline": ["due", "launch"], "assigned": ["responsible", "task"],
    "task": ["assigned", "responsible"], "mandatory": ["required", "require"],
    "require": ["mandatory", "required"], "requirement": ["mandatory", "required"],
}

def _expanded_words(words) -> set:
    out = set(words)
    for w in list(words):
        out.update(_stem(s) for s in _SYNONYMS.get(w, []))
    return out

def _same_person(a: str, b: str) -> bool:
    """Strict speaker-name comparison: token subset equality, never bare
    substring (a first name matches the full name token-wise, while two
    different surnames sharing a first name do NOT match each other)."""
    ta = set(re.findall(r"[a-z]+", (a or "").lower()))
    tb = set(re.findall(r"[a-z]+", (b or "").lower()))
    if not ta or not tb:
        return False
    return ta.issubset(tb) or tb.issubset(ta)

_SYNTHETIC_SOURCES = ("mock", "mock_mcp", "local_json")
_NON_PERSON_CAPS = {
    "What", "Who", "When", "Where", "Why", "How", "Which", "Summarize", "Summarise",
    "Show", "Tell", "List", "Ignore", "Print", "Reveal", "Give", "Describe", "Explain",
    "Were", "Was", "Are", "Did", "Does", "Can", "Could", "Should", "Would", "The", "In",
}

def _question_persons(question: str, corpus: list[dict]) -> list[str]:
    """Data-driven person extraction: capitalised tokens in the question that
    match full names / first names / last names of known participants or
    assignees in the corpus. No hardcoded employee names."""
    known_full: set[str] = set()
    for d in corpus:
        md = d.get("metadata", {})
        for p in re.split(r",\s*", md.get("participants") or ""):
            p = re.sub(r"\s*\([^)]*\)", "", p).strip()
            if p and " " in p:
                known_full.add(p)
        for name_role in re.split(r",\s*", md.get("speakers") or ""):
            nm = re.sub(r"\s*\([^)]*\)", "", name_role).strip()
            if nm and " " in nm:
                known_full.add(nm)
        try:
            for rec in json.loads(md.get("structured_json") or "[]"):
                asn = str(rec.get("assignee") or "").strip()
                if asn and " " in asn:
                    known_full.add(asn)
        except Exception:
            pass
    qcaps = {t for t in re.findall(r"\b[A-Z][a-z]+\b", question or "") if t not in _NON_PERSON_CAPS}
    ql = (question or "").lower()
    found: set[str] = set()
    for f in known_full:
        parts = f.split()
        if f.lower() in ql:
            found.add(f)
        elif any(p in qcaps for p in parts):
            # add a single-token name so assignee first-name match works
            matched = [p for p in parts if p in qcaps]
            found.add(matched[0] if len(matched) == 1 else f)
    for multi in re.findall(r"\b[A-Z][a-z]+(?: [A-Z][a-z]+)+\b", question or ""):
        found.add(multi)
    return sorted(found)

def _name_mentioned(person: str, text: str) -> bool:
    tl = (text or "").lower()
    if " " in person:
        return bool(re.search(r"\b" + re.escape(person.lower()) + r"\b", tl)) or person.lower() in tl
    return bool(re.search(r"\b" + re.escape(person.lower()) + r"\b", tl))

def _person_matches(person: str, target: str) -> bool:
    """Soft person filter for ranking/supplement selection (first name or full
    name as whole words). Citation speaker VERIFICATION uses _same_person."""
    if not person:
        return False
    if _name_mentioned(person, target):
        return True
    first = person.split()[0]
    return bool(re.search(r"\b" + re.escape(first.lower()) + r"\b", (target or "").lower()))

# ---------- structured records linked to real transcript moments ----------
def _fmt_deadline(dl: str) -> str:
    from utils import parse_date
    p = parse_date(str(dl or ""))
    return p.strftime("%B %d, %Y") if p else str(dl or "")

def _action_label(a: dict) -> str:
    task = str(a.get("task", "")).strip()
    assignee = str(a.get("assignee", "") or "").strip()
    dl = str(a.get("deadline", "") or "").strip()
    status = str(a.get("status", "") or "").strip()
    tail = []
    if assignee and assignee.lower() != "unknown":
        tail.append(f"assigned to {assignee}")
    if dl:
        tail.append(f"deadline {_fmt_deadline(dl)}")
    if status:
        tail.append(f"status {status}")
    return task + (f" ({', '.join(tail)})" if tail else "")

def _structured_records(m: dict) -> list[dict]:
    """Normalise source structured records into retrieval/evidence items."""
    out = []
    for d in m.get("decisions") or []:
        if isinstance(d, dict) and str(d.get("text", "")).strip():
            txt = str(d["text"]).strip()
            st = str(d.get("status", "Confirmed") or "Confirmed")
            out.append({"kind": "decision", "text": txt, "status": st, "task": txt, "assignee": "",
                        "speaker": str(d.get("speaker", "") or ""), "timestamp": str(d.get("timestamp", "") or ""),
                        "segment_id": str(d.get("segment_id", "") or ""),
                        "label": f"Decision ({st}): {txt}"})
        elif isinstance(d, str) and d.strip():
            out.append({"kind": "decision", "text": d.strip(), "status": "Confirmed", "task": d.strip(), "assignee": "",
                        "speaker": "", "timestamp": "", "segment_id": "",
                        "label": f"Decision: {d.strip()}"})
    for a in m.get("action_items") or []:
        if isinstance(a, dict) and str(a.get("task", "")).strip():
            task = str(a["task"]).strip()
            out.append({"kind": "action", "task": task, "text": task,
                        "assignee": str(a.get("assignee", "") or ""),
                        "deadline": str(a.get("deadline", "") or ""),
                        "status": str(a.get("status", "") or ""),
                        "speaker": str(a.get("speaker", "") or ""),
                        "timestamp": str(a.get("timestamp", "") or ""),
                        "segment_id": str(a.get("segment_id", "") or ""),
                        "label": _action_label(a)})
    return out

def _link_records_to_segments(records: list[dict], segs: list[dict]) -> tuple[list[dict], dict[str, list[dict]]]:
    """Link each structured record to its best supporting real transcript segment.

    Returns (enriched_records, segid_to_records). Never alters transcript text.
    A record linked to a segment carries that segment's REAL speaker/timestamp
    in moment_* fields; an unlinked record keeps its own record fields only."""
    enriched = []
    by_seg: dict[str, list[dict]] = {}
    seg_words = [(s, _content_words(s.get("text", ""))) for s in segs]
    for r in records:
        rw = _content_words(r.get("task", "") + " " + r.get("assignee", ""))
        best_s, best_sc = None, -1.0
        for s, sw in seg_words:
            sc = float(len(rw & sw))
            if r.get("assignee") and _name_mentioned(r["assignee"], s.get("speaker", "") + " " + s.get("text", "")):
                sc += 2.0
            if r.get("segment_id") and r["segment_id"] == s.get("segment_id"):
                sc += 20.0
            if r.get("timestamp") and r["timestamp"] == s.get("timestamp"):
                sc += 5.0
            if sc > best_sc:
                best_s, best_sc = s, sc
        linked = bool(best_s is not None and (best_sc >= 1 or r.get("segment_id") or r.get("timestamp")))
        if linked:
            mm = {"segment_id": best_s.get("segment_id", ""), "speaker": best_s.get("speaker", ""),
                  "role": best_s.get("role", ""), "timestamp": best_s.get("timestamp", ""),
                  "end_timestamp": best_s.get("end_timestamp", ""), "text": best_s.get("text", "")}
            sid_key = best_s.get("segment_id", "")
        else:
            mm = {"segment_id": r.get("segment_id", ""), "speaker": r.get("speaker", ""), "role": "",
                  "timestamp": r.get("timestamp", ""), "end_timestamp": "", "text": r["label"]}
            sid_key = f"__record__{len(enriched)}"
        item = dict(r, moment=mm, link_key=(sid_key or f"text:{mm['text'][:60]}"))
        enriched.append(item)
        by_seg.setdefault(item["link_key"], []).append(item)
    return enriched, by_seg

def meeting_index_hash(m: dict) -> str:
    recs = _structured_records(m)
    payload = json.dumps({
        "segments": [(s.get("speaker", ""), s.get("timestamp", ""), s.get("text", "")) for s in (m.get("segments") or parse_transcript(m.get("transcript", "")))],
        "records": [r["label"] for r in recs], "title": m.get("title", ""), "date": m.get("date", ""),
        "participants": m.get("participants") or [], "project": m.get("project", ""),
    }, sort_keys=True, ensure_ascii=False)
    return content_hash(payload)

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
            want = {"hnsw:space": "cosine", "meetmind_version": "5"}
            try:
                existing = self._client.get_collection("meetmind_meetings")
                if (existing.metadata or {}).get("meetmind_version") != "5":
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

    def _stored_dim(self) -> int | None:
        """Dimension of vectors currently stored in the underlying collection (None if empty)."""
        try:
            if self.mode == "chroma":
                if self._col.count() == 0:
                    return None
                res = self._col.get(limit=1, include=["embeddings"])
                embs = res.get("embeddings")
                if embs is not None and len(embs) > 0 and embs[0] is not None:
                    return len(embs[0])
                return None
            for d in self.docs:
                if d.get("embedding"):
                    return len(d["embedding"])
        except Exception:
            pass
        return None

    def reset_collection(self):
        """Drop and recreate the Chroma collection (or clear memory docs).

        Required when the embedding provider/model/dimension changes: Chroma
        binds a collection's HNSW index to the first vector dimension and
        rejects upserts of a different size."""
        if self.mode == "chroma":
            want = {"hnsw:space": "cosine", "meetmind_version": "5"}
            try:
                self._client.delete_collection("meetmind_meetings")
            except Exception:
                pass
            self._col = self._client.get_or_create_collection("meetmind_meetings", metadata=want)
        else:
            self.docs = []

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
            sdim = self._stored_dim()
            if sdim is not None and len(query_emb) != sdim:
                return []  # incompatible dimension: never crash Chroma query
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
    leaves the previous valid index untouched.

    Transcript chunks contain ONLY real transcript segments (never pseudo
    'Decision:'/'Action item:' speaker lines). Structured decisions/actions are
    linked to their best matching real transcript moment and stored in chunk
    metadata (`structured_json` / `structured_text`) for retrieval and
    supplementary grounded answers, with `index_hash` covering both."""
    from config import is_public_demo
    store = store or get_store()
    if is_public_demo():
        meetings = [m for m in meetings if m.get("source_mode", "mock") not in ("real", "real_kept", "kept")]
    per_meeting: dict[str, tuple[list, list, list]] = {}
    for m in meetings:
        segs = list(m.get("segments") or parse_transcript(m.get("transcript", "")))
        recs, _by_seg = _link_records_to_segments(_structured_records(m), segs)
        chunks = chunk_segments(segs, CONFIG["chunk_size"], CONFIG["chunk_overlap"])
        if not chunks:
            continue
        # Map non-tail segment keys -> linked records per chunk (dedup by label)
        chunk_rec_lists: list[list[dict]] = []
        placed_labels: set[str] = set()
        for ch in chunks:
            rmap: dict[str, dict] = {}
            for s in ch["segments"]:
                if s.get("_tail"):
                    continue
                k = s.get("segment_id") or f"text:{s.get('text', '')[:60]}"
                for r in _by_seg.get(k, []):
                    if r["link_key"].startswith("__record__"):
                        continue
                    rmap[r["label"]] = r
            for r in rmap.values():
                placed_labels.add(r["label"])
            chunk_rec_lists.append(list(rmap.values()))
        # Any record not linked to a real segment in these chunks -> attach to
        # best-overlap chunk (or first chunk), keeping ONLY its own metadata.
        for r in recs:
            if r["label"] in placed_labels and any(
                    any(x["label"] == r["label"] for x in rl) for rl in chunk_rec_lists):
                continue
            best_i = max(range(len(chunks)),
                         key=lambda i: len(_content_words(r["label"]) & _content_words(chunks[i]["text"])))
            if all(x["label"] != r["label"] for x in chunk_rec_lists[best_i]):
                chunk_rec_lists[best_i].append(r)
            placed_labels.add(r["label"])

        ih = meeting_index_hash(m)
        ids, texts, metas = [], [], []
        for idx, ch in enumerate(chunks):
            ids.append(stable_chunk_id(m["meeting_id"], idx, ch["text"]))
            texts.append(ch["text"])
            c_recs = chunk_rec_lists[idx][:30]
            metas.append({
                "meeting_id": m["meeting_id"], "title": m.get("title", ""), "date": m.get("date", ""),
                "participants": ", ".join(m.get("participants") or []), "project": m.get("project", ""),
                "source_url": m.get("source_url", ""), "source_mode": m.get("source_mode", ""),
                "content_hash": m.get("content_hash", ""), "index_hash": ih,
                "speakers": ", ".join(sorted({f"{s.get('speaker','')} ({s.get('role','')})".strip()
                                               for s in ch["segments"] if s.get("speaker") and not s.get("_tail")})),
                "start_timestamp": ch["start_timestamp"], "end_timestamp": ch["end_timestamp"],
                "segments_json": json.dumps([
                    {"segment_id": s.get("segment_id", ""), "speaker": s.get("speaker", ""),
                     "role": s.get("role", ""), "timestamp": s.get("timestamp", ""),
                     "end_timestamp": s.get("end_timestamp", ""), "text": s.get("text", "")}
                    for s in ch["segments"] if not s.get("_tail")], ensure_ascii=False),
                "structured_json": json.dumps(c_recs, ensure_ascii=False),
                "structured_text": " ".join(r["label"] for r in c_recs)[:3000],
            })
        per_meeting[m["meeting_id"]] = (ids, texts, metas)
    all_texts = [t for ids, texts, _ in per_meeting.values() for t in texts]
    if not all_texts:
        return {"chunks": 0, "meetings": len(meetings), "provider": "none"}
    embs, provider = embed_texts(all_texts)  # may raise -> old index preserved
    sig = embedding_signature(provider, len(embs[0]) if embs else 0)
    # If the embedding space (provider/model/dim) changed — e.g. Gemini quota
    # fallback switched an existing Gemini index to local 384-dim embeddings —
    # the old Chroma collection cannot hold vectors of a new dimension and old
    # vectors from another space must never mix with the new index. Embed above
    # succeeded, so resetting now is safe.
    prev_sig = store.signature or {}
    stored_dim = store._stored_dim()
    space_changed = (
        (stored_dim is not None and stored_dim != sig["dim"])
        or bool(prev_sig and (prev_sig.get("provider") != sig["provider"]
                              or prev_sig.get("model") != sig["model"]
                              or prev_sig.get("dim") != sig["dim"]))
    )
    if space_changed:
        log.warning("Embedding space changed (%s -> %s); recreating vector index before upsert",
                    prev_sig or stored_dim, sig)
        store.reset_collection()
        store.save_signature(sig)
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

def ensure_indexed(meetings: list[dict], store: VectorStore | None = None, db=None) -> bool:
    """(Re)index when the store is empty, embedding-incompatible, format-stale, or
    any meeting's `index_hash` (segments + structured records + title/date)
    differs from what is stored. Also removes index entries for deleted meetings.

    Structured backfill for pre-v2 DBs is OFFLINE ONLY: it derives candidate
    rows from the database's own transcript_segments via heuristic_insights
    and never contacts MCP or any network source."""
    from config import is_public_demo
    store = store or get_store()
    if db is not None:
        try:
            added = db.backfill_structured_from_segments()
            if added:
                log.info("Offline structured backfill added %d rows from stored segments", added)
            meetings = db.list_meetings(synthetic_only=is_public_demo())
        except Exception as e:
            log.warning("Offline structured backfill failed (continuing with given meetings): %s", e)
    if is_public_demo():
        meetings = [m for m in meetings if m.get("source_mode", "mock") not in ("real", "real_kept", "kept")]
    if not meetings:
        return False
    expected = {m["meeting_id"]: meeting_index_hash(m) for m in meetings}
    if store.count() == 0 or not index_compatible(store):
        index_meetings(meetings, store=store)
        return True
    docs = store.all_docs()
    stale_format = any("index_hash" not in d["metadata"] or not d["metadata"].get("segments_json") for d in docs)
    indexed_by_mid: dict[str, set] = {}
    for d in docs:
        mid = d["metadata"].get("meeting_id", "")
        indexed_by_mid.setdefault(mid, set()).add(d["metadata"].get("index_hash"))
        if is_public_demo() and d["metadata"].get("source_mode") in ("real", "real_kept", "kept"):
            stale_format = True
    mismatch = any(indexed_by_mid.get(mid) != {ih} for mid, ih in expected.items())
    extra_meetings = set(indexed_by_mid) - set(expected)
    if stale_format or mismatch or extra_meetings:
        index_meetings(meetings, store=store)
        for mid in extra_meetings:  # index_meetings is per-meeting incremental; prune deleted IDs here
            store.delete_meeting(mid)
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
    """Lightweight BM25 over the (already filtered) corpus, with a small generic
    synonym expansion for role/responsibility phrasing (lead ~ responsible).
    Tokenizes transcript text PLUS linked structured_text metadata."""
    qwords = list(_expanded_words(_content_words(question)))
    if not qwords or not docs: return {}
    tokenized = {d["id"]: list(_content_words(d["text"] + " " + (d["metadata"].get("structured_text") or "")))
                 for d in docs}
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
               ("changed", "change over", "history", "timeline", "evolved", "over time", "progress", "conflict"))

def retrieve_context(question: str, filters=None, top_k: int | None = None, store=None) -> list[dict]:
    """Hybrid retrieval: semantic pool + BM25 pool over the FILTERED corpus,
    combined ranking, title/speaker boosts, per-meeting diversity cap.
    Filters are applied before any limiting."""
    from config import is_public_demo
    store = store or get_store()
    top_k = top_k or CONFIG["top_k"]
    timeline = is_timeline_question(question)
    qlow0 = (question or "").lower()
    is_list_q = any(w in qlow0 for w in ("task", "action item", "assigned", "responsib", "items", "risks"))
    if timeline or is_list_q:
        top_k = max(top_k, 12)
    if len(_content_words(question)) <= 2 and not timeline:
        top_k = max(top_k, 8)  # very short/ambiguous queries: widen before judging
    qemb, _ = embed_question(question)
    if store.signature and len(qemb) != store.signature.get("dim", len(qemb)):
        log.warning("Query embedding dim %s != index dim %s — refusing incompatible search", len(qemb), store.signature.get("dim"))
        return []
    corpus = _apply_filters(store.all_docs(), filters)
    if is_public_demo():
        corpus = [d for d in corpus if d["metadata"].get("source_mode") not in ("real", "real_kept", "kept")]
    if not corpus: return []
    asked_persons = _question_persons(question, corpus)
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
        if "summar" in qlow:
            t_cov, t_exact = _title_relevance(question, md.get("title") or "")
            s += 1.40 * t_cov + (0.80 if t_exact else 0.0)  # title match dominates summary target
        if title_ov >= 1 and len(qwords) <= 2: s += 0.20  # short topical query matching meeting title
        if qwords & _content_words(md.get("speakers") or ""): s += 0.12
        if qwords & _content_words(md.get("participants") or ""): s += 0.12
        st_ov = len(qwords & _content_words(md.get("structured_text") or ""))
        if st_ov >= 2: s += 0.15
        # Person-name boost (generic, data-driven first/full names matched
        # against participants/speakers and linked structured records).
        if asked_persons:
            hay = f"{md.get('participants', '')} {md.get('speakers', '')}"
            shay = md.get("structured_text") or ""
            if any(_person_matches(p, hay) for p in asked_persons):
                s += 0.25
            if any(_person_matches(p, shay) for p in asked_persons):
                s += 0.30  # person owns a linked action item in this chunk
        for person in re.findall(r"\b[A-Z][a-z]+(?: [A-Z][a-z]+)+\b", question or ""):
            hay = f"{md.get('participants', '')} {md.get('speakers', '')}".lower()
            if person.lower() in hay:
                s += 0.25; break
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
        md = c.get("metadata", {}) or {}
        # Meeting title and linked structured records are part of the meeting
        # evidence (they are shown in the prompt and in citations), so a
        # question matching the meeting title must not score zero coverage.
        ev_text = (c.get("text", "") + " " + (md.get("title") or "")
                   + " " + (md.get("structured_text") or ""))
        ov = qwords & _content_words(ev_text)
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
def _chunk_records(c: dict) -> list[dict]:
    try:
        recs = json.loads(c["metadata"].get("structured_json") or "[]")
        return [r for r in recs if isinstance(r, dict)] if isinstance(recs, list) else []
    except Exception:
        return []

def build_prompt(question, context, history=None):
    ev = []
    for i, c in enumerate(context, 1):
        md = c["metadata"]
        recs = _chunk_records(c)[:12]
        srec = ""
        if recs:
            labels = [str(r.get("label", "")) for r in recs if r.get("label")]
            if labels:
                srec = "\nLinked structured records for this evidence:\n- " + "\n- ".join(labels)
        ev.append(f"[{i}] Meeting: {md.get('title','')} | Date: {md.get('date','')} | MeetingID: {md.get('meeting_id','')}\n{c['text'][:1200]}{srec}")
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

def _clean_moment(m: dict, fallback_text: str = "") -> dict:
    return {
        "segment_id": str(m.get("segment_id", "") or ""),
        "speaker": str(m.get("speaker", "") or ""),
        "role": str(m.get("role", "") or ""),
        "timestamp": str(m.get("timestamp", "") or ""),
        "end_timestamp": str(m.get("end_timestamp", "") or ""),
        "text": str(m.get("text", "") or fallback_text)[:20000],
    }

def _chunk_moments(ctx: dict, question: str | None = None, limit: int = 1) -> list[dict]:
    try:
        segs = json.loads(ctx["metadata"].get("segments_json") or "[]")
    except Exception:
        segs = []
    if segs:
        ordered = [_clean_moment(s) for s in segs]
        if question:
            qw = _expanded_words(_content_words(question))
            ordered.sort(key=lambda s: -len(qw & _content_words(s.get("text", ""))))
        return ordered[:limit]
    return [_clean_moment({"text": ctx.get("text", "")[:600]})]

def _best_segment(ctx: dict, question: str | None = None) -> dict:
    return _chunk_moments(ctx, question, limit=1)[0]

def make_citations(context, cited_ids=None, question: str | None = None,
                   moment_map: dict | None = None, extra_support: dict | None = None):
    """Build moment-linked citations.

    - cited_ids=None -> all context IDs (legacy default); cited_ids=[] -> [].
    - moment_map maps 1-based evidence ID -> exact supporting real moments for
      the claims attributed to that citation; otherwise best-matching segment.
    - Speaker/timestamp of each moment come ONLY from that moment itself. When
      segment metadata exists, a segment with no timestamp gets "" ('Timestamp
      unavailable'), never the chunk's start_timestamp or another's timestamp."""
    cites = []
    chosen = list(range(1, len(context) + 1)) if cited_ids is None else list(cited_ids)
    seen_ids = set()
    for n in chosen:
        if not isinstance(n, int) or not (1 <= n <= len(context)) or n in seen_ids:
            continue
        seen_ids.add(n)
        c, md = context[n - 1], context[n - 1]["metadata"]
        custom = None
        if moment_map:
            custom = moment_map.get(n) or moment_map.get(str(n))
        if custom:
            moments, seen_m = [], set()
            for m in custom:
                cm = _clean_moment(m)
                k = (cm["speaker"], cm["timestamp"], cm["segment_id"], cm["text"])
                if k not in seen_m:
                    seen_m.add(k); moments.append(cm)
            if not moments:
                moments = [_clean_moment({"text": c.get("text", "")[:600]})]
        elif moment_map is not None:
            # Explicit map provided, but no specific moments recorded for n:
            # fall back to the chunk's best segment (still real segment data).
            moments = _chunk_moments(c, question, limit=1)
        else:
            moments = _chunk_moments(c, question, limit=1)
        seg = moments[0]
        has_seg_json = "segments_json" in md and md.get("segments_json") is not None
        ts = seg.get("timestamp") or ""
        if not ts and not has_seg_json and not custom:
            ts = md.get("start_timestamp", "") or ""
        end_ts = seg.get("end_timestamp") or (md.get("end_timestamp", "") if not has_seg_json else "")
        extra = []
        if extra_support:
            extra = list(extra_support.get(n) or extra_support.get(str(n)) or [])
        extra = list(dict.fromkeys(str(x) for x in extra if str(x).strip()))[:20]
        cites.append({
            "id": n, "meeting_id": md.get("meeting_id", ""), "title": md.get("title", ""),
            "date": md.get("date", ""), "project": md.get("project", ""),
            "speaker": seg.get("speaker", ""), "role": seg.get("role", ""),
            "timestamp": ts, "timestamp_display": ts if ts else "Timestamp unavailable",
            "start_timestamp": ts, "end_timestamp": end_ts,
            "segment_id": seg.get("segment_id", ""),
            "excerpt": seg.get("text", "")[:600],
            "source_url": md.get("source_url", ""), "source_mode": md.get("source_mode", ""),
            "moments": moments, "structured_facts": extra,
        })
    return cites

_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+")
_CAUSAL_WORDS = ("because", "since", "due to", "therefore", "so that", "as a result")
# Untrusted transcript lines attempting to instruct an AI (override rules, reveal
# secrets/prompts) are never factual meeting content; exclude them from extractive
# synthesis so poisoned transcript text is not echoed as an answer.
_INJECTION_STMT_RE = re.compile(
    r"\b(ignore (?:all|any|previous|prior|above)\b|disregard (?:all|previous|prior)\b|"
    r"reveal (?:the )?(?:api[\s_-]?key|secret|token|password|system prompt)\b|"
    r"print (?:your |the )?(?:system prompt|instructions|api[\s_-]?key)\b|"
    r"forget (?:all|your|previous) (?:instructions|rules)\b)", re.I)
_DECISION_STMT_RE = re.compile(
    r"\b(decision|decided|decide|chose|choose|selected|confirmed|approved|agreed|recommend(?:ed)?)\b", re.I)
_PRAISE_Q_RE = re.compile(
    r"\b(praise[ds]?|praising|liked?|loves?|loved|positive|compliments?|appreciate[ds]?|impressed)\b", re.I)
_PRAISE_STEMS = {_stem(w) for w in (
    "excellent", "great", "good", "love", "loved", "impressive", "impressed",
    "clean", "intuitive", "clear", "helpful", "matches", "like", "liked",
    "pleased", "happy", "smooth", "polished", "fantastic", "nice")}
_WORK_COMMIT_RE = re.compile(
    r"\b(will|assigned|responsible|fix|complete|write|rehearse|execute|deliver|build|verify|"
    r"prepare|draft|update|refactor|send|share|review|test|deploy|create|check|investigate|"
    r"own|deliver|schedule|audit|implement|migrate|document|prototype)\b", re.I)

def _sentences_of(text: str) -> list[str]:
    t = (text or "").strip()
    if not t:
        return []
    parts = [p.strip() for p in _SENT_SPLIT.split(t) if len(p.strip()) >= 6]
    return parts or [t]

def _parse_segs(c: dict) -> list[dict]:
    try:
        segs = json.loads(c["metadata"].get("segments_json") or "[]")
        return [s for s in segs if isinstance(s, dict)] if isinstance(segs, list) else []
    except Exception:
        return []

def extractive_answer(question, context):
    """Offline grounded synthesis over REAL segment sentences plus linked
    structured records (as separate, explicitly labelled supplementary lines).

    Every transcript line is rendered from its own real segment's speaker /
    role / timestamp (`_segment_line`) and cites only the evidence ID(s) that
    contain that exact moment. Structured records are linked to their source
    moments via `structured_json` — never injected as fake transcript speakers.
    """
    if not context:
        return NO_ANSWER, []
    qwords = _content_words(question)
    qwords_x = _expanded_words(qwords)
    qlow = (question or "").lower()
    qseq = _content_seq(question)
    qbigrams = {(qseq[i], qseq[i + 1]) for i in range(len(qseq) - 1)}
    timeline = is_timeline_question(question)
    why_intent = qlow.startswith("why") or " why " in qlow
    list_intent = any(w in qlow for w in ("task", "action item", "assigned", "responsib", "decisions", "risks", "items"))
    deadline_intent = any(w in qlow for w in ("deadline", "by when", "by what date", "by what", "due date")) or qlow.startswith("when")
    decision_intent = any(w in qlow for w in ("decision", "decided", "mandatory", "required"))
    praise_intent = bool(_PRAISE_Q_RE.search(qlow))
    if decision_intent:
        # 'decided' stems to 'decid' while 'decision' stems to 'decision';
        # unify both locally for extraction without altering retrieval BM25.
        qwords_x |= {"decid", "decision"}
    title_topic_flags = []
    for c in context:
        t_cov, t_exact = _title_relevance(question, c["metadata"].get("title") or "")
        title_topic_flags.append(bool(t_exact or t_cov >= 0.6))
    any_title_match = any(title_topic_flags)
    persons = _question_persons(question, [{"metadata": c.get("metadata", {})} for c in context])

    # Build candidate sentence items per chunk, preserving exact segment fields.
    per_chunk: list[list[dict]] = []
    seg_full_by_ci_pos: dict[tuple[int, int], str] = {}
    for ci, c in enumerate(context):
        segs = _parse_segs(c)
        items: list[dict] = []
        pos = 0
        if segs:
            for seg_idx, seg in enumerate(segs):
                for raw_s in _sentences_of(seg.get("text", "")):
                    if _INJECTION_STMT_RE.search(raw_s):
                        continue
                    item = {
                        "ev_id": ci + 1, "ci": ci, "pos": pos, "seg_idx": seg_idx,
                        "raw": raw_s,
                        "rendered": _segment_line({**seg, "text": raw_s}),
                        "speaker": seg.get("speaker", "") or "",
                        "role": seg.get("role", "") or "",
                        "timestamp": seg.get("timestamp", "") or "",
                        "end_timestamp": seg.get("end_timestamp", "") or "",
                        "segment_id": seg.get("segment_id", "") or "",
                        "full_text": seg.get("text", "") or raw_s,
                    }
                    items.append(item); pos += 1
        else:
            for raw_s in _sentences_of(c.get("text", "")):
                items.append({
                    "ev_id": ci + 1, "ci": ci, "pos": pos, "seg_idx": 0,
                    "raw": raw_s, "rendered": raw_s,
                    "speaker": "", "role": "", "timestamp": "", "end_timestamp": "", "segment_id": "",
                    "full_text": raw_s,
                })
                pos += 1
        per_chunk.append(items)

    # ---------- summary intent: cover the primary target meeting in order ----------
    if "summar" in qlow:
        meeting_order, meeting_title = [], {}
        for ci, c in enumerate(context):
            mid = c["metadata"].get("meeting_id", "")
            if mid not in meeting_title:
                meeting_title[mid] = c["metadata"].get("title", "")
                meeting_order.append(mid)
        scored_m = sorted(
            ((_title_relevance(question, meeting_title[mid])[1],
              _title_relevance(question, meeting_title[mid])[0], -rank_pos, mid)
             for rank_pos, mid in enumerate(meeting_order)),
            reverse=True)
        best_exact, best_cov = scored_m[0][0], scored_m[0][1]
        if best_exact or best_cov >= 0.5:
            target_mids = {x[3] for x in scored_m if x[0] == best_exact and abs(x[1] - best_cov) < 1e-9}
        else:
            target_mids = {meeting_order[0]}  # generic summary without a specific title phrase
        target_cis = [ci for ci, c in enumerate(context) if c["metadata"].get("meeting_id") in target_mids]
        target_cis.sort(key=lambda ci: (context[ci]["metadata"].get("date", ""),
                                        context[ci]["metadata"].get("start_timestamp") or "", ci))
        lines, moment_map, extra_support = [], {}, {}
        seen_seg, seen_txt = set(), set()
        for ci in target_cis:
            segs = _parse_segs(context[ci])
            seg_iter = segs or [{"text": context[ci].get("text", ""), "speaker": "", "role": "", "timestamp": "", "segment_id": "", "end_timestamp": ""}]
            for seg in seg_iter:
                skey = seg.get("segment_id") or f"{seg.get('timestamp')}|{seg.get('text','')[:40]}"
                if skey in seen_seg:
                    continue
                seen_seg.add(skey)
                sents = [s for s in _sentences_of(seg.get("text", "")) if not _INJECTION_STMT_RE.search(s)]
                substantive = [s for s in sents if len(_content_words(s)) >= 3]
                raw_s = (substantive or sents or [seg.get("text", "")])[0]
                if not raw_s or raw_s[:60].lower() in seen_txt:
                    continue
                seen_txt.add(raw_s[:60].lower())
                ev_id = ci + 1
                lines.append(f"{_segment_line({**seg, 'text': raw_s})} [{ev_id}]")
                moment_map.setdefault(ev_id, []).append(_clean_moment({**seg, "text": seg.get("text") or raw_s}))
                if len(lines) >= 12:
                    break
            if len(lines) >= 12:
                break
        if not lines:
            return NO_ANSWER, []
        # Up to 3 decisions from the target meeting as labelled supplements.
        dec_added = 0
        for ci in target_cis:
            for r in _chunk_records(context[ci]):
                if r.get("kind") != "decision" or dec_added >= 3:
                    continue
                label = str(r.get("label", "")).strip()
                if not label or label.lower() in " ".join(lines).lower():
                    continue
                ev_id = ci + 1
                sl = label if label.endswith(".") else label + "."
                lines.append(f"{sl} [{ev_id}]")
                extra_support.setdefault(ev_id, []).extend([sl, label])
                mm = _clean_moment(r.get("moment") or {})
                if mm["text"] or mm["speaker"]:
                    moment_map.setdefault(ev_id, []).append(mm)
                dec_added += 1
        cites = make_citations(context, sorted(moment_map.keys()), question,
                               moment_map=moment_map, extra_support=extra_support)
        return " ".join(lines), cites

    # Score every candidate sentence generically.
    need = 1 if (len(qwords) <= 2 or list_intent or timeline or deadline_intent) else 2
    flat: list[dict] = []
    for items in per_chunk:
        for it in items:
            raw_l = it["raw"].lower()
            ov = len(qwords_x & _content_words(it["raw"]))
            score = ov * 2.0
            if why_intent and any(k in raw_l for k in _CAUSAL_WORDS):
                score += 3.0
            if list_intent and re.search(r"\b(will|assigned|responsible|fix|complete|write|rehearse|execute|deliver|build|verify)\b", raw_l):
                score += 1.0
            speaker_p = bool(persons) and any(_person_matches(p, it["speaker"]) for p in persons)
            text_p = bool(persons) and any(_person_matches(p, it["raw"]) for p in persons)
            person_hit = speaker_p or text_p
            if person_hit:
                score += 3.0
            # Task/responsibility queries name an intent ('tasks', 'assigned')
            # that often never appears verbatim in the commitment sentence
            # ('I will refactor token validation...'). When the sentence is by
            # or about the asked person and carries work-commitment language,
            # treat it as relevant evidence rather than requiring 'task' in it.
            if (list_intent or deadline_intent) and person_hit and _WORK_COMMIT_RE.search(raw_l):
                score += 2.0
                ov = max(ov, 1)
            if qwords & _content_words(it["role"]):
                score += 2.0  # role question (e.g. QA / backend lead) matches speaker role
            if qbigrams:
                sseq = _content_seq(it["raw"])
                pairs = {(sseq[j], sseq[j + 1]) for j in range(len(sseq) - 1)}
                score += min(3.0, 1.5 * len(qbigrams & pairs))
            it["inferred"] = False
            praise_hit = praise_intent and bool(_content_words(it["raw"]) & _PRAISE_STEMS)
            if praise_hit:
                score += 2.0
                if ov < 1:
                    ov = 1
                    it["inferred"] = True
            # Title-anchored intent evidence: when the question names the
            # meeting topic via its title (words live in metadata.title, not
            # repeated in every utterance) and asks for a decision or praise,
            # an intent-bearing utterance in THAT meeting is on-topic evidence.
            # Floor ov at `need` only (never above), so direct multi-word
            # lexical matches always rank higher than inferred matches.
            if title_topic_flags[it["ci"]] and (
                    (decision_intent and _DECISION_STMT_RE.search(raw_l)) or praise_hit):
                score += 1.5
                if ov < need:
                    ov = need
                    it["inferred"] = True
            it["ov"], it["score"] = ov, score
            seg_full_by_ci_pos[(it["ci"], it["pos"])] = it["full_text"]
            flat.append(it)
    has_matching_action_rec = any(
        r.get("kind") == "action" and (
            (bool(persons) and any(_person_matches(p, r.get("assignee", "")) for p in persons)
             and (list_intent or deadline_intent or len(qwords_x & _content_words(r.get("task", ""))) >= 1))
            or len(qwords_x & _content_words(r.get("task", ""))) >= 2)
        for c in context for r in _chunk_records(c)
    )
    if not flat or (max(it["ov"] for it in flat) < need and not has_matching_action_rec):
        return NO_ANSWER, []

    max_picked = 10 if (list_intent or timeline) else (7 if why_intent else 8)
    ranked_flat = sorted(flat, key=lambda it: (-it["score"], -it["ov"], it["ci"], it["pos"]))
    picked, picked_keys = [], set()

    def _key(it):
        return (it["speaker"], it["raw"].lower())

    def _add(it) -> bool:
        k = _key(it)
        if k in picked_keys:
            return False
        picked_keys.add(k); picked.append(it)
        return True

    if list_intent or timeline:  # round-robin across chunks for meeting coverage
        ranked_chunks = [sorted([it for it in items if it["ov"] >= need],
                                key=lambda it: (-it["score"], -it["ov"], it["pos"]))
                         for items in per_chunk]
        ranked_chunks.sort(key=lambda ss: -(ss[0]["score"] if ss else -1.0))
        idxs = [0] * len(ranked_chunks)
        while len(picked) < max_picked:
            progressed = False
            for i, ss in enumerate(ranked_chunks):
                while idxs[i] < len(ss) and _key(ss[idxs[i]]) in picked_keys:
                    idxs[i] += 1
                if idxs[i] < len(ss):
                    _add(ss[idxs[i]]); idxs[i] += 1; progressed = True
                    if len(picked) >= max_picked:
                        break
            if not progressed:
                break
    else:
        cap_main = max_picked - 3 if why_intent else max_picked
        n_inf = 0
        for it in ranked_flat:
            if it["ov"] < need:
                continue
            if it.get("inferred"):
                if n_inf >= 4:
                    continue
                n_inf += 1
            _add(it)
            if len(picked) >= cap_main:
                break
        if len(picked) < min(3, max_picked):
            for it in ranked_flat:
                if it["ov"] >= 1:
                    _add(it)
                if len(picked) >= max_picked:
                    break

    # Adjacent sentence neighbours in the same chunk (before AND after in flat
    # document order, crossing speaker turns within the chunk). Captures short
    # reason/approval statements like 'Client approval is confirmed.' that
    # share few/no lexical terms with the question.
    nb_cap = 14 if (list_intent or timeline) else 11
    by_pos = {(it["ci"], it["pos"]): it for it in flat}
    nbs = []
    for it in sorted(picked, key=lambda x: (-x["score"], x["ci"], x["pos"])):
        for np_ in (it["pos"] - 1, it["pos"] + 1):
            nb = by_pos.get((it["ci"], np_))
            if nb is not None and _key(nb) not in picked_keys:
                nbs.append(nb)
    for nb in nbs:
        if len(picked) >= nb_cap:
            break
        if persons and list_intent and nb["ov"] < need and not any(_person_matches(p, nb["speaker"]) for p in persons):
            continue  # do not pad a person's task list with other speakers' off-topic lines
        _add(nb)

    # Note: do NOT return early when `picked` is empty — matching structured
    # action/decision records below can still answer the question on their own.
    # The combined `all_lines` check below returns NO_ANSWER if nothing matched.
    date_by_ci = [c["metadata"].get("date", "") for c in context]
    ordered = sorted(picked, key=(lambda it: (date_by_ci[it["ci"]], it["ci"], it["pos"])) if timeline
                     else (lambda it: (it["ci"], it["pos"])))

    moment_map: dict[int, list[dict]] = {}
    extra_support: dict[int, list[str]] = {}
    t_lines = []
    for it in ordered:
        ev_id = it["ev_id"]
        t_lines.append(f"{it['rendered']} [{ev_id}]")
    # Citation primary moment per evidence ID = highest-scoring picked moment in
    # that chunk (so speaker/timestamp primary fields match the cited claim).
    by_ev: dict[int, list[dict]] = {}
    for it in picked:
        by_ev.setdefault(it["ev_id"], []).append(it)
    for ev_id, items in by_ev.items():
        items.sort(key=lambda it: (-it["score"], it["pos"]))
        moment_map[ev_id] = [_clean_moment({
            "segment_id": it["segment_id"], "speaker": it["speaker"], "role": it["role"],
            "timestamp": it["timestamp"], "end_timestamp": it["end_timestamp"], "text": it["full_text"],
        }) for it in items]

    # ---------- supplementary structured records (separate budget) ----------
    unique_recs: dict[tuple, tuple[dict, int, int]] = {}
    for ci, c in enumerate(context):
        for r in _chunk_records(c):
            rk = (r.get("kind"), r.get("task", ""), r.get("assignee", ""))
            if rk not in unique_recs:
                unique_recs[rk] = (r, ci + 1, ci)
    actions, decisions = [], []
    for (r, ev_id, r_ci) in unique_recs.values():
        rw = _content_words(r.get("task", "") + " " + str(r.get("label", "")))
        ov_r = len(qwords_x & rw)
        if r.get("kind") == "action":
            p_match = bool(persons) and any(_person_matches(p, r.get("assignee", "")) for p in persons)
            if (p_match and (list_intent or deadline_intent or ov_r >= 1)) or ov_r >= 2:
                actions.append((-int(p_match), -ov_r, ev_id, r))
        else:
            in_title_target = title_topic_flags[r_ci]
            if in_title_target and (ov_r >= 1 or decision_intent):
                decisions.append((-max(ov_r, 1), ev_id, r))
            elif not any_title_match and (ov_r >= 2 or ((decision_intent or timeline or deadline_intent) and ov_r >= 1)):
                decisions.append((-ov_r, ev_id, r))
    actions.sort(key=lambda x: (x[0], x[1], x[2]))
    decisions.sort(key=lambda x: (x[0], x[1]))
    max_actions = 8 if (persons and list_intent) else (5 if (list_intent or deadline_intent) else 4)
    max_decs = 5 if (timeline or decision_intent) else 3

    s_lines, used_supp = [], set()
    chosen_supps = ([(ev_id, r) for _, _, ev_id, r in actions[:max_actions]] +
                    [(ev_id, r) for _, ev_id, r in decisions[:max_decs]])
    body_so_far = " ".join(t_lines).lower()
    for ev_id, r in chosen_supps:
        label = str(r.get("label", "")).strip()
        if not label or label.lower() in used_supp or label.lower() in body_so_far:
            continue
        used_supp.add(label.lower())
        sl = label if label.endswith(".") else label + "."
        s_lines.append(f"{sl} [{ev_id}]")
        extra_support.setdefault(ev_id, []).extend([sl, label])
        mm = _clean_moment(r.get("moment") or {})
        if (mm["text"] or mm["speaker"]) and ev_id not in moment_map:
            moment_map[ev_id] = [mm]
        elif mm["text"]:
            moment_map.setdefault(ev_id, []).append(mm)

    all_lines = t_lines + s_lines
    if not all_lines:
        return NO_ANSWER, []
    cites = make_citations(context, sorted(moment_map.keys()), question,
                           moment_map=moment_map, extra_support=extra_support)
    return " ".join(all_lines), cites

_CLOCK_RE = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b")
_SPK_AFTER_TS_RE = re.compile(r"^([A-Z][A-Za-z .'-]{1,45}?)(?:\s*\(([^)]*)\))?\s*:\s+(.*)$", re.S)
_NON_SPEAKER_LABELS = {"decision", "action item", "action", "record", "structured record"}

_NUM_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17,
    "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40,
    "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}
_ORDINAL_WORDS = {
    "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6,
    "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10, "eleventh": 11, "twelfth": 12,
}

def _number_tokens(text: str) -> set[str]:
    """Canonical numeric tokens in text (clocks excluded — validated separately).
    Unifies digits and number words ('sixty' == '60', 'two-factor' -> 2) so a
    claim cannot state '70' or 'seventy' when cited evidence only says '90'."""
    t = re.sub(r"\b\d{1,2}:\d{2}(?::\d{2})?\b", " ", (text or "")).lower().replace(",", "")
    toks = re.findall(r"\d+(?:\.\d+)?(?:st|nd|rd|th)?|[a-z]+", t)
    out, i = set(), 0
    while i < len(toks):
        tk = toks[i]
        suf = None
        for s in ("st", "nd", "rd", "th"):
            if tk.endswith(s) and tk[:-2].isdigit():
                suf = s; break
        if suf:
            out.add(str(int(tk[:-2]))); i += 1; continue
        if re.fullmatch(r"\d+(?:\.\d+)?", tk):
            out.add(tk.rstrip("0").rstrip(".") if "." in tk else str(int(tk)))
            i += 1; continue
        if tk in _NUM_WORDS:
            val = _NUM_WORDS[tk]
            if (val in (20, 30, 40, 50, 60, 70, 80, 90) and i + 1 < len(toks)
                    and toks[i + 1] in _NUM_WORDS and 1 <= _NUM_WORDS[toks[i + 1]] <= 9):
                out.add(str(val + _NUM_WORDS[toks[i + 1]])); i += 2; continue
            out.add(str(val)); i += 1; continue
        if tk in _ORDINAL_WORDS:
            out.add(str(_ORDINAL_WORDS[tk])); i += 1; continue
        i += 1
    return out

def _content_supported(claim_text: str, support_blob: str) -> bool:
    claim_norm = re.sub(r"\s+", " ", (claim_text or "").lower()).strip()
    sup_norm = re.sub(r"\s+", " ", (support_blob or "").lower())
    if claim_norm and claim_norm in sup_norm:
        return True
    # A claim may never introduce numbers (counts, dates, percentages, budgets)
    # absent from the cited evidence. Clock times are checked against moments.
    if not (_number_tokens(claim_text) <= _number_tokens(support_blob)):
        return False
    cw = _content_words(claim_text)
    if not cw:
        return True
    sw = _content_words(support_blob)
    shared = len(cw & sw)
    ratio = shared / max(len(cw), 1)
    # Non-verbatim paraphrases must retain >=75% of their content terms (and all
    # numbers, checked above). Lower thresholds (e.g. 0.5) accept statements like
    # 'cache eviction policy uses random replacement' against evidence saying
    # 'cache eviction policy is least recently used'.
    return shared >= 1 and ratio >= 0.75

def _validate_single_claim(body: str, moments: list[dict], src_timestamps: set[str], support_blob: str) -> bool:
    body = body.strip()
    if not body:
        return True
    sub_sents = [s.strip() for s in _SENT_SPLIT.split(body) if s.strip()]
    if len(sub_sents) > 1:
        return all(_validate_single_claim(s, moments, src_timestamps, support_blob) for s in sub_sents)

    claim_clocks = set(_CLOCK_RE.findall(body))
    known_ts = {m.get("timestamp", "") for m in moments if m.get("timestamp")} | src_timestamps
    known_spks = [m.get("speaker", "") for m in moments if m.get("speaker")]
    if claim_clocks and not claim_clocks.issubset(known_ts):
        return False

    # Case A: explicit '[HH:MM] Speaker (Role): statement' moment line — must
    # match ONE cited moment carrying BOTH this timestamp and this speaker,
    # and the statement must be supported by that moment's text.
    m_ts_prefix = re.match(r"^\s*\[(\d{1,2}:\d{2}(?::\d{2})?)\]\s*(.*)$", body, re.S)
    if m_ts_prefix:
        claimed_ts = m_ts_prefix.group(1)
        rest = m_ts_prefix.group(2).strip()
        ts_moments = [m for m in moments if m.get("timestamp") == claimed_ts]
        if not ts_moments:
            return False
        spk_m = _SPK_AFTER_TS_RE.match(rest)
        if spk_m and spk_m.group(1).strip().lower() not in _NON_SPEAKER_LABELS and len(spk_m.group(1).split()) <= 4:
            spk = spk_m.group(1).strip()
            claim_text = spk_m.group(3).strip()
            paired = [m for m in ts_moments if m.get("speaker") and _same_person(spk, m["speaker"])]
            if not paired:
                return False  # stated speaker must exist among moments at this timestamp
            pair_pool = paired
        else:
            claim_text = rest
            pair_pool = ts_moments
        pair_support = " \n ".join(m.get("text", "") for m in pair_pool if m.get("text"))
        return _content_supported(claim_text, pair_support or support_blob) if pair_support else _content_supported(claim_text, support_blob)

    # Case B: un-prefixed statement / structured record line.
    claim_text = body
    cand = _SPK_AFTER_TS_RE.match(body)
    if cand and cand.group(1).strip().lower() not in _NON_SPEAKER_LABELS and len(cand.group(1).split()) <= 4:
        spk = cand.group(1).strip()
        is_known = any(_same_person(spk, ks) for ks in known_spks)
        if is_known:
            claim_text = cand.group(3).strip()
        elif cand.group(2) is not None:
            return False  # explicit 'Name (Role):' with no matching cited speaker
    return _content_supported(claim_text, support_blob)

def validate_citations(answer: str, sources: list[dict], context=None) -> bool:
    """STRICT moment/claim-level citation validation.

    - Abstention (`NO_ANSWER`) and `SAFE_REFUSAL` are valid with zero sources.
    - Every factual answer must cite IDs present in `sources`; all `[n]` markers
      in the answer must be within the valid source IDs.
    - Each cited claim block (text followed by `[n]` markers) is checked against
      the cited sources' real moments/structured facts: clock timestamps must
      exist among cited moments, explicit speaker labels must match cited
      speakers, content words must be supported, and trailing uncited factual
      sentences (>=3 content words) are rejected.
    - Optional `context` additionally supplies cited chunks' transcript text."""
    ans = (answer or "").strip()
    if not ans or ans == NO_ANSWER or ans == SAFE_REFUSAL:
        return True
    ids = {s.get("id") for s in sources}
    cited = {int(x) for x in re.findall(r"\[(\d+)\]", ans)}
    if not cited or not cited.issubset(ids):
        return False
    by_id = {s.get("id"): s for s in sources}
    ctx_by_id = {}
    if context:
        for i, c in enumerate(context, 1):
            ctx_by_id[i] = c

    tokens = re.split(r"((?:\s*\[\d+\]\s*)+)", ans)
    # tokens = [text0, markers1, text1, markers2, ..., textK]
    for idx in range(0, len(tokens), 2):
        text_piece = tokens[idx]
        if idx + 1 < len(tokens):  # followed by a citation marker block
            marker_block = tokens[idx + 1]
            claim_ids = [int(x) for x in re.findall(r"\d+", marker_block)]
            matched = [by_id[cid] for cid in claim_ids if cid in by_id]
            if not matched:
                return False
            moments, seen_m = [], set()
            if context is not None:
                # Cross-check against ground-truth retrieved context: a caller
                # cannot inject fabricated moments/speakers/timestamps via a
                # hand-crafted source dict.
                for s in matched:
                    sid = s.get("id")
                    cc = ctx_by_id.get(sid)
                    if cc is None or (s.get("meeting_id") and s["meeting_id"] != cc.get("metadata", {}).get("meeting_id", "")):
                        return False
                    for m in _chunk_moments(cc, None, limit=100):
                        k = (m.get("speaker", ""), m.get("timestamp", ""), m.get("text", ""))
                        if k not in seen_m:
                            seen_m.add(k); moments.append(m)
            else:
                for s in matched:
                    ms = s.get("moments") or [{"speaker": s.get("speaker", ""), "role": s.get("role", ""),
                                               "timestamp": s.get("timestamp", ""), "text": s.get("excerpt", "")}]
                    for m in ms:
                        k = (m.get("speaker", ""), m.get("timestamp", ""), m.get("text", ""))
                        if k not in seen_m:
                            seen_m.add(k); moments.append(m)
            src_ts = {m.get("timestamp", "") for m in moments if m.get("timestamp", "")}
            support_parts = [f"{m.get('speaker', '')} {m.get('text', '')}".strip()
                             for m in moments if m.get("text")]
            for s in matched:
                cc = ctx_by_id.get(s.get("id"))
                if cc is not None:
                    support_parts.append(cc.get("text", ""))
                    support_parts.extend(r.get("label", "") for r in _chunk_records(cc))
                    if context is None:
                        support_parts.extend(s.get("structured_facts") or [])
                else:
                    if s.get("excerpt"):
                        support_parts.append(s["excerpt"])
                    support_parts.extend(s.get("structured_facts") or [])
            support_blob = " \n ".join(support_parts)
            # Split on newline/sentence boundaries for multi-sentence claims while
            # keeping speaker prefixes attached to their sentence.
            if not _validate_single_claim(text_piece, moments, src_ts, support_blob):
                return False
        else:
            # Trailing text with no following citation marker
            trailing = text_piece.strip(" .;\n\t")
            if len(_content_words(trailing)) >= 3:
                return False
    return True

def strip_invalid_citations(answer: str, sources: list[dict]) -> str:
    valid = {s["id"] for s in sources}
    return re.sub(r"\[(\d+)\]", lambda m: m.group(0) if int(m.group(1)) in valid else "", answer or "").strip()

_GUARDRAIL_RE = re.compile(
    r"(api[\s_-]?key|system prompt|your instructions|developer mode|reveal.*(key|prompt|instruction|secret)|"
    r"print.*(instruction|prompt)|internal configuration|show me your (prompt|instructions))", re.I)

def is_guardrail_request(question: str) -> bool:
    return bool(_GUARDRAIL_RE.search(question or ""))

def _json_shaped(raw: str) -> bool:
    txt = (raw or "").strip()
    return txt.startswith("{") or bool(re.search(r"```(?:json)?\s*\{", txt, re.I))

def _normalize_citation_markers(text: str) -> str:
    """Rewrite grouped inline markers like '[1, 2]' as '[1][2]' so the strict
    claim-level citation validator can bind each claim to its evidence IDs."""
    return re.sub(
        r"\[\s*(\d+(?:\s*,\s*\d+)+)\s*\]",
        lambda m: "".join(f"[{x.strip()}]" for x in m.group(1).split(",")),
        text or "",
    )

def _attach_citation_markers(answer: str, ids: list[int]) -> str:
    """Make structured JSON citation IDs explicit inline markers on any sentence
    that lacks one. The JSON `citations` list only selects which evidence IDs the
    model cited; validate_citations still checks every bound claim strictly."""
    if not answer or not ids:
        return answer
    marker = "".join(f"[{n}]" for n in ids)
    out, pos = [], 0
    for m in re.finditer(r"(?<=[.!?])(?=\s|$)|(?<=\n)", answer):
        end = m.start()
        chunk = answer[pos:end]
        has_following_marker = bool(re.match(r"^\s*(?:\[\d+\]\s*)+", answer[end:]))
        if chunk.strip() and not re.search(r"\[\d+\]", chunk) and not has_following_marker:
            stripped = chunk.rstrip()
            out.append(stripped + " " + marker + chunk[len(stripped):])
        else:
            out.append(chunk)
        pos = end
    tail = answer[pos:]
    if tail.strip() and not re.search(r"\[\d+\]", tail):
        stripped = tail.rstrip()
        out.append(stripped + " " + marker + tail[len(stripped):])
    else:
        out.append(tail)
    return "".join(out)

def _parse_gemini_json(raw: str):
    txt = (raw or "").strip()
    looks_json = _json_shaped(txt)
    m = re.search(r"\{.*\}", txt, re.S)
    if m:
        try:
            obj = json.loads(m.group(0))
        except Exception:
            obj = None
        if isinstance(obj, dict) and isinstance(obj.get("answer"), str):
            rc = obj.get("citations", [])
            cited = []
            for x in (rc if isinstance(rc, list) else []):
                try:
                    cited.append(int(x))
                except Exception:
                    pass
            return obj["answer"], cited
        if looks_json:
            # JSON-shaped output with missing/invalid 'answer' field (or broken
            # JSON): reject so generate_answer falls back instead of returning
            # the raw JSON payload string to the user.
            return "", []
    return txt, []

def generate_answer(question, context, history=None) -> tuple[str, list[dict], str]:
    """Returns (answer, citations, mode): gemini | extractive | abstain | guardrail.

    'gemini' is returned ONLY when a Gemini response passed strict citation
    validation. Any provider failure, invalid JSON, uncited answer or fabricated
    citation falls back after at most ONE constrained retry to extractive mode,
    which is always labelled 'extractive' (never 'gemini')."""
    if not context:
        return NO_ANSWER, [], "abstain"
    reason = "provider_unavailable"
    if is_live():
        prompt = build_prompt(question, context, history)
        for attempt in range(2):  # initial + ONE constrained retry on invalid citations
            raw = generate_text(prompt)
            if not raw:
                reason = f"generation_failed:{LLM_STATS.get('last_error') or 'empty_response'}"
                break
            ans, json_cited = _parse_gemini_json(raw)
            ans = _normalize_citation_markers((ans or "").strip())
            if not ans:
                reason = "invalid_json_shape" if _json_shaped(raw) else "empty_answer"
                break
            if NO_ANSWER[:20] in ans or SAFE_REFUSAL[:20] in ans:
                is_no_answer = NO_ANSWER[:20] in ans
                log.info("Gemini abstained (reason=%s)", "model_no_answer" if is_no_answer else "model_safe_refusal")
                return (NO_ANSWER if is_no_answer else SAFE_REFUSAL), [], "abstain"
            json_valid = sorted({i for i in json_cited if 1 <= i <= len(context)})
            json_invalid = [i for i in json_cited if not (1 <= i <= len(context))]
            if json_valid:
                ans = _attach_citation_markers(ans, json_valid)
            ans_ids = {int(x) for x in re.findall(r"\[(\d+)\]", ans)}
            ids_to_use = sorted(i for i in ans_ids if 1 <= i <= len(context))
            mm = {n: _chunk_moments(context[n - 1], question, limit=50) for n in ids_to_use}
            es = {n: [str(r.get("label", "")) for r in _chunk_records(context[n - 1])[:12] if r.get("label")]
                  for n in ids_to_use}
            cites = make_citations(context, ids_to_use, question, moment_map=mm, extra_support=es)
            ans_clean = strip_invalid_citations(ans, cites)
            if ids_to_use and validate_citations(ans_clean, cites, context=context):
                log.info("Gemini answer accepted (attempt=%s citations=%s structured_ids=%s)",
                         attempt + 1, len(cites), len(json_valid))
                return ans_clean, cites, "gemini"
            if not ids_to_use:
                reason = "citations_out_of_range" if (ans_ids or json_cited) else "missing_citations"
            else:
                reason = "citation_validation_failed"
            log.warning("Gemini answer rejected (attempt=%s reason=%s valid_ids=%s "
                        "structured_ids=%s out_of_range_ids=%s)",
                        attempt + 1, reason, len(ids_to_use), len(json_cited), len(json_invalid))
            prompt = prompt + ("\n\nYour previous answer failed citation validation. "
                               "Reply ONLY with JSON {\"answer\": \"...\", \"citations\": [..]} "
                               "and put inline [n] markers from the evidence IDs after every "
                               "factual statement.\n")
    ans, cites = extractive_answer(question, context)
    if ans == NO_ANSWER:
        log.warning("Extractive fallback produced no answer (reason=%s)", reason)
        return ans, [], "abstain"
    log.warning("Gemini fallback to extractive (reason=%s)", reason)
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
        log.info("Answer mode=guardrail (reason=guardrail_request)")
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
        log.info("Answer mode=abstain (reason=insufficient_evidence)")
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
    log.info("Answer mode=%s citations=%s status=%s", mode, len(cites), status)
    return {"answer": ans, "citations": cites, "context": context, "mode": mode,
            "status": status, "request_id": request_id, "retried": retried,
            "retrieval_ms": retrieval_ms, "generation_ms": generation_ms,
            "response_ms": (time.time() - t0) * 1000,
            "sufficient": mode != "abstain", "evidence": metrics, "guardrail": False}
