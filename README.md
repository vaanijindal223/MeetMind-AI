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
├── mcp_client.py           # MCP client: MOCK_MCP (stdio) / REAL_KEPT / LOCAL_JSON
├── mock_mcp_server.py      # Local mock MCP server (synthetic data, real MCP)
├── rag.py                  # Segment chunking, hybrid retrieval, strict citations
├── insights.py             # Dynamic insights from SQLite (no hardcoded data)
├── llm.py                  # Gemini client + local embedding fallback
├── database.py             # SQLite: meetings, segments, structured rows, logs
├── utils.py                # Segment parsing, hashing, normalisation, dates
├── config.py               # Env/streamlit-secrets configuration
├── pages/
│   ├── 0_Overview.py  1_Meetings.py  2_Insights.py
│   ├── 3_Evaluation.py  4_Monitoring.py  5_Connection.py
├── data/
│   ├── sample_meetings.json        # 16 synthetic meetings
│   ├── evaluation_questions.json   # original 24 (immutable baseline)
│   └── evaluation_questions_v2.json# 58 cases, dev/held-out split
├── tests/                  # 70 tests (unit + MCP stdio integration + AppTest)
├── docs/                   # ARCHITECTURE, DATABASE_SCHEMA, MCP_INTEGRATION,
│                           # RAG_PIPELINE, TESTING/EVALUATION_REPORT, DEPLOYMENT,
│                           # MONITORING, AI_USAGE_AND_MISTAKES, INTERVIEW_GUIDE,
│                           # DEMO_SCRIPT, FINAL_BUILD_REPORT, HLD, LLD
├── .github/workflows/      # CI: pytest + evaluator
├── Dockerfile              # optional container run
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

## MCP modes (three, clearly separated)

| `MCP_MODE` | Mode | Behaviour |
|---|---|---|
| `mock` (default) | **MOCK_MCP** | **Actual MCP over stdio** to `mock_mcp_server.py` — the app really connects, discovers tools, and fetches detail/transcripts through the protocol ✅ verified by integration tests |
| `real` | **REAL_KEPT** | Kept over SSE/HTTP. Implemented with runtime tool discovery + schema validation, **pending external verification** — no endpoints/tool names assumed; values must come from Kept's official docs |
| `local_json` | **LOCAL_JSON** | Explicit offline fallback reading the JSON file directly (labelled *not MCP* in the UI) |

```bash
python mock_mcp_server.py   # standalone mock server (stdio): list_meetings, get_meeting, get_transcript, search_meetings
```

See `docs/MCP_INTEGRATION.md` for the workflow, SDK-2.x compatibility fixes, and Kept configuration. The Connection page shows live mode/tool/sync status.

> **Live deployment:** https://meetmind-ai-app.streamlit.app/ (synthetic mock data; Gemini verified live — embeddings 200 OK, generation via `gemini-3.5-flash-lite`).

## Testing

```bash
python -m pytest tests -v     # 70 tests, no API key or paid calls required
python -m pytest tests --cov=rag --cov=database --cov=mcp_client --cov=insights --cov=utils --cov=llm --cov=evaluate --cov-report=term-missing
```

Coverage includes: transcript parsing, chunk bounds, strict citation validation, hybrid retrieval, foreign-dataset insights, DB migration + session isolation, **real stdio MCP integration**, embedding-compatibility guard, evaluator units + a full dev-split run, and AppTest for all 7 pages. Core-module coverage ≈82%. See `docs/TESTING_REPORT.md`.

## Evaluation

```bash
python evaluate.py            # all 58 v2 cases (offline-deterministic by default)
python evaluate.py --split heldout
```

Dataset **v2.0** (`data/evaluation_questions_v2.json`): the original 24 cases verbatim + 34 new (timestamps/speakers, follow-ups, topic-switch, ambiguous, guardrails), dev/held-out split. Eligible-only metrics: retrieval hit **0.959**, Recall@K 0.922, MRR 0.652, citation validity **1.000**, timestamp/speaker accuracy 1.000, correctness 0.756, abstention 1.000 (offline run, 47/58 passed; original subset 20/24 vs 13/24 baseline). Full before/after + per-question analysis: `docs/EVALUATION_REPORT.md`.

## Deployment

**Local (recommended for real data):** `pip install -r requirements.txt && streamlit run app.py`.

**Streamlit Community Cloud:** push to GitHub → New app → set `app.py` as entry point → add secrets (`GOOGLE_API_KEY`, `MCP_MODE`, …). Limitations: SQLite and ChromaDB on hosted dream/ephemeral filesystems are **not durable** across redeploys/restarts; a locally-running MCP server is unreachable from the cloud; the public app is unauthenticated — **only deploy with synthetic data** unless you add your own access control. Meeting content is sent to Google Gemini for embedding and answer generation; only process real confidential meetings with permission.

## Security considerations

Keys only via env vars/secrets (never committed); parameterised SQL; questions truncated to 2000 chars; transcripts never logged; meeting text treated as untrusted data (system prompt forbids following instructions embedded in transcripts; a prompt-injection test covers this); single-user local app by default.

## Known limitations

- Offline correctness is 0.756 (v2, deterministic scoring); live Gemini generation is verified working on the deployed app, but a full live 58-question run is a manual quota step (see `docs/EVALUATION_REPORT.md`).
- Four original-24 questions still fail *offline* correctness on exact-phrase rubric grounds despite correct retrieval/answers (documented per-question — originals are immutable).
- Conflict detection pairs topic-linked decisions from stored records; it flags candidates for review and only claims resolution with supersession evidence.
- SQLite/ChromaDB are single-instance and ephemeral on Streamlit Cloud (auto re-sync on boot); session-scoped history is demo isolation, **not authentication** — private data needs real accounts.
- ChromaDB persistence requires a working `grpcio`/Chroma install; if Chroma cannot load, the app transparently falls back to an in-memory vector store (data re-indexes on startup).

## Future enhancements

Verified Kept connector once endpoint docs are available · reranking with a cross-encoder · audio ingestion · multi-user auth · scheduled sync · richer temporal queries.

See `docs/HLD.md` and `docs/LLD.md` for architecture and module details.
