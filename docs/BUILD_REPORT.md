# MeetMind AI — Build Report

## 1. Implementation status

**Complete and verified locally in mock/offline mode.** The full project was built in `MeetMind-AI/` (the workspace root contained an unrelated existing project, which was left untouched). Real Kept MCP and live-Gemini paths are implemented but **unverified** — no Kept endpoint/credentials and no `GOOGLE_API_KEY` were available in this environment (see §9).

## 2. Features implemented

- Streamlit app with 4 pages: AI Chat (`app.py`), Meetings, Insights, Evaluation.
- MCP ingestion: mock mode (synthetic JSON through the client abstraction) + real mode (official SDK, runtime `list_tools` discovery, SSE/HTTP transports, token header). Mock MCP **server** implemented and verified over stdio.
- RAG: speaker-aware chunking (400w/60 overlap), Gemini batch embeddings with labelled deterministic local fallback, ChromaDB persistent store with in-memory fallback, metadata filters, hybrid rerank, per-meeting diversity cap, evidence-sufficiency check, one reformulated retry, follow-up resolution.
- Grounded answers with mandatory pre-assigned citation IDs, Python-side citation validation (invented IDs stripped), abstention sentence, expandable source panels.
- SQLite: meetings (hash dedup), conversations, messages, query logs, insight cache.
- Insights: decision tracker, action items + CSV, risks, conflict chains (deployment dates, session timeout), cached summaries.
- Evaluation: 24 questions, 5 measured metrics, results persisted to `data/evaluation_results.json`.
- Tests: 20 Pytest tests (chunking, dedup, persistence, retrieval, filters, citations, abstention, prompt injection, MCP sync, AppTest).
- Docs: README, HLD, LLD, this report, AGENTS.md; `.env.example`, `.gitignore`, Streamlit theme.

## 3. Files created

```
app.py, mcp_client.py, mock_mcp_server.py, rag.py, llm.py, database.py,
utils.py, config.py, evaluate.py,
pages/1_Meetings.py, pages/2_Insights.py, pages/3_Evaluation.py,
data/sample_meetings.json (16 synthetic meetings),
data/evaluation_questions.json (24 questions),
tests/test_rag.py, tests/test_database.py, tests/test_mcp.py, tests/test_app.py,
docs/HLD.md, docs/LLD.md, docs/BUILD_REPORT.md,
.streamlit/config.toml, requirements.txt, .env.example, .gitignore,
AGENTS.md, README.md
```
Runtime-generated (gitignored): `.venv/`, `data/meetmind.db`, `data/chroma/`, `data/evaluation_results.json`.

## 4. Dependencies installed (pinned in requirements.txt)

Python 3.11.9 venv (`.venv`) with: `streamlit==1.69.0`, `google-genai==3.12.0`, `chromadb==1.5.9`, `mcp==2.4.1`, `python-dotenv==1.2.5`, `pytest==9.2.0` (+ transitive deps). Compatibility notes handled in code: MCP SDK 2.x renamed `FastMCP`→`MCPServer` and `streamablehttp_client`→`streamable_http_client` — both paths supported (`mock_mcp_server.py`, `mcp_client.py`).

## 5. Commands executed

```bash
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pytest tests -v
.\.venv\Scripts\python.exe evaluate.py
# mock MCP stdio verification: ClientSession → list_tools + call_tool(...)
.\.venv\Scripts\python.exe -m streamlit run app.py --server.port 8507 --server.headless true
```

## 6. Actual automated test results

```
20 passed in ~10s      (test_rag.py: 8, test_database.py: 4, test_mcp.py: 5, test_app.py: 3)
```
Includes Streamlit AppTest startup of `app.py` with no API key configured. Two initial failures (chunker overflow on a 900-word unit; cross-topic false-positive answers) were fixed in `rag.py` by word-level overlap tails, hard-splitting long units, and content-word evidence thresholds — tests were **not** weakened.

## 7. Actual evaluation results (local-extractive mode, no GOOGLE_API_KEY)

From `python evaluate.py` → `data/evaluation_results.json` (24 questions):

| Metric | Value |
|---|---|
| Passed / Failed | 13 / 24 → 11 failed |
| Retrieval accuracy | 0.875 |
| Citation validity | 0.833 |
| Answer correctness (substring heuristic) | 0.583 |
| Abstention accuracy | 0.833 |
| Avg response time | 2.9 ms |

These are honest offline-mode numbers: correctness is limited by extractive sentence selection, and a few paraphrased questions abstain. Live-Gemini evaluation was **not** run (no key) and no scores were fabricated.

## 8b. Streamlit Community Cloud deployment (verified)

- **Live URL:** https://meetmind-ai-app.streamlit.app/
- **Source:** https://github.com/vaanijindal223/MeetMind-AI (branch `main`, main file `app.py`)
- Deployed via share.streamlit.io "Deploy a public app from GitHub". Cloud build log verified: repo cloned, 112 packages installed (Python 3.14 env), ChromaDB persistent store at `/mount/src/meetmind-ai/data/chroma`, auto-sync fetched 16 meetings and indexed 16 chunks. Live UI screenshot-verified: all 4 pages, mock-mode labelling, suggested questions. **Update 2026-12-30:** user set a `GOOGLE_API_KEY` secret (rotated once after a screenshot exposure); cloud logs then verified `gemini-embedding-001:batchEmbedContents 200 OK` + `gemini embeddings` indexing. Generation initially 404'd because `gemini-2.5-flash` was retired for new users; default changed to `gemini-3.5-flash-lite` (commit `43f6c75`), after which the live app answered in **Mode: gemini** with valid citations (deadline evolution Dec 20 → 25 → 30).
- Note: `meetmind-ai.streamlit.app` was already taken, hence `meetmind-ai-app`. To enable Gemini, add `GOOGLE_API_KEY` (and optionally model overrides) under Manage app → Settings → Secrets, then reboot.
- Cloud storage is ephemeral: SQLite/ChromaDB reset on reboot; the app re-syncs the mock dataset automatically on empty DB.

## 8. Application startup status

**Verified:** `streamlit run app.py` started (Uvicorn on port 8507), `GET http://localhost:8507` → **HTTP 200**. AppTest also passes. Note: this sandbox's Windows Application Control policy blocks launching `streamlit.exe`/venv `.exe` shims and the `grpcio` DLL used by ChromaDB; the app was therefore launched via `python -m streamlit` and used its in-memory vector fallback (see §10).

## 9. Verified vs unverified integrations & blockers

| Integration | Status |
|---|---|
| Mock MCP (client sync of 16 meetings, dedup on re-sync) | ✅ Verified (tests) |
| Mock MCP server over stdio (real SDK client: 4 tools, calls OK) | ✅ Verified |
| SQLite persistence / conversations | ✅ Verified (tests) |
| Vector retrieval + filters + citations + abstention (local mode) | ✅ Verified (tests + eval) |
| Streamlit UI (4 pages, AppTest + live HTTP 200) | ✅ Verified |
| Google Gemini embeddings/generation | ✅ **Verified live 2026-12-30** — embeddings 200 OK; generation via `gemini-3.5-flash-lite` (2.5-flash retired, fixed in `43f6c75`); "Mode: gemini" confirmed in UI |
| ChromaDB persistent client | ⚠️ Implemented; DLL blocked by sandbox App Control → in-memory fallback exercised instead |
| Real Kept MCP | ⚠️ Implemented (discovery-based), **unverified** — no Kept endpoint/credentials/docs available; no endpoints invented |

## 10. Known limitations

- Offline extractive answers are plainer and sometimes abstain on paraphrases (eval correctness 0.583).
- Substring-based correctness scoring cannot award partial credit.
- Insights conflict view surfaces known evidence chains (deployment dates; session timeout) rather than proving arbitrary contradictions.
- In-memory fallback (when ChromaDB cannot load) re-indexes on each process start; persistent ChromaDB works on normal systems.

## 11. Security considerations

Keys via `.env`/Streamlit secrets only (gitignored); parameterised SQL; 2000-char question cap; no transcript/key logging; system prompt treats transcript instructions as untrusted (covered by a prompt-injection evaluation case and unit test); synthetic data only for public deployment; meeting text is sent to Gemini when a key is configured.

## 12. Exact startup commands

```bash
cd MeetMind-AI
python -m venv .venv
pip install -r requirements.txt
copy .env.example .env        # then set GOOGLE_API_KEY (optional) and MCP_MODE=mock
streamlit run app.py          # http://localhost:8501
python -m pytest tests -v     # optional: tests
python evaluate.py            # optional: evaluation
```

## 13. Remaining manual configuration

1. **Gemini (optional but recommended):** create a key at https://aistudio.google.com/apikey, set `GOOGLE_API_KEY` in `.env` (or Streamlit secrets). Verify `GEMINI_MODEL`/`GEMINI_EMBEDDING_MODEL` names against current Google docs; rebuild the index after changing the embedding model.
2. **Real Kept MCP:** obtain official endpoint/transport/auth from Kept docs, set `MCP_MODE=real` + `KEPT_MCP_URL/KEPT_MCP_TRANSPORT/KEPT_MCP_TOKEN`, then run a sync from the Meetings page to verify.
3. **Deployment:** push to GitHub and deploy on Streamlit Community Cloud with secrets set; use synthetic data only on the public instance (SQLite/ChromaDB are ephemeral there).

## 14. Senior-review addendum (2026-12-30, v2 — local, not yet pushed)

An independent senior review cycle improved the project in place: real MCP
communication in mock mode (3 explicit modes), moment-level strict citations,
cosine-correct hybrid retrieval, dynamic DB-only insights, v2 schema +
migrations + session isolation, corrected 58-case evaluation (original subset
13/24 → 20/24; retrieval hit 1.000), monitoring page, 70 tests (82% core
coverage), CI + Dockerfile. Per instructions, **nothing was pushed or deployed
in this cycle** — the live site still runs v1 until the maintainer authorizes
a push. Full details: `docs/FINAL_BUILD_REPORT.md` (compliance matrix +
per-question disposition), `docs/EVALUATION_REPORT.md`, `docs/TESTING_REPORT.md`,
`docs/AI_USAGE_AND_MISTAKES.md`.
