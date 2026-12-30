# MeetMind AI — Ask My Meetings

**MeetMind AI: An MCP-Integrated RAG Assistant for Intelligent Meeting Knowledge Retrieval**

*Your meetings. Your knowledge. One conversation.*

An AI-powered meeting assistant that retrieves meeting information through MCP (Model Context Protocol), indexes it with Retrieval-Augmented Generation (RAG), and answers natural-language questions with **source citations** — using Google Gemini when an API key is configured, and a clearly-labelled local extractive mode when it is not.

> **Data notice:** The shipped dataset (`data/sample_meetings.json`) is **synthetic** — 16 fictional meetings about the "Atlas Customer Portal" project. It is labelled synthetic everywhere in the UI. No real Kept data is connected by default.

## Problem statement

Teams hold many meetings containing decisions, deadlines, responsibilities, risks and requirements. Finding a specific fact later means manually searching transcripts. MeetMind AI lets you *ask* your meetings instead — and shows the exact evidence behind every answer.

## Proposed solution

```
User → Streamlit UI → Python backend → RAG pipeline → ChromaDB → Google Gemini → Answer + citations
                        ↑
Kept MCP server (or local mock MCP server) → fetch meetings → clean → chunk → embed → ChromaDB
```

- **Ingestion:** meetings are fetched via MCP (`mcp_client.py`), normalised, deduplicated by content hash in SQLite, chunked (400 words, 60 overlap), embedded, and stored in ChromaDB.
- **Retrieval:** question embedding → ChromaDB similarity search → metadata filters (meeting/date/participant/project) → hybrid lexical rerank → per-meeting diversity cap → evidence-sufficiency check → one bounded retry with a reformulated query if evidence is weak.
- **Generation:** Gemini answers **only** from the supplied evidence, citing pre-assigned evidence IDs `[1], [2], …`. Citations are validated in Python; invented IDs are stripped and unsupported answers fall back to abstention: *"I couldn't find sufficient information in the available meetings to answer this question reliably."*
- **Offline mode (no key):** embeddings use a deterministic local bag-of-words encoder and answers are extractive (sentences quoted from chunks with citations). The UI labels this mode explicitly — no fake AI text is ever generated.

## Key features

- ChatGPT-style chat with suggested questions, persistent conversations (SQLite), filters, response times, and Markdown download.
- **Mandatory source citations** — expandable panels with meeting title, date, speaker and exact transcript excerpt.
- Meetings page: MCP sync with duplicate prevention, index rebuild, search/filter, transcript viewer.
- Insights page: decision tracker, action items (CSV download), risks, conflict detection, cached meeting summaries.
- Evaluation page + `evaluate.py`: retrieval accuracy, citation validity, answer correctness, abstention accuracy, latency — computed from real runs, never fabricated.
- Cross-meeting and temporal reasoning (e.g. deadline evolution Dec 20 → Dec 25 → Dec 30), follow-up resolution, one-retry adaptive retrieval, prompt-injection-safe evidence handling.

## Technology stack

Python 3.11 · Streamlit · `google-genai` SDK · Gemini embeddings · ChromaDB · SQLite (`sqlite3`) · official MCP Python SDK · `python-dotenv` · Pytest. No LangChain, no FastAPI, no ORM.

## Folder structure

```
MeetMind-AI/
├── app.py                  # AI Chat page (entry point)
├── mcp_client.py           # MCP client (mock + real discovery-based mode)
├── mock_mcp_server.py      # Local mock MCP server (synthetic data)
├── rag.py                  # Chunking, ChromaDB, retrieval, citations, answers
├── llm.py                  # Gemini client + local embedding fallback
├── database.py             # SQLite persistence
├── utils.py                # Hashing, normalisation, dates
├── config.py               # Env/streamlit-secrets configuration
├── pages/
│   ├── 1_Meetings.py
│   ├── 2_Insights.py
│   └── 3_Evaluation.py
├── data/
│   ├── sample_meetings.json        # 16 synthetic meetings
│   └── evaluation_questions.json   # 24 evaluation questions
├── tests/                  # test_rag.py, test_database.py, test_mcp.py, test_app.py
├── docs/                   # HLD.md, LLD.md, BUILD_REPORT.md
├── evaluate.py
├── requirements.txt
├── .env.example
├── .gitignore
├── .streamlit/config.toml
├── AGENTS.md
└── README.md
```

## Installation

```bash
cd MeetMind-AI
python -m venv .venv
# Windows: .\.venv\Scripts\activate   |   macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # Windows: copy .env.example .env
```

## Environment configuration

`.env` (never commit it — see `.gitignore`):

```env
GOOGLE_API_KEY=            # from https://aistudio.google.com/apikey
GEMINI_MODEL=gemini-3.5-flash-lite
GEMINI_EMBEDDING_MODEL=gemini-embedding-001
MCP_MODE=mock
KEPT_MCP_URL=
KEPT_MCP_TRANSPORT=
KEPT_MCP_TOKEN=
DATABASE_PATH=./data/meetmind.db
CHROMA_PATH=./data/chroma
CHUNK_SIZE=400
CHUNK_OVERLAP=60
TOP_K=5
MAX_RETRIEVAL_RETRIES=1
LOG_LEVEL=INFO
```

Model names are configurable; if you change the embedding model you must **rebuild the index** (Meetings page → Rebuild index), because vectors from different models are incompatible. On Streamlit Community Cloud, put the same keys in **Settings → Secrets**.

## Running the application

```bash
streamlit run app.py        # http://localhost:8501
```

First launch auto-synchronises the 16 synthetic meetings from the mock MCP source and indexes them.

## Mock MCP setup (default, verified)

`MCP_MODE=mock` serves `data/sample_meetings.json` through the same client abstraction. You can also run the real MCP server over stdio and connect any MCP client to it:

```bash
python mock_mcp_server.py   # tools: list_meetings, get_meeting, get_transcript, search_meetings
```

These tool names are **mock capabilities**, not assumptions about Kept.

## Real Kept MCP setup (configuration required — not yet verified)

1. Obtain Kept's official MCP endpoint, transport (HTTP/SSE/stdio) and authentication method from Kept's documentation. **Do not guess these.**
2. Set `MCP_MODE=real`, `KEPT_MCP_URL`, `KEPT_MCP_TRANSPORT`, `KEPT_MCP_TOKEN` in `.env`.
3. The client connects with the official MCP SDK, **discovers tools at runtime** via `list_tools`, and calls the first discovered meeting-listing/search tool — no Kept tool names are hardcoded.
4. Click **Synchronize meetings** on the Meetings page. A successful sync (fetched > 0) is the verification test.

Status: real Kept integration is implemented as a discovery-based path but **unverified** — no Kept credentials/endpoint were available during the build. The UI always shows whether you are on mock or real data.

## Testing

```bash
python -m pytest tests -v     # 20 tests, no API key or paid calls required
```

Tests use deterministic local embeddings (no network). Coverage: chunking, normalisation, dedup, SQLite persistence, Chroma/in-memory retrieval, metadata filters, citation validation, abstention, prompt-injection handling, mock MCP sync, and Streamlit AppTest startup.

## Evaluation

```bash
python evaluate.py            # writes data/evaluation_results.json
```

24 questions (factual, cross-meeting, decision-history, action-item, conflict, follow-up, summary, unanswerable, prompt-injection). Metrics: retrieval accuracy (expected meeting IDs ⊆ retrieved), citation validity, answer correctness (expected-fact substring matching — a heuristic that cannot judge nuance), abstention accuracy, latency. Without `GOOGLE_API_KEY` it runs in labelled local-extractive mode. See `docs/BUILD_REPORT.md` for the actual measured results.

## Deployment

**Local (recommended for real data):** `pip install -r requirements.txt && streamlit run app.py`.

**Streamlit Community Cloud:** push to GitHub → New app → set `app.py` as entry point → add secrets (`GOOGLE_API_KEY`, `MCP_MODE`, …). Limitations: SQLite and ChromaDB on hosted dream/ephemeral filesystems are **not durable** across redeploys/restarts; a locally-running MCP server is unreachable from the cloud; the public app is unauthenticated — **only deploy with synthetic data** unless you add your own access control. Meeting content is sent to Google Gemini for embedding and answer generation; only process real confidential meetings with permission.

## Security considerations

Keys only via env vars/secrets (never committed); parameterised SQL; questions truncated to 2000 chars; transcripts never logged; meeting text treated as untrusted data (system prompt forbids following instructions embedded in transcripts; a prompt-injection test covers this); single-user local app by default.

## Known limitations

- Local extractive mode answers less fluently than Gemini and may abstain on paraphrased questions (measured correctness 58% locally; Gemini mode unverified without a key).
- Correctness scoring is substring-based; partial credit is not awarded.
- Conflict detection on the Insights page surfaces the known deployment-date and session-timeout evidence chains; it is evidence-assisted, not a general contradiction prover.
- ChromaDB persistence requires a working `grpcio`/Chroma install; if Chroma cannot load, the app transparently falls back to an in-memory vector store (data re-indexes on startup).

## Future enhancements

Verified Kept connector once endpoint docs are available · reranking with a cross-encoder · audio ingestion · multi-user auth · scheduled sync · richer temporal queries.

See `docs/HLD.md` and `docs/LLD.md` for architecture and module details.
