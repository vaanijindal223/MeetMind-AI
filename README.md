# MeetMind AI — Ask My Meetings

**MeetMind AI: An MCP-Integrated RAG Assistant for Intelligent Meeting Knowledge Retrieval**

*Your meetings. Your knowledge. One conversation.*

An AI-powered meeting assistant that retrieves meeting information through MCP (Model Context Protocol), indexes it with Retrieval-Augmented Generation (RAG), and answers natural-language questions with **source citations** — using Google Gemini when an API key is configured, and a clearly-labelled local extractive mode when it is not.

> **Data notice:** The shipped dataset (`data/sample_meetings.json`) is **synthetic** — 16 fictional meetings about the "Atlas Customer Portal" project. It is labelled synthetic everywhere in the UI. No real Kept data is connected by default.

> **Deployment status (2026-12-31):** The final verified code `298d835` is **pushed to `origin/main`** and GitHub Actions passes (run `52773527184`). With the maintainer's authorization, Streamlit Secrets were set (`MCP_MODE = "mock"`, `PUBLIC_DEMO = true`, `GEMINI_MODEL = "gemini-3.5-flash-lite"`, `GEMINI_EMBEDDING_MODEL = "gemini-embedding-001"`, existing `GOOGLE_API_KEY` preserved) and the app rebooted. The live public demo at https://meetmind-ai-app.streamlit.app/ serves the final code in **public demo mode** (16 synthetic meetings, Gemini embeddings, admin actions disabled); post-fix smoke produced validated `Mode: gemini` answers for 3 of 4 factual prompts, plain-text summaries, and an honest `Mode: extractive` fallback for the timeline prompt. See `docs/DEPLOYMENT_VERIFICATION_REPORT.md` for exact verified state and live-vs-offline distinctions.

## Problem statement

Teams hold many meetings containing decisions, deadlines, responsibilities, risks and requirements. Finding a specific fact later means manually searching transcripts. MeetMind AI lets you *ask* your meetings instead — and shows the exact evidence behind every answer.

## Proposed solution

```
User → Streamlit UI (7 screens: app.py + pages/0–5) → rag.py / insights.py
                         ↑
Mock Kept-like MCP server (stdio MCP) → sync + dedup → SQLite + ChromaDB (cosine)
Gemini (when GOOGLE_API_KEY set) → embeddings + cited answers → strict Python validation
Offline (no key / provider failure) → local 384-dim hash embeddings + labelled extractive answers
```

- **Ingestion:** meetings are fetched via MCP (`mcp_client.py`), normalised, deduplicated by metadata-aware `content_hash` in SQLite, chunked from real speaker segments (`chunk_segments`, ≤400 words hard bound, 60-word overlap tail, synthetic `_tail` excluded from `segments_json`/`speakers`), embedded **before** replacing vectors, and stored in a cosine ChromaDB collection (`meetmind_version = "5"`). Structured decisions/action items/risks are linked to source moments in `structured_json`/`structured_text` metadata — never injected as fake transcript speakers.
- **Retrieval (filters-first):** metadata filters (meeting/date/participant/project plus `PUBLIC_DEMO` private-source removal) are applied to the full corpus **before** ranking. Hybrid score = `0.65 × min-max(semantic) + 0.35 × min-max(BM25)` (0 when `hi == lo`) plus generic title/speaker/participant/structured-record/person/summary boosts. `top_k` (default 5) widens to `max(top_k, 12)` for timeline or list/action/risk queries and `max(top_k, 8)` for ≤2-content-word queries. Diversity cap: 1 chunk/meeting for timelines, 2 otherwise, with deferred backfill and `content_hash(text[:200])` dedup. Weak evidence (`evidence_metrics`) triggers up to `max(MAX_RETRIEVAL_RETRIES, 0)` (1) reformulated retry capped at `top_k + 3` chunks, **re-verified** before generation.
- **Generation & moment citations:** Gemini (`gemini-3.5-flash-lite` default) answers from supplied evidence in JSON `{"answer": ..., "citations": [..]}` and cites evidence IDs `[1], [2], …` (`make_citations` `id` = 1-based chunk index). `validate_citations(ans, cites, context=ctx)` cross-checks every cited ID, meeting ID, clock time, speaker (`_same_person` token-set equality), trailing uncited claims, and claim support (`_content_supported`) against ground-truth chunk moments. If `segments_json` exists, a citation's timestamp comes **only from the cited moment itself** (empty → `"Timestamp unavailable"`). At most **one constrained Gemini retry** is attempted; invalid citations or provider failure fall back to local extractive answers **labelled `extractive`** — never labelled `gemini`. Abstention sentence: *"I couldn't find sufficient information in the available meetings to answer this question reliably."*
- **Offline mode (no key):** embeddings use a deterministic L2-normalised 384-dim MD5 feature-hash encoder (`local-hash-384`, `provider="local"`), and answers are extractive — real segment lines `[HH:MM] Speaker (Role): sentence [ev_id]` plus explicitly labelled linked structured-record lines (`Decision (status): …` / task labels with assignee/deadline/status), with prompt-injection sentences (`_INJECTION_STMT_RE`) excluded and a sentence-overlap gate before abstaining.

## Key features

- Chat (`app.py`) with suggested questions, session-owned persistent conversations (SQLite), metadata filters, response times, mode footer (`Mode: gemini | extractive | abstain | guardrail`), Markdown download, expandable moment citations, follow-ups, and conversation reopening.
- **Seven screens total:** AI Chat (`app.py`) + Overview (`pages/0_Overview.py`), Meetings (`1_Meetings.py`), Insights (`2_Insights.py`), Evaluation (`3_Evaluation.py`), Monitoring (`4_Monitoring.py`), Connection (`5_Connection.py`).
- Meetings page: real stdio MCP sync with duplicate prevention and full-snapshot reconciliation, manual index rebuild (when `PUBLIC_DEMO=false`), search/filter, transcript viewer.
- Insights page: DB-driven decision tracker, action items (CSV download), risks, auto-detected conflict/decision-history pairs, cached meeting summaries (offline record summary or Gemini summary on user click).
- Evaluation page + `evaluate.py`: eligible-only N/D metrics from actual runs; UI Run button is disabled in `PUBLIC_DEMO` and shows the committed offline snapshot. Monitoring page computes totals, rates, nearest-rank p95, and rule-based alerts from `query_logs`/`sync_logs`.
- `PUBLIC_DEMO` lockdowns, strict context-cross-checked citations, embedding-signature compatibility (`space_changed` reset only after successful embed), user guardrail pre-check and transcript injection filtering.

## Technology stack

Python 3.11 · Streamlit 1.69.0 · `google-genai` 3.12.0 · Gemini embeddings · ChromaDB 1.5.9 · SQLite (`sqlite3`) · official MCP Python SDK 2.4.1 · `python-dotenv` 1.2.5 · Pytest 9.2.0 / pytest-cov 7.1.0 (all 7 pinned in `requirements.txt`). No LangChain, no FastAPI, no ORM.

## Folder structure

```
MeetMind-AI/
├── app.py                  # AI Chat screen (entry point)
├── mcp_client.py           # MCP client: MOCK_MCP (stdio) / REAL_KEPT / LOCAL_JSON
├── mock_mcp_server.py      # Local mock MCP server (synthetic data, real MCP stdio)
├── rag.py                  # Segment chunking, hybrid retrieval, strict citations, extractive fallback
├── insights.py             # Dynamic insights from SQLite (no hardcoded data)
├── llm.py                  # Gemini client, batch embeddings + whole-batch local fallback, LLM_STATS, chat + plain-text summary prompts
├── database.py             # SQLite: meetings, segments, structured rows, chats, logs, index metadata
├── utils.py                # Segment parsing, hashing, normalisation, dates, live-action rate limiter
├── config.py               # Env/Streamlit-secrets configuration, is_public_demo()
├── evaluate.py             # 58-case deterministic evaluator (eligible-only N/D)
├── pages/                  # 6 pages (with app.py = 7 screens)
│   ├── 0_Overview.py  1_Meetings.py  2_Insights.py
│   ├── 3_Evaluation.py  4_Monitoring.py  5_Connection.py
├── data/
│   ├── sample_meetings.json        # 16 synthetic meetings
│   ├── evaluation_questions.json   # original 24 (unmodified vs git HEAD)
│   ├── evaluation_questions_v2.json# 58 cases, dev/held-out 29/29 (unmodified vs git HEAD)
│   ├── evaluation_results.json     # committed offline snapshot (58/58, provider local-extractive)
│   ├── citation_test_results.json  # committed citation robustness ledger (163/163)
│   └── evaluation_results_live.json# live/partial-live runs (GITIGNORED — never overwrites offline)
├── tests/                  # 17 test files, 138 collected tests (unit, stdio MCP, contract, security/rate-limit, AppTest)
├── docs/                   # HLD, LLD, ARCHITECTURE, RAG_PIPELINE, DATABASE_SCHEMA, MCP_INTEGRATION,
│                           # TESTING/EVALUATION_REPORT, CTO_AUDIT, FINAL_BUILD_REPORT, BUILD_REPORT,
│                           # DEPLOYMENT, DEPLOYMENT_VERIFICATION_REPORT, FINAL_SUBMISSION_CHECKLIST,
│                           # MONITORING, INTERVIEW_GUIDE, DEMO_SCRIPT, AI_USAGE_AND_MISTAKES,
│                           # COMPLETE_PROJECT_STUDY_GUIDE (self-contained beginner study guide)
├── .github/workflows/      # CI (ubuntu-latest, Python 3.11, MCP_MODE=mock): pytest + evaluate.py
├── Dockerfile              # optional local container run (Streamlit Cloud ignores it)
├── requirements.txt        # 7 pinned dependencies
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

Clean-install verification was run in a brand-new temporary venv from the 7 pins: network install + `pip check` succeeded and a 65-test unit + real stdio-MCP subset passed (65/65). Temp venv removed afterwards.

## Environment configuration

`.env` (never commit it — see `.gitignore`):

```env
GOOGLE_API_KEY=            # from https://aistudio.google.com/apikey (leave blank for offline mode)
GEMINI_MODEL=gemini-3.5-flash-lite
GEMINI_EMBEDDING_MODEL=gemini-embedding-001
MCP_MODE=mock
PUBLIC_DEMO=false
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

Model names are configurable. Changing embedding provider/model/dimension marks the index `space_changed` and triggers a clean collection reset **only after** new embeddings succeed. On Streamlit Community Cloud, put keys in **Settings → Secrets** (and **preserve** any existing `GOOGLE_API_KEY` value when editing other secrets).

When Gemini is live (`is_live()`), UI actions that consume Gemini quota are rate-limited in-process (`utils.check_rate_limit`): chat 12/min per browser session + 30/min app-wide; Insights summary 3/min per session + 12/min app-wide. Denied requests do not consume quota or persist. The limiter is thread-safe within one Streamlit process but **not distributed** across multiple replicas; offline extractive mode is unaffected.

## Running the application

```bash
python -m streamlit run app.py        # http://localhost:8501 (use `python -m streamlit` where .exe shims are blocked)
```

First launch auto-synchronises the 16 synthetic meetings from `MOCK_MCP` when the DB is empty, or runs `ensure_indexed` (which checks `index_hash`, format, signature, extra meetings, and prunes `extra_meetings`).

## MCP modes (three, clearly separated)

| `MCP_MODE` | Mode | Behaviour | Status |
|---|---|---|---|
| `mock` (default) | **MOCK_MCP** | **Actual MCP over stdio** to `mock_mcp_server.py` — client connects, runs `initialize` + `list_tools`, schema-validates tool roles, and calls list/detail/transcript tools | ✅ Verified through real stdio MCP communication (integration tests + browser checks) |
| `real` | **REAL_KEPT** | Kept over Streamable HTTP (`create_mcp_http_client(headers=...)`) or SSE (`sse_client`) with runtime tool discovery and schema validation | ⚠️ Implemented, **unverified** — no official Kept endpoint/credentials/docs available; never force-enabled in `PUBLIC_DEMO` |
| `local_json` | **LOCAL_JSON** | Reads `data/sample_meetings.json` directly via the same normalisation interface | ✅ Offline dev fallback — explicitly **not MCP** |

> Mock MCP integration verified through actual MCP communication. Real Kept integration implemented but pending official access and end-to-end verification.

## Testing

```bash
# Cross-platform (CI uses: python -m pytest tests -v with MCP_MODE=mock)
python -m pytest tests -v

# Coverage (8 backend modules; AppTest executes app.py + pages/ separately)
python -m pytest tests --cov=rag --cov=database --cov=mcp_client --cov=insights --cov=utils --cov=llm --cov=evaluate --cov=config --cov-report=term-missing

# Windows PowerShell in this workspace (parent pyproject.toml adds -q; run synchronously):
& .\.venv\Scripts\python.exe -u -m pytest tests -o addopts= *> $env:TEMP\meetmind_pytest.log
```

Measured final results (Python 3.11, Windows 11, **no local `GOOGLE_API_KEY`**):
- **138 collected → 137 passed, 1 skipped, 0 failed** (test time varies by run; CI run passed on Ubuntu/Python 3.11 for final code commit `298d835`).
- Only skip: `tests/test_gemini_contract.py::test_real_gemini_live_smoke_opt_in` — requires both `GOOGLE_API_KEY` and `MEETMIND_RUN_LIVE_TESTS=1`.
- **Statement coverage (8 modules): 88% total** (2161 statements, 267 missed; 1894 covered): `rag.py` 89%, `database.py` 94%, `evaluate.py` 90%, `insights.py` 95%, `llm.py` 90%, `mcp_client.py` 72%, `config.py` 76%, `utils.py` 92%. (`app.py`, `pages/*` are covered by AppTest outside that `--cov` sum; `mock_mcp_server.py` runs as a real stdio subprocess.)
- `tests/test_public_demo_security.py` now has **11 tests** (7 public-demo/isolation tests + 4 rate-limit tests, two of them AppTest-driven); 21 AppTest-oriented tests total.
- UI was also verified in a real Chromium browser on desktop (all 7 pages and interactions, 0 console errors), in headless Edge via CDP at 390×844 mobile viewport (no horizontal overflow, off-canvas sidebar, chat/citations work; DOM geometry metrics checked), and in a real browser with `PUBLIC_DEMO=true`. Full details: `docs/TESTING_REPORT.md`.

## Evaluation

```bash
python evaluate.py                      # all 58 v2 cases; offline run writes data/evaluation_results.json
python evaluate.py --split heldout
python evaluate.py --out path/to/live_or_custom.json
```

Dataset **v2.0** (`data/evaluation_questions_v2.json`, unmodified against git `HEAD`): 24 original cases preserved verbatim (`original: true`) + 34 new cases, `dev` 29 / `heldout` 29. Deterministic scoring only (no LLM judge); rubrics and `expected_facts` are never altered to inflate scores.

### Final measured offline results (provider = `local-extractive`, committed snapshot generated `2026-12-30T12:19:47.713027+00:00`)

| Metric (numerator/denominator + rate) | All 58 | dev (29) | heldout (29) | Original 24 subset |
|---|---|---|---|---|
| **Overall cases passed** | **58/58 (100%)** | **29/29 (100%)** | **29/29 (100%)** | **24/24 (100%)** |
| Retrieval hit rate (eligible cases) | 49/49 (1.000) | 25/25 (1.000) | 24/24 (1.000) | 18/18 (1.000) |
| Recall@K / MRR | 0.990 / 0.687 | 0.980 / 0.718 | 1.000 / 0.655 | 0.972 / 0.542 |
| Citation validity (answered cases) | 49/49 (1.000) | 25/25 (1.000) | 24/24 (1.000) | 18/18 (1.000) |
| Answer correctness (answered cases) | 49/49 (1.000) | 25/25 (1.000) | 24/24 (1.000) | 18/18 (1.000) |
| Timestamp accuracy (eligible w/ citations) | 2/2 (1.000) | 1/1 (1.000) | 1/1 (1.000) | **n/a (`null`) — 0/0 eligible** |
| Speaker accuracy (eligible w/ citations) | 8/8 (1.000) | 3/3 (1.000) | 5/5 (1.000) | **n/a (`null`) — 0/0 eligible** |
| Abstention accuracy (abstain cases) | 9/9 (1.000) | 4/4 (1.000) | 5/5 (1.000) | 6/6 (1.000) |
| Incorrect refusal rate (answerable cases) | 0/49 (0.000) | 0/25 (0.000) | 0/24 (0.000) | 0/18 (0.000) |
| Citation precision / coverage / evidence support | 0.411 / 0.990 / 0.907 | 0.442 / 0.980 / 0.955 | 0.379 / 1.000 / 0.857 | 0.390 / 0.972 / 0.833 |
| Avg / p95 latency · error rate | 27.2 / 48.6 ms · 0.0 | 26.1 / 39.8 ms · 0.0 | 28.2 / 49.7 ms · 0.0 | 28.2 / 48.6 ms · 0.0 |

- Baseline progression: **v1 baseline 13/24** on the original 24 (retrieval 0.875 with free credit, correctness 0.583, lenient citation 0.833, abstention 0.833, avg 2.9 ms, timestamps 0/35 populated) → **session-start v2 baseline 47/58** (dev 25/29, heldout 22/29, original 24 subset 20/24, retrieval 47/49 = 0.959, correctness 37/49 = 0.756, citation 1.000, abstention 1.000, incorrect refusal 0.163 = 8/49, p95 32.7 ms) → **final 58/58 and original 24/24**.
- The session-start v2 baseline failed 13 cases: **11 baseline failures** at 1-based positions `[4, 7, 8, 16, 30, 34, 39, 42, 47, 48, 56]` (covering the highlighted Q04/Q07/Q08/Q16 at positions 4, 7, 8, 16) plus **2 false refusals** at positions 18 and 46. All 13 now pass via generic retrieval/synonym/structured-record-linking/extractive-selection fixes with **zero edits to `expected_facts` or rubric files**. Old v1 `Qxx` labels were non-positional labels (see `docs/EVALUATION_REPORT.md`).
- Generation breakdown: `generation_modes = {gemini: 0, extractive: 49, abstain: 5, guardrail: 4, error: 0}`, `gemini_verified_answers = 0`, `fallback_extractive_answers = 49`, `llm_stats` all zeros. Effective `provider` is derived from actual per-answer `mode` counts (`local-extractive` if 0 Gemini answers, `gemini` if 0 extractive, else `mixed-gemini+extractive-fallback`) — never from configured flags alone.
- **Repeatability:** a fresh end-of-cycle offline re-run to a temporary `--out` file with temporary `DATABASE_PATH`/`CHROMA_PATH` again produced **58/58** with zero per-case differences on every non-timing field (all 13 baseline positions pass as `extractive`); the committed snapshot was verified byte-unchanged. Latency on that re-run was 20.9 ms avg / 35.4 ms p95 (dev 20.6 / 33.5, heldout 21.1 / 35.4) — timing varies with machine load; all accuracy and citation metrics matched the committed snapshot exactly.

### Citation robustness ledger (`data/citation_test_results.json`)

`tests/test_citation_robustness.py` runs **11 scenario test functions (`test_sc01`–`test_sc11`)** containing **163 atomic assertions**: **163/163 (100%)** passed, deterministic and network-free. Metrics: speaker accuracy **18/18**, timestamp accuracy **16/16**, valid-citation acceptance **43/43**, invalid-citation rejection **73/73**, segment integrity **13/13**. Context cross-check (`context=ctx`) prevents forged caller moments/IDs from passing.

### Live Gemini status (kept strictly separate from offline numbers)

- **No full live 58-case Gemini run was executed**: no `GOOGLE_API_KEY` is present locally (a previously exposed key was rotated; its value is never requested or printed). No live evaluation result file exists; the committed `data/evaluation_results.json` remains the offline 58/58 snapshot.
- **Live cloud smoke on the final deployed code** (recorded in `docs/DEPLOYMENT_VERIFICATION_REPORT.md`; not a substitute for the 58-case live evaluation): the deployed app's index is embedded live with `gemini/gemini-embedding-001` (dim 3072, 16 chunks), and post-fix Insights **Generate summary** on uncached M02 rendered plain text (`Discussion points`, `Decisions`, `Action items`, `Risks`, `Open questions`), no raw JSON envelope. The focused fallback fix (`298d835`) binds structured JSON citation IDs as inline markers before the unchanged strict validator, normalizes grouped markers, logs safe reason codes, and versions the summary cache. Post-fix controlled live smoke on the deployed app: `What is the final deployment deadline?` → **`Mode: gemini`** (1029 ms, citations 1–4); `What tasks were assigned to Rahul?` → **`Mode: gemini`** (1839 ms, citations 1,2,4,7); follow-up `By when will he finish the migration scripts?` → **`Mode: gemini`** (1061 ms, citations 1–7); timeline `How has the deployment deadline changed over time?` → still `Mode: extractive` (1977 ms, citations 1–9); `Who won the 2026 FIFA World Cup?` → `Mode: abstain` (1304 ms, no citations). Citation expanders showed speaker/timestamp/evidence; strict validation was not weakened.
- **13 Gemini contract tests** in `tests/test_gemini_contract.py` (`test_01`–`test_13`) pass using a **mocked `FakeGeminiClient` (not live Gemini)** and verify embedding signatures/whole-batch fallback, chat JSON-mode config, plain-text summary prompt (no JSON request), invalid/blocked/empty/HTTP-500 handling, 429 backoff and extractive fallback, one citation retry then labelled fallback, cross-meeting synthesis, follow-ups, abstention, guardrails/injection, effective-provider labelling, index signature rebuild, structured JSON citation binding, grouped marker normalization, and safe reason-code logs without key/question/answer leakage. Plus 1 skipped opt-in live smoke test.
- **Model support verified against official Google documentation**: `gemini-3.5-flash-lite` is a stable/GA model supporting structured output (JSON); `gemini-embedding-001` is a stable text embedding model (2048-token input limit, configurable dimensions 128–3072; the app requests 3072).
- **Historical v1-era cloud live check** (not this final code): on `43f6c75` the deployed v1 app showed `batchEmbedContents 200 OK` and `Mode: gemini` after `gemini-2.5-flash` retired (404) and the default changed to `gemini-3.5-flash-lite`. Any run with ≥1 verified Gemini answer is written by CLI `evaluate.py` to gitignored `data/evaluation_results_live.json`, never overwriting `data/evaluation_results.json` (the UI Run button explicitly targets `evaluation_results.json` and is disabled in `PUBLIC_DEMO`).

## Deployment

**Local (recommended for real data):** `pip install -r requirements.txt && python -m streamlit run app.py`.

**Streamlit Community Cloud (public demo — applied 2026-12-30; post-fix smoke 2026-12-31):** Secrets are set to `MCP_MODE = "mock"`, `PUBLIC_DEMO = true`, `GEMINI_MODEL = "gemini-3.5-flash-lite"`, `GEMINI_EMBEDDING_MODEL = "gemini-embedding-001"` with the existing `GOOGLE_API_KEY` preserved. The maintainer saved Secrets and clicked **Reboot app** (Reboot clears ephemeral SQLite/Chroma so the next boot auto-syncs 16 synthetic meetings and builds a fresh compatible index via `ensure_synced`/`ensure_indexed`; the manual Rebuild button is intentionally disabled when `PUBLIC_DEMO=true`; the deployed app later auto-picked up fix commit `298d835`). Verified live: 16 meetings indexed, 16 chunks, Gemini embedding signature `dim: 3072`, 17 decisions / 18 action items / 16 risks, 4 mock MCP tools discovered, admin buttons disabled, committed 58/58 snapshot displayed, plus the post-fix `Mode: gemini` / `Mode: extractive` / `Mode: abstain` chat smoke and plain-text summary check recorded in `docs/DEPLOYMENT_VERIFICATION_REPORT.md`. Do **not** change Secrets or reboot production without maintainer authorization. See `docs/DEPLOYMENT.md` and `docs/DEPLOYMENT_VERIFICATION_REPORT.md`.

Limitations of hosted public demo: SQLite and ChromaDB are **ephemeral and single-instance** (reset on reboot/redeploy; app auto-syncs synthetic mock data on empty DB); a locally-running stdio MCP server is only reachable by a cloud app because the repo ships `mock_mcp_server.py` and spawns it locally on the host; the public app is unauthenticated — **only deploy with synthetic data**. When a Gemini key is active, meeting content is sent to Google Gemini for embedding and generation; only process real confidential meetings with permission.

## Security considerations

- **Secrets:** keys only via env vars/Streamlit Secrets (`.env` gitignored); never printed or logged (`llm.py` logs exception class names / error categories only, `LLM_STATS` holds counters and error category strings). `pip` dependency pins minimal and exact.
- **`PUBLIC_DEMO = true` guarantees (tested in `tests/test_public_demo_security.py` and real browser):**
  - `MeetingClient` coerces `REAL_KEPT` → `MOCK_MCP`; `_transport_cm`, `discover_tools`, and `sync_meetings` raise `MCPError` if `REAL_KEPT` is requested in public demo. Verified in a real browser with a bogus `KEPT_MCP_URL` pointing to an unreachable `.invalid` host: boot used only local stdio `MOCK_MCP` (16 synthetic meetings).
  - UI admin actions disabled: Meetings `Synchronize meetings` and `Rebuild index`, Evaluation `Run evaluation`, Connection `Discover tools now` (read-only local mock tool listing still runs on Connection page load).
  - Data reads filter `synthetic_only=True` (`app.py` auto-sync/`ensure_indexed`, Overview, Insights meeting list, Monitoring, sidebar) and retrieval/indexing exclude non-synthetic `source_mode` (`real`, `real_kept`, `kept`).
  - Full-snapshot reconciliation deletes **only** rows with `source_mode in ("mock", "mock_mcp", "local_json")` — it can never delete non-synthetic rows.
  - Committed `data/evaluation_results.json` is displayed without running evaluation in the UI. Nuance: Insights **Generate summary** is a user-clicked button, not an automatic bulk job — it reads `db.get_insight` cache first using the prompt-versioned `summary_cache_key()` (`SUMMARY_CACHE_VERSION = "summary-prompt-v2"`), otherwise calls Gemini (`llm_summarize`) only if `is_live()` on the selected **synthetic-only** meeting (returning plain text from the dedicated `SUMMARY_PROMPT`), otherwise shows the offline summary from stored DB records. When live, this button is limited to 3/min per session + 12/min app-wide.
- **Live-action rate limiting:** `utils.check_rate_limit` (thread-safe sliding window, in-process only) protects live Gemini quota for chat (12/min per session, 30/min app-wide) and summaries (3/min per session, 12/min app-wide). Denied requests do not consume quota or persist; offline extractive mode is unaffected. Caveat: single-process only — not distributed across replicas.
- **Conversation ownership:** conversations carry a random per-browser-session `session_id`; `owns_conversation`, `add_message(..., session_id=...)` (`PermissionError("Conversation does not belong to this session")` on foreign session), `get_messages`, `list_conversations`, and `app.py` session ownership checks prevent cross-session reads/writes in normal UI/DB use. **`session_id` is demo isolation, not authentication.**
- **SQL / input handling:** parameterised SQL everywhere; questions truncated to 2000 chars (`limit_question`); log `question` truncated to 500 chars; transcripts never logged.
- **Prompt injection / guardrails:** `is_guardrail_request` pre-check returns `SAFE_REFUSAL` (`mode="guardrail"`, empty context/citations) for credential/system-prompt reveal attempts; `_INJECTION_STMT_RE` strips instruction-like sentences from offline extractive output; `SYSTEM_PROMPT` rule 7 treats transcript text as untrusted data; `validate_citations` with `context` blocks unsupported claims and forged citations.

## Known limitations

- **No live Gemini 58-case verification** (no local `GOOGLE_API_KEY`); live numbers are not claimed. The 13 contract tests are mocked. Limited deployed live smoke verified Gemini embeddings, plain-text live summary rendering, validated `Mode: gemini` chat answers for 3 of 4 factual prompts, and honest `Mode: abstain` for the unsupported question; the timeline prompt still falls back to `Mode: extractive` under strict validation (exact reason code is maintainer-only in server logs). v1-era cloud verification is historical only.
- **Real Kept unverified end-to-end** (no official endpoint, credentials, or docs): Mock MCP integration verified through actual MCP communication. Real Kept integration implemented but pending official access and end-to-end verification.
- **Offline extractive phrasing is verbatim, not prose synthesis:** answers quote real transcript sentences (and labelled linked structured records) rather than rewriting fluent prose; live Gemini writes synthesized answers but requires citation validation to pass. Offline extractive timeline answers present verbatim cited moments ordered by date rather than a single narrative paragraph.
- **Secondary retrieval/citation-quality metrics are honest and non-trivial:** MRR 0.687 overall (0.542 on original 24), citation precision 0.411 overall (0.379 heldout, 0.390 original 24; extra context chunks are cited alongside required ones when `top_k` widens to 12), evidence support rate 0.907 overall (0.833 on original 24; offline answers include real cited context sentences beyond `expected_facts`).
- **Small timestamp/speaker denominators:** overall timestamp accuracy is 2/2 and speaker accuracy 8/8; on the original 24 subset there are 0 eligible timestamp and 0 eligible speaker cases (`null`, not 100%).
- **Conflict detection** pairs topic-linked decisions from stored records and shows shared tokens (sometimes generic tokens like `['december', 'for']`) — it flags candidates for review, not logical proof.
- **Minor UX items:** new conversations keep default title `"New conversation"` (not auto-renamed from first question); Streamlit 1.69.0 logs `use_container_width` deprecation warnings in the server log (0 browser console errors observed; code intentionally left unchanged).
- **Infrastructure:** SQLite/ChromaDB are single-instance and ephemeral on Streamlit Cloud (auto re-sync on boot); ChromaDB falls back to an in-memory vector store if Chroma cannot load; `session_id` is not real authentication.

## Future enhancements

Real authentication (OIDC/Streamlit auth) + per-user DB scoping · cross-encoder reranker · official verified Kept connector once Kept documentation/access exists · optional auto-title generation for conversations · migration from deprecated `use_container_width` · audio ingestion · multi-instance storage.

See `docs/HLD.md` and `docs/LLD.md` for architecture and module details, `docs/EVALUATION_REPORT.md` for full metric methodology, and `docs/CTO_AUDIT.md` for the independent re-verification addendum (final engineering self-assessment: **8.5/10** with stated deductions).
