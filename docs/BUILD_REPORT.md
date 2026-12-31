# MeetMind AI — Build Report

> **HISTORICAL DOCUMENT — v1 build records (§1–13), kept for project history only.**
> Sections 1–13 below describe the original v1 build (20 tests, 4 pages, 13/24 offline evaluation, and the historical Streamlit Cloud live check at commit `43f6c75`). They are **not** the current state of the project and must not be quoted as current metrics. For the verified final state see `docs/FINAL_BUILD_REPORT.md`, `docs/TESTING_REPORT.md`, `docs/EVALUATION_REPORT.md`, `docs/CTO_AUDIT.md`, and §14 below. `docs/Interview_Theory.docx` is likewise an untouched historical export.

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

## 14. Final verification addendum (2026-12-31 — current state; supersedes §1–13)

The project has since gone through a senior-review cycle (real MCP over stdio
in mock mode with three explicit data modes, moment-level strict citations,
cosine-correct hybrid retrieval, dynamic DB-only insights, v2 schema with
migrations and session ownership, monitoring and connection pages, CI +
Dockerfile), a final hardening/verification/deployment cycle, and a focused
Gemini-fallback debugging cycle. Current measured state — offline unless
labelled live/deployed:

- **Tests:** 138 collected → **137 passed, 1 skipped, 0 failed** (skip = opt-in
  live Gemini smoke test needing `GOOGLE_API_KEY` + `MEETMIND_RUN_LIVE_TESTS=1`).
  17 test files: unit, real stdio MCP integration, 13 mocked Gemini contract
  tests (including the plain-text summary prompt and the structured-JSON citation
  regression), 11 citation-robustness scenarios, 11 public-demo
  security/rate-limit tests (7 lockdown/isolation + 4 rate-limit), session
  isolation, foreign-dataset generalization, 21 AppTest UI tests across all 7
  screens. Focused `tests/test_gemini_contract.py`: 13 passed, 1 skipped.
- **Coverage:** **88%** statement coverage over the 8 core modules (`rag`,
  `database`, `mcp_client`, `insights`, `utils`, `llm`, `evaluate`, `config`;
  2161 statements, 267 missed, 1894 covered; `rag` 89%, `database` 94%,
  `evaluate` 90%, `insights` 95%, `llm` 90%, `mcp_client` 72%, `config` 76%,
  `utils` 92%; two consecutive coverage runs agreed).
- **Offline evaluation (58-case v2 dataset, `provider="local-extractive"`):**
  **58/58** passed (dev 29/29, heldout 29/29); retrieval 49/49, strict citation
  validity 49/49, correctness 49/49, abstention 9/9, incorrect refusal 0/49,
  timestamp 2/2, speaker 8/8; Recall@K 0.990, MRR 0.687, citation precision
  0.411, evidence support 0.907; 27.2 ms avg / 48.6 ms p95 (fresh repeat
  20.9/35.4 ms, identical non-timing fields). **Original-24 subset: 24/24**
  (v1 13/24; session-start v2 20/24). The 13 session-start v2 failing positions
  (11 failures + 2 false refusals) were fixed with generic mechanisms and
  **zero rubric edits**; both rubric JSON files have zero diff vs `git HEAD`.
- **Citation robustness ledger:** **163/163** (`data/citation_test_results.json`).
- **Live-action rate limiting:** thread-safe in-process sliding window
  in `utils.check_rate_limit`, active only when `is_live()`: chat 12/min per
  session + 30/min app-wide; Insights summary 3/min per session + 12/min
  app-wide; denied requests do not consume quota or persist. In-process only
  (single Cloud process; not distributed); offline extractive mode unaffected.
- **Focused Gemini-fallback fix (`298d835`):** `rag.generate_answer` had parsed
  JSON into `(answer, citations)` but discarded the structured `citations` list,
  relying only on inline `[n]` markers; grouped `[1, 2]` markers were not
  normalized before the unchanged strict `validate_citations` gate. The fix binds
  valid structured IDs as explicit inline markers before strict validation,
  normalizes grouped markers, ignores out-of-range IDs, adds safe reason-code
  logs (no key/question/answer/transcript), and prompt-versions the summary cache
  (`summary-prompt-v2`) so old raw-JSON cached summaries are not reused.
  Regression tests cover all of this. Strict citation validation was not
  weakened.
- **Live Gemini:** no full live 58-case run (no local `GOOGLE_API_KEY`; quota
  not authorized), so no live evaluation numbers are claimed. 13 mocked
  contract tests pass with `FakeGeminiClient` (not live Gemini). Official Google
  docs confirm `gemini-3.5-flash-lite` (stable/GA, structured output/JSON) and
  `gemini-embedding-001` (stable text embedding, 2048-token limit, dims
  128–3072). **Post-fix deployed smoke on `298d835`** (not a substitute for the
  58-case run): live Gemini embeddings (16 chunks, dim 3072); uncached M02
  `Generate summary` rendered plain text (`Discussion points`, `Decisions`,
  `Action items`, `Risks`, `Open questions`) with no raw JSON envelope; chat
  results: `What is the final deployment deadline?` → `Mode: gemini` (1029 ms,
  citations 1–4), `What tasks were assigned to Rahul?` → `Mode: gemini`
  (1839 ms, citations 1,2,4,7), follow-up `By when will he finish the migration
  scripts?` → `Mode: gemini` (1061 ms, citations 1–7), timeline `How has the
  deployment deadline changed over time?` → still `Mode: extractive` (1977 ms;
  fresh-session retry 2282 ms, citations 1–9), `Who won the 2026 FIFA World
  Cup?` → `Mode: abstain` (1304 ms, no citations). Citation expanders showed
  speaker/timestamp/evidence and linked records.
- **MCP:** mock path verified over real stdio MCP (4 tools, 16 synthetic
  meetings; 4 tools discovered on the deployed app too). Mock MCP integration
  verified through actual MCP communication. Real Kept integration implemented
  but pending official access and end-to-end verification.
- **UI / public demo:** 7 screens verified via AppTest, real Chromium desktop,
  headless Edge mobile viewport (390×844, DOM geometry), a real-browser
  `PUBLIC_DEMO=true` run locally, and the deployed app after Secrets + Reboot
  (16 synthetic meetings, 16 chunks, 17 decisions / 18 action items / 16 risks,
  admin buttons disabled, committed 58/58 snapshot displayed). Post-fix
  wake/reload last sync: `2026-12-31T10:28:21.345685+00:00 · fetched 16 ·
  indexed 16 · failed 0`.
- **Git / CI / deployment:** with maintainer authorization pushed to
  `origin/main` (`1228363` rate limiting → `0b2f1e4` plain-text `SUMMARY_PROMPT`
  → **`298d835`** focused fallback fix + regression tests). GitHub Actions run
  `52773527184` for `298d835` completed **success** (pytest + offline
  `evaluate.py`; created `2026-12-30T14:47:37Z`, completed `14:49:10Z`); earlier
  runs passed for `1228363` and `0b2f1e4`. The maintainer applied Streamlit
  Secrets (`MCP_MODE="mock"`, `PUBLIC_DEMO=true`,
  `GEMINI_MODEL="gemini-3.5-flash-lite"`,
  `GEMINI_EMBEDDING_MODEL="gemini-embedding-001"`, existing `GOOGLE_API_KEY`
  preserved) and rebooted the app. Production logs are maintainer-only.

Full current evidence: `docs/FINAL_BUILD_REPORT.md`, `docs/TESTING_REPORT.md`,
`docs/EVALUATION_REPORT.md`, `docs/CTO_AUDIT.md` (addenda),
`docs/DEPLOYMENT_VERIFICATION_REPORT.md`, `docs/FINAL_SUBMISSION_CHECKLIST.md`,
`docs/AI_USAGE_AND_MISTAKES.md`, `docs/COMPLETE_PROJECT_STUDY_GUIDE.md`.
