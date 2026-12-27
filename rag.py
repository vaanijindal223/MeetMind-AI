"""RAG pipeline: chunking, ChromaDB indexing/retrieval, evidence check,
retry, grounded answer generation (Gemini or extractive fallback), citations."""
from __future__ import annotations
import json, logging, math, re, time
from config import CONFIG
from llm import embed_texts, embed_question, generate_text, SYSTEM_PROMPT, is_live
from utils import stable_chunk_id, content_hash, date_in_range

log = logging.getLogger("meetmind.rag")
NO_ANSWER = "I couldn't find sufficient information in the available meetings to answer this question reliably."

# ---------------- chunking ----------------
def chunk_text(text: str, chunk_size: int = 400, overlap: int = 60) -> list[str]:
    """Word-based chunking with overlap; prefers line/paragraph flow (speaker turns kept intact as units)."""
    if not text or not text.strip():
        return []
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    units = lines if lines and max(len(ln.split()) for ln in lines) < chunk_size else re.split(r"\n\s*\n", text)
    # hard-split any unit longer than chunk_size+overlap by words
    split_units = []
    for u in units:
        words = u.split()
        if len(words) <= chunk_size + overlap:
            split_units.append(u)
        else:
            step = max(chunk_size - overlap, 1)
            for i in range(0, len(words), step):
                split_units.append(" ".join(words[i:i + chunk_size]))
    units = split_units
    chunks, cur, cur_words = [], [], 0
    for unit in units:
        w = len(unit.split())
        if cur and cur_words + w > chunk_size:
            chunks.append(" ".join(cur))
            # overlap tail by words (not whole units, to bound chunk size)
            if overlap > 0:
                tail_text = " ".join(" ".join(cur).split()[-overlap:])
                cur, cur_words = ([tail_text] if tail_text else []), len(tail_text.split())
            else:
                cur, cur_words = [], 0
        cur.append(unit); cur_words += w
        while cur_words > chunk_size * 2:  # very long unit: hard split
            words = " ".join(cur).split()
            chunks.append(" ".join(words[:chunk_size]))
            cur = [" ".join(words[chunk_size - overlap:])]; cur_words = len(cur[0].split())
    if cur:
        chunks.append(" ".join(cur))
    return [c for c in chunks if c.strip()]

# ---------------- vector store ----------------
class VectorStore:
    def __init__(self, path: str):
        self.path = path
        self.mode = "memory"
        self.docs: list[dict] = []  # memory fallback: {id,text,metadata,embedding}
        try:
            import chromadb
            self._client = chromadb.PersistentClient(path=path)
            self._col = self._client.get_or_create_collection("meetmind_meetings")
            self.mode = "chroma"
            log.info("ChromaDB persistent store at %s", path)
        except Exception as e:
            log.warning("ChromaDB unavailable (%s); using in-memory vector store", e)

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

    def search(self, query_emb, n: int = 10):
        if self.mode == "chroma":
            if self._col.count() == 0: return []
            res = self._col.query(query_embeddings=[query_emb], n_results=min(n, self._col.count()))
            out = []
            for i, doc in enumerate(res["documents"][0]):
                dist = res["distances"][0][i] if res.get("distances") else 0.0
                out.append({"id": res["ids"][0][i], "text": doc,
                            "metadata": res["metadatas"][0][i], "score": 1.0 - float(dist)})
            return out
        scored = []
        for d in self.docs:
            e = d["embedding"]
            if len(e) != len(query_emb):  # dimension guard (model change -> rebuild)
                continue
            dot = sum(a * b for a, b in zip(e, query_emb))
            scored.append({**d, "score": dot})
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

def ensure_indexed(meetings: list[dict], store: VectorStore | None = None) -> bool:
    """Index all meetings if the vector store is empty (e.g. fresh process with
    in-memory fallback, or first run after DB restore). Returns True if it indexed."""
    store = store or get_store()
    if store.count() == 0 and meetings:
        index_meetings(meetings, store=store)
        return True
    return False

# ---------------- indexing ----------------
def index_meetings(meetings: list[dict], store: VectorStore | None = None) -> dict:
    store = store or get_store()
    texts, metas, ids = [], [], []
    for m in meetings:
        store.delete_meeting(m["meeting_id"])  # idempotent rebuild per meeting
        chunks = chunk_text(m.get("transcript", ""), CONFIG["chunk_size"], CONFIG["chunk_overlap"])
        for idx, ch in enumerate(chunks):
            cid = stable_chunk_id(m["meeting_id"], idx, ch)
            ids.append(cid); texts.append(ch)
            metas.append({"meeting_id": m["meeting_id"], "title": m.get("title", ""),
                          "date": m.get("date", ""), "participants": ", ".join(m.get("participants") or []),
                          "project": m.get("project", ""), "source_url": m.get("source_url", ""),
                          "content_hash": m.get("content_hash", "")})
    if not texts:
        return {"chunks": 0, "meetings": len(meetings), "provider": "none"}
    embs, provider = embed_texts(texts)
    store.upsert(ids, texts, embs, metas)
    log.info("Indexed %d chunks from %d meetings (%s embeddings)", len(texts), len(meetings), provider)
    return {"chunks": len(texts), "meetings": len(meetings), "provider": provider}

# ---------------- retrieval ----------------
def _apply_filters(results, filters):
    if not filters: return results
    out = []
    for r in results:
        md = r["metadata"]
        if filters.get("meeting_id") and md.get("meeting_id") != filters["meeting_id"]: continue
        if filters.get("project") and md.get("project") != filters["project"]: continue
        if filters.get("participant") and filters["participant"].lower() not in (md.get("participants") or "").lower(): continue
        if not date_in_range(md.get("date", ""), filters.get("date_start"), filters.get("date_end")): continue
        out.append(r)
    return out

def retrieve_context(question: str, filters=None, top_k: int | None = None, store=None) -> list[dict]:
    store = store or get_store()
    top_k = top_k or CONFIG["top_k"]
    qemb, _ = embed_question(question)
    raw = store.search(qemb, n=max(top_k * 4, 20))
    raw = _apply_filters(raw, filters)
    # Hybrid rerank: embedding score + lexical content-word overlap (helps local-mode precision)
    qwords = _content_words(question)  # defined below; resolved at call time
    def rerank(r):
        cw = _content_words(r["text"])
        lex = len(qwords & cw) / max(len(qwords), 1)
        return r.get("score", 0.0) + 0.5 * lex
    raw.sort(key=rerank, reverse=True)
    # dedupe by content hash; cap 2 chunks per meeting for diversity, then fill
    seen, out, per_meeting = set(), [], {}
    deferred = []
    for r in raw:
        h = content_hash(r["text"][:200])
        if h in seen: continue
        seen.add(h)
        mid = r["metadata"].get("meeting_id", "")
        if per_meeting.get(mid, 0) >= 2:
            deferred.append(r); continue
        per_meeting[mid] = per_meeting.get(mid, 0) + 1
        out.append(r)
        if len(out) >= top_k: break
    for r in deferred:
        if len(out) >= top_k: break
        out.append(r)
    return out

_STOPWORDS = set("what who when where why how is are was were the a an did does our we you they this that with from have has had will would can could should".split())

def _stem(w: str) -> str:
    for suf in ("ies", "ing", "ed", "es", "s"):
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            return w[: -len(suf)] + ("y" if suf == "ies" else "")
    return w

def _content_words(text: str) -> set:
    return {_stem(w) for w in re.findall(r"[a-z]+", (text or "").lower()) if w not in _STOPWORDS and len(w) > 2}

def evidence_sufficient(context, question: str) -> bool:
    """Heuristic sufficiency: at least one chunk sharing >=2 content words with the question
    (or >=1 for very short questions). Guards against hash-collision false positives."""
    if not context: return False
    qwords = _content_words(question)
    need = 1 if len(qwords) <= 2 else 2
    for c in context:
        if len(qwords & _content_words(c["text"])) >= need:
            return True
    return False

def reformulate(question: str) -> str:
    # Lightweight query expansion: add meeting synonyms, strip filler
    q = re.sub(r"\b(was|were|did|does|the|a|an)\b", "", question.lower())
    return q.strip() + " decision deadline action responsible"

# ---------------- prompt & answer ----------------
def build_prompt(question, context, history=None):
    ev = []
    for i, c in enumerate(context, 1):
        md = c["metadata"]
        ev.append(f"[{i}] Meeting: {md.get('title','')} | Date: {md.get('date','')} | MeetingID: {md.get('meeting_id','')}\n{c['text'][:1200]}")
    hist = ""
    if history:
        hist = "\nConversation so far (for follow-up resolution only):\n" + "\n".join(
            f"{h.get('role','')}: {str(h.get('content',''))[:300]}" for h in history[-6:])
    return f"{SYSTEM_PROMPT}\n{hist}\n\nEvidence:\n" + "\n\n".join(ev) + f"\n\nQuestion: {question}"

def make_citations(context, cited_ids=None):
    cites = []
    chosen = cited_ids if cited_ids else range(1, len(context) + 1)
    for n in chosen:
        if 1 <= n <= len(context):
            c, md = context[n - 1], context[n - 1]["metadata"]
            # extract speaker/timestamp if present in text
            spk = re.search(r"([A-Za-z ]+):", c["text"])
            cites.append({"id": n, "meeting_id": md.get("meeting_id", ""), "title": md.get("title", ""),
                          "date": md.get("date", ""), "speaker": spk.group(1).strip() if spk else "",
                          "timestamp": "", "excerpt": c["text"][:500],
                          "source_url": md.get("source_url", "")})
    return cites

def extractive_answer(question, context):
    """Offline grounded answer: pick most relevant sentences. Clearly labelled, never fabricated.
    Abstains unless a sentence shares >=2 content words with the question (>=1 for short ones)."""
    qwords = _content_words(question)
    need = 1 if len(qwords) <= 2 else 2
    sentences = []
    for i, c in enumerate(context, 1):
        for s in re.split(r"(?<=[.!?])\s+", c["text"]):
            s = s.strip()
            if len(s) < 15: continue
            overlap = len(qwords & _content_words(s))
            sentences.append((overlap, s, i))
    sentences.sort(key=lambda x: -x[0])
    if not sentences or sentences[0][0] < need:
        return NO_ANSWER, []
    picked, used = [], set()
    for ov, s, i in sentences:
        if ov < need and picked: continue
        if s[:60] in used: continue
        used.add(s[:60]); picked.append((s, i))
        if len(picked) >= 4: break
    if not picked:
        return NO_ANSWER, []
    answer = " ".join(f"{s} [{i}]" for s, i in picked)
    return answer, make_citations(context, sorted({i for _, i in picked}))

def validate_citations(answer: str, sources: list[dict]) -> bool:
    ids = {s["id"] for s in sources}
    cited = {int(x) for x in re.findall(r"\[(\d+)\]", answer or "")}
    return cited.issubset(ids) if cited else len(ids) > 0

def strip_invalid_citations(answer: str, sources: list[dict]) -> str:
    valid = {s["id"] for s in sources}
    def rep(m):
        return m.group(0) if int(m.group(1)) in valid else ""
    return re.sub(r"\[(\d+)\]", rep, answer or "").strip()

def generate_answer(question, context, history=None) -> tuple[str, list[dict], str]:
    """Returns (answer, citations, mode). mode: gemini | extractive | abstain"""
    if not context:
        return NO_ANSWER, [], "abstain"
    if is_live():
        raw = generate_text(build_prompt(question, context, history))
        if raw:
            cited = []
            m = re.search(r"\{.*\}", raw, re.S)
            if m:
                try:
                    obj = json.loads(m.group(0))
                    ans = obj.get("answer", "")
                    cited = [int(x) for x in obj.get("citations", []) if str(x).isdigit()]
                except Exception:
                    ans = raw
            else:
                ans = raw
            if NO_ANSWER[:20] in ans:
                return NO_ANSWER, [], "abstain"
            cites = make_citations(context, cited or None)
            ans = strip_invalid_citations(ans, cites)
            if not validate_citations(ans, cites):
                ans2, cites2 = extractive_answer(question, context)
                return ans2, cites2, "extractive"
            return ans, cites, "gemini"
    ans, cites = extractive_answer(question, context)
    if ans == NO_ANSWER:
        return ans, [], "abstain"
    return ans, cites, "extractive"

def resolve_followup(question: str, history) -> str:
    """Append prior user topic for pronoun follow-ups like 'Who approved it?'."""
    if not history: return question
    low = question.lower()
    if any(w in low for w in (" it", " that", " he", " she", " they", " approved", " who ")) or len(question.split()) <= 5:
        prior = [h.get("content", "") for h in history if h.get("role") == "user"]
        if prior:
            return f"{prior[-1]} {question}"
    return question

def answer_question(question: str, history=None, filters=None, store=None) -> dict:
    t0 = time.time()
    q = resolve_followup(question, history or [])
    context = retrieve_context(q, filters, store=store)
    retrieval_ms = (time.time() - t0) * 1000
    retried = False
    if not evidence_sufficient(context, q) and CONFIG["max_retries"] > 0:
        retried = True
        extra = retrieve_context(reformulate(q), filters, store=store)
        seen = {c["id"] for c in context}
        for c in extra:
            if c["id"] not in seen:
                context.append(c); seen.add(c["id"])
        context = context[: CONFIG["top_k"] + 2]
    ans, cites, mode = generate_answer(question, context, history)
    total_ms = (time.time() - t0) * 1000
    return {"answer": ans, "citations": cites, "context": context, "mode": mode,
            "retried": retried, "retrieval_ms": retrieval_ms, "response_ms": total_ms,
            "sufficient": mode != "abstain"}
