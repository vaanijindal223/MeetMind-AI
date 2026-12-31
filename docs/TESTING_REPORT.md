# Testing Report — final measured results (2026-12-31)

Environment: Windows 11 (`win32`), Python 3.11.9 virtualenv `.venv` in `MeetMind-AI/`, **no `GOOGLE_API_KEY`** set (`PUBLIC_DEMO=false` for default test runs unless a test overrides it via monkeypatch/fixtures). Dependency pins in `requirements.txt` (7 pins) matched installed packages and `pip check` returned clean:
`streamlit==1.69.0`, `google-genai==3.12.0`, `chromadb==1.5.9`, `mcp==2.4.1`, `python-dotenv==1.2.5`, `pytest==9.2.0`, `pytest-cov==7.1.0`.

## 1. Exact commands

### Synchronous full-suite run (local Windows workspace)

```powershell
# Run from MeetMind-AI root. -o addopts= overrides the parent directory's pyproject.toml (-q).
# Redirect ALL streams to a log and check $LASTEXITCODE after synchronous completion.
& .\.venv\Scripts\python.exe -u -m pytest tests -o addopts= *> $env:TEMP\meetmind_full_pytest.log
Write-Output "Exit code: $LASTEXITCODE"
```

Why `-o addopts=`: the workspace parent directory contains an unrelated `pyproject.toml` with `addopts = "-q"`; pytest discovers that as rootdir locally. `-o addopts=` prevents duplicated/noisy test paths. A clean CI checkout (`.github/workflows/tests.yml` on `ubuntu-latest`) has no parent `pyproject.toml` and runs `python -m pytest tests -v` with env `MCP_MODE: mock`.

### Coverage command (8 backend modules)

```powershell
& .\.venv\Scripts\python.exe -u -m pytest tests -o addopts= --cov=rag --cov=database --cov=mcp_client --cov=insights --cov=utils --cov=llm --cov=evaluate --cov=config --cov-report=term-missing
```

Note: Windows Application Control in this sandbox blocks coverage's C tracer extension; pytest-cov printed the standard `no-ctracer` / pure-Python tracer warning and still measured line coverage correctly.

### CI (`.github/workflows/tests.yml`)

```yaml
# ubuntu-latest, Python 3.11
# pip install -r requirements.txt
# env MCP_MODE: mock
python -m pytest tests -v
python evaluate.py
```

Verified compatible with a simulated fresh checkout (empty temporary `DATABASE_PATH` and `CHROMA_PATH`, `MCP_MODE=mock`, no key): `python evaluate.py --out <tmp>/ci_eval.json` auto-synced the 16 synthetic meetings over stdio mock MCP and scored **58/58** (RC=0, ~12.4s), and `pytest tests/test_app.py tests/test_ui_pages.py` on fresh DBs passed **11/11** (19.34s).

### Offline evaluation snapshot command (do NOT run against repo DB expecting byte-identical latency)

```bash
python evaluate.py            # writes data/evaluation_results.json (only when provider == local-extractive)
python evaluate.py --split dev
python evaluate.py --out <custom_path.json>
```

`data/citation_test_results.json` is rewritten by the module-scoped fixture in `tests/test_citation_robustness.py` and contains **no timestamp** — re-running is byte-identical.

## 2. Headline pytest result

- **138 tests collected → 137 passed, 1 skipped, 0 failed.**
- Timing (final post-fix run on `298d835`): **107.43s** pytest time (**109.44s** wall) without coverage; **120.48s** pytest time (**122.64s** wall) with coverage enabled; exit code 0. A second consecutive coverage run reproduced the same counts at **127.32s** pytest time (**129.13s** wall).
- The single skip is **`tests/test_gemini_contract.py::test_real_gemini_live_smoke_opt_in`**. It is skipped unless **both** `GOOGLE_API_KEY` is non-empty **and** environment variable `MEETMIND_RUN_LIVE_TESTS=1` are set. It was **not** run because no `GOOGLE_API_KEY` is present locally.
- The four 2026-12-30 hardening additions: live-action rate limiting (in-process sliding window, per-session + app-wide; chat 12/min + 30/min, summary 3/min + 12/min; only when `is_live()`; denied requests do not consume quota or persist) with 4 regression tests (2 unit, 2 AppTest) in `tests/test_public_demo_security.py`, plus the plain-text `SUMMARY_PROMPT` assertion in `tests/test_gemini_contract.py` (Insights summary must not request JSON).
- The 13 mocked contract tests in `tests/test_gemini_contract.py` (`test_01`–`test_13`) all **passed using `FakeGeminiClient` mocks** — they are **contract tests, not live Gemini tests**. The focused-fix regression `test_13_structured_json_citations_grouped_markers_and_safe_diagnostics` covers structured-JSON binding, grouped markers, fabricated-claim rejection, out-of-range IDs, and log privacy. `test_summary_cache_key_is_prompt_versioned` in `tests/test_insights_dynamic.py` covers summary cache invalidation. Offline evaluation (`evaluate.py`) is deterministic and uses local embeddings/extractive generation, so no paid/quota API calls occur in CI.

## 3. Collected tests per file (17 test files, sum = 138)

| Test file | Collected | Primary coverage focus |
|---|---|---|
| `tests/test_app.py` | 3 | AppTest boot of `app.py`, chat UI smoke without API key, no exceptions on load |
| `tests/test_chunking_v2.py` | 5 | Hard chunk-size bound, overlap `_tail` exclusion from `segments_json`/`speakers`, speaker/segment preservation, structured-record linkage |
| `tests/test_citation_robustness.py` | 11 | `test_sc01`–`test_sc11`: 11 citation scenarios producing **163/163** ledger checks (`speaker_accuracy` 18/18, `timestamp_accuracy` 16/16, `valid_citation_acceptance` 43/43, `invalid_citation_rejection` 73/73, `segment_integrity` 13/13) and writing `data/citation_test_results.json` |
| `tests/test_citations_strict.py` | 4 | Strict `validate_citations` unit cases (uncited factual answer rejected, unknown IDs rejected, moment timestamps, context cross-check) |
| `tests/test_database.py` | 4 | Base SQLite CRUD, dedup, persistence, query logs |
| `tests/test_database_v2.py` | 6 | Schema migration from v1 DB, structured child tables, hash consistency, `session_id` conversation ownership (`PermissionError` on foreign `add_message`), global-only backfill semantics |
| `tests/test_evaluation_v2.py` | 28 | Rubric files unchanged vs git `HEAD`; `BASELINE_FAILED_1BASED` parametrized 13-case regression (`test_baseline_11_failures_now_pass` over 11 failures + 2 false refusals); no hardcoded answers/names/dates/meeting IDs in `rag.py`; false refusal fails `passed` & fallback never labelled `gemini`; 5 fictional fresh-dataset `test_fresh_*` generalization tests; evaluator metric rules |
| `tests/test_gemini_contract.py` | 14 | 13 `FakeGeminiClient` contract tests (`test_01_embeddings_gemini_provider_model_and_dimension`, `test_02_embeddings_failed_or_partial_batch_fall_back_to_local` [covers both failed and partial batches], `test_03_generation_json_mode_and_model_config` [also asserts the summary prompt does **not** contain `Return JSON` and does contain `NOT JSON`], `test_04_invalid_blocked_empty_and_server_error_responses`, `test_05_rate_limit_429_bounded_backoff_and_extractive_fallback`, `test_06_citation_gate_retries_once_then_falls_back`, `test_07_cross_meeting_synthesis_with_gemini`, `test_08_followup_resolution_and_history_in_prompt`, `test_09_abstention_on_unsupported_question`, `test_10_prompt_injection_guardrail_and_transcript_injection`, `test_11_evaluation_labels_all_fallback_run_local_extractive_never_gemini`, `test_12_embedding_index_signature_compatibility_and_rebuild`, `test_13_structured_json_citations_grouped_markers_and_safe_diagnostics`) + **1 skipped** opt-in live smoke (`test_real_gemini_live_smoke_opt_in`) |
| `tests/test_insights_dynamic.py` | 5 | Dynamic insights on a foreign dataset (no Atlas residue), conflict pairing, structured enrichment, CSV-safe row shapes, prompt-versioned summary cache key (`SUMMARY_CACHE_VERSION`) |
| `tests/test_mcp.py` | 5 | MCP client abstraction, sync/dedup, `LOCAL_JSON` vs MCP modes |
| `tests/test_mcp_stdio.py` | 5 | **Real stdio MCP integration**: spawns `mock_mcp_server.py` subprocess, SDK `ClientSession` initialize, discovers 4 tools with schemas, fetches list/detail/transcripts, syncs 16 meetings through MCP |
| `tests/test_public_demo_security.py` | 11 | 7 public-demo/isolation tests (`PUBLIC_DEMO` coerces `REAL_KEPT` → `MOCK_MCP` with `MCPError` guards; synthetic-only reads/retrieval; reconciliation never deletes non-synthetic rows; global-only backfill; DB-level `session_id` ownership; cross-session UI/chat isolation) + **4 rate-limit tests**: per-session window isolation and scope, global cap across new sessions + bucket pruning, AppTest chat blocks excess live Gemini questions (`12/min` session cap), AppTest Insights summary blocks excess live calls (`3/min` session cap); denied requests do not consume quota or get logged |
| `tests/test_rag.py` | 8 | Original core RAG unit tests (chunking, retrieval, filters, abstention, citations, prompt-injection handling) |
| `tests/test_retrieval_v2.py` | 8 | Filters-before-ranking, hybrid ranking on synthetic/fresh corpora, follow-up resolution, embedding-signature dimension guard, `ensure_indexed` rebuild/prune |
| `tests/test_transcript.py` | 5 | Segment parsing formats (`[12:30] Name (Role):`, no-timestamp, no-role), speaker/role extraction, date helpers |
| `tests/test_ui_interactions.py` | 8 | AppTest interactive flows on **fictional** meetings (`UI1`/`UI2`/`UI3`) in isolated temp DB/Chroma: chat interactions, filters, Insights expanders/CSV/summary, Monitoring 20-log nearest-rank p95 (`19 ms`) verification, Connection page, fake key `AIzaFAKE_...` never rendered anywhere in UI |
| `tests/test_ui_pages.py` | 8 | AppTest smoke tests for **all 8 Streamlit entry/page scripts** (`app.py` + 6 `pages/` = 7 UI screens plus script-level checks) inside an isolated `seeded_ui_env` temp DB/Chroma fixture — never touches the repo's real `data/meetmind.db` or `data/chroma/` |
| **Total** | **138** | **137 passed + 1 skipped (opt-in live smoke)** |

Coverage by area summary:
- **Data & schema:** `test_database.py`, `test_database_v2.py`, `test_transcript.py`, `test_chunking_v2.py` — parsing, normalization, migration, composite keys, cascades, hash dedup, structured backfill guard.
- **Retrieval & grounding:** `test_rag.py`, `test_retrieval_v2.py`, `test_evaluation_v2.py` — hybrid scoring, filters-first, timeline/list widening, evidence retry/re-verification, 13 baseline positions, 5 fresh fictional datasets.
- **Citation correctness & anti-forgery:** `test_citations_strict.py`, `test_citation_robustness.py` — strict claim/ID/timestamp/speaker checks and `context` cross-checking (163 ledger assertions + strict unit tests).
- **MCP protocol:** `test_mcp.py`, `test_mcp_stdio.py` — real subprocess stdio MCP and normalization/reconciliation.
- **LLM provider contracts (mocked):** `test_gemini_contract.py` — 13 deterministic mocked cases covering Gemini happy path, rate limits, HTTP-500/blocked/empty/invalid outputs, fallback labelling, plain-text summary prompt (no JSON request), structured JSON citation binding, grouped marker normalization, safe reason-code logs, and index signature compatibility.
- **Security, tenancy & quota protection:** `test_public_demo_security.py` — 11 dedicated tests: 7 `PUBLIC_DEMO` lockdown/reconciliation/backfill/session-isolation tests + 4 live-action rate-limit tests (2 unit, 2 AppTest).
- **Frontend (AppTest):** `test_app.py`, `test_ui_pages.py`, `test_ui_interactions.py`, plus 2 AppTest tests in `test_public_demo_security.py` — 21 AppTest-oriented tests executing `app.py` and all 6 `pages/` scripts and interacting with widgets.

## 4. Measured statement coverage (8 modules in `--cov` scope)

Full synchronous run with coverage (final code `298d835`, including rate limiting, plain-text summary prompt, and Gemini citation-binding fix): **2161 total statements, 267 missed → 88% TOTAL statement coverage** (87.64% unrounded; rounded by coverage.py). Branch coverage was not enabled (no `--branch` flag). Run time 120.48s pytest (122.64s wall) with 137 passed, 1 skipped; a second consecutive run reproduced the identical 2161/267/88% counts.

| Module | Statements | Missed | Covered statements | Line coverage (reported) |
|---|---|---|---|---|
| `rag.py` | 1204 | 137 | 1067 | **89%** |
| `database.py` | 198 | 12 | 186 | **94%** |
| `evaluate.py` | 154 | 15 | 139 | **90%** |
| `insights.py` | 83 | 4 | 79 | **95%** |
| `llm.py` | 108 | 11 | 97 | **90%** |
| `mcp_client.py` | 244 | 68 | 176 | **72%** |
| `config.py` | 42 | 10 | 32 | **76%** |
| `utils.py` | 128 | 10 | 118 | **92%** |
| **TOTAL (8 modules)** | **2161** | **267** | **1894** | **88%** (87.64% unrounded) |

Scope explanations (important for honest reporting):
- `app.py` and `pages/*.py` are **not** inside the 8-module `--cov` percentage above, but **are executed** via Streamlit `AppTest` in `test_app.py`, `test_ui_pages.py`, and `test_ui_interactions.py` (and via real browser sessions below).
- `mock_mcp_server.py` runs as a **separate OS subprocess** over stdio (`sys.executable mock_mcp_server.py`) in `test_mcp_stdio.py` and sync tests — it is genuinely exercised end-to-end over MCP, even though subprocess lines do not appear in the parent pytest process's `.coverage` data.
- Why `mcp_client.py` (72%) and `config.py` (76%) are lower than 90%: `mcp_client.py` contains `REAL_KEPT` SSE/Streamable-HTTP network branches that **cannot connect to a real Kept server** (no endpoint/credentials — externally blocked; tested only for guardrails/errors/mock-URL safety without inventing endpoints), plus CLI/main and retry branches. `config.py` has Streamlit Secrets-present branches (Secrets file absent locally, so env-var branch runs) and defensive exception handlers.
- Remaining `rag.py`/`llm.py` uncovered lines include defensive fallbacks and live-only branches exercised via mocks rather than real network calls.

## 5. Clean-install verification in a fresh virtualenv (measured)

Performed in this final cycle:
1. Created a brand-new temporary venv outside the repo; ran full network `pip install -r requirements.txt` → **RC = 0** (156.7s wall including venv creation). `pip check` → **RC = 0**. All 7 installed versions matched pins exactly. Imports of `streamlit`, `google.genai`, `chromadb`, `mcp`, `dotenv`, `rag`, `llm`, `database`, `mcp_client`, `insights`, `evaluate` succeeded.
2. Ran an **11-file unit + real stdio-MCP test subset** in that clean venv (with temporary `DATABASE_PATH`/`CHROMA_PATH` so repo data was untouched) → **65 passed in 16.99s** (65/65, 0 failures, 0 skips).
3. Deleted the temporary venv afterwards. Install/test logs remain outside the repo in `%TEMP%\mm_clean_install_verify\` (not committed).

## 6. Frontend / UI verification (three distinct evidence tiers — do not conflate)

### Tier A — Automated Streamlit AppTest (in-process widget simulation, isolated temp DBs)

- `test_app.py` (3), `test_ui_pages.py` (8), `test_ui_interactions.py` (8), plus 2 AppTest rate-limit tests in `test_public_demo_security.py`: all pass inside `seeded_ui_env` / tmp-path fixtures. `test_ui_interactions.py` uses fictional meetings (`UI1`, `UI2`, `UI3`), not the Atlas dataset, proving pages are data-driven (Insights decisions/actions/risks render from DB, selectboxes disambiguate duplicate date+title meetings with `(meeting_id)` suffix, CSV download works, conflict expanders render, Monitoring nearest-rank p95 verified on 20 synthetic logs as `"19 ms"`, fake `AIzaFAKE_...` string never appears in rendered UI elements).
- All 7 screens render with **0 uncaught AppTest exceptions**.

### Tier B — Real Chromium browser, desktop viewport (`PUBLIC_DEMO=false`, `MCP_MODE=mock`, no key)

Run on local port `8517` backed by a **temporary DB and Chroma directory** (`%TEMP%\mm_browser_verify\`) — never touched repo `data/meetmind.db` or `data/chroma/`. Server launched via `python -m streamlit run app.py` (avoids sandbox `.exe` shim blocking). Browser automation navigated and interacted with **all 7 screens**:

| Screen | Interactions verified in real browser | Observed result |
|---|---|---|
| AI Chat (`app.py`) | Clicked suggested question (`December 30` deadline); expanded `Source [1]`; asked follow-up `Who approved it?`; clicked `New conversation`; reopened previous conversation from sidebar `Previous conversations (this session)`; selected meeting filter `M07 — Security Review` then reset to `All` | Answer contained `December 30`, footer `Mode: extractive`, cited `[12:30] Sarah Chen ... [1]`. Expander showed `Speaker: Sarah Chen (Project Manager)`, `Timestamp: 12:30`, exact quote, linked facts. Follow-up answered. New conversation cleared messages. Sidebar reopen restored persisted messages from SQLite. `M07` filter scoped sources to M07; reset to `All` worked. |
| Overview (`0_Overview.py`) | Opened and read metric cards | `16` meetings, `16` indexed, `17` decisions, `18` action items, `16` risks (real DB counts) |
| Meetings (`1_Meetings.py`) | Clicked stdio `Synchronize meetings` (sync button) and `Rebuild index`; tested empty search state then cleared search | Sync status: `Fetched 16, new/changed 0, indexed 0 chunks, failed 0, removed 0.` Empty search showed explicit no-results state and cleared cleanly |
| Insights (`2_Insights.py`) | Opened expanders, CSV download button presence, conflict list, clicked `Generate summary` | All rendered from DB rows with real speaker/timestamp/date citations and resolution labels; summary generated offline from stored records |
| Evaluation (`3_Evaluation.py`) | Opened with split selector `all` — **did NOT click `Run evaluation`** (avoids overwriting committed snapshot) | Displayed committed snapshot `58 / 58`, original subset `24/24`, `local-extractive` / `Effective provider: local-extractive`, `0 verified Gemini` |
| Monitoring (`4_Monitoring.py`) | Opened after running chat questions | Recorded real query logs with timings/status/citations and showed `No active alerts.` |
| Connection (`5_Connection.py`) | Opened status view; clicked `Discover tools now` | Showed `MOCK_MCP`, `Gemini API key configured: False (value never shown)`; discovery found **4** tools (`list_meetings`, `get_meeting`, `get_transcript`, `search_meetings`) with schemas |

- **Browser console errors: `0`** (`browser` console error query returned `[]` across all 7 pages).
- **Driver reliability lesson (documented honestly):** an early automated click submitted the next prompt before Streamlit finished rerunning the previous widget/filter state, producing a stale-filter answer. Fixed in the test driver by polling until `data-test-script-state="notRunning"` **and** zero `[data-stale="true"]` elements across 3 consecutive polls before interacting. Also, submitting a form immediately after typing vs via the primary button requires matching Streamlit's chat-input run state. Both servers (`8517` and later `8518`) were cleanly stopped after checks and temporary Edge profiles removed.

### Tier C — Mobile viewport 390×844 via headless Edge DevTools Protocol (CDP) and `PUBLIC_DEMO=true` real browser

- **Mobile 390×844:** headless Edge driven over CDP with mobile viewport `390×844` (`innerWidth = 390`, sidebar off-canvas at rest). Checked DOM geometry **before and after** submitting the suggested question and expanding `Source [1]`:
  - `window.innerWidth = 390`, `document.documentElement.scrollWidth = 390` (`docScrollWidth = 390`), `horizontalOverflow = false` at every step.
  - Sidebar off-canvas geometry (`left = -300`, `right = -300`, visible width `0` when collapsed) and main content rect spanning `0` to `390`.
  - Presence in rendered DOM of `Mode: extractive`, `December 30`, `Speaker:`, and `Timestamp:` after expanding the citation.
  - **Honest caveat:** the model in this harness cannot visually inspect PNG screenshots. Mobile layout verification used **CDP DOM geometry measurements** (`getBoundingClientRect`, scroll widths, computed styles, text presence), saved to `%TEMP%\mm_mobile_check\cdp_results.json` (outside repo), rather than visual screenshot review. Desktop browser checks used DOM snapshots + accessibility/DOM inspection and console logs.
- **Real browser with `PUBLIC_DEMO=true` (`PUBLIC_DEMO` end-to-end):** ran on port `8518` with an **empty temporary DB and Chroma** (`%TEMP%\mm_public_verify\`), `MCP_MODE` default, a deliberately bogus `KEPT_MCP_URL=https://real-kept-should-never-be-called.invalid/mcp`, and **no `GOOGLE_API_KEY`**:
  - Boot auto-synced **16 synthetic meetings** and indexed **16 chunks** through **local stdio `mock_mcp_server.py`** (never attempted the `.invalid` Kept URL — `MeetingClient` coerces and guards block it).
  - Sidebar showed `Indexed meetings 16`, `Data source: MOCK_MCP`, `Generation LLM: Local extractive (no Gemini client)`, and `Public demo mode: synthetic data only; admin sync/eval actions disabled.`
  - Meetings page: `Synchronize meetings` and `Rebuild index` buttons both rendered **`disabled: true`**.
  - Evaluation page: `Run evaluation` rendered **`disabled: true`**, showing committed snapshot `58 / 58`, `Effective provider: local-extractive`, `0 verified Gemini`.
  - Connection page: `Discover tools now` rendered **`disabled: true`** while read-only local mock tool discovery still populated the 4 mock tools; status text honestly showed `Kept MCP URL configured: True` (presence flag only — never connected to, URL value not leaked as clickable secret).
  - Chat answered the deployment-deadline question with `December 30` and citation `[1]`.
  - Both test Streamlit servers (ports 8517 and 8518) were stopped and verified not listening afterwards.

## 7. Windows execution pitfalls (operational notes for maintainers and future agents)

1. **Launch Streamlit via module:** use `python -m streamlit run app.py` rather than `streamlit.exe` — Windows Application Control in this environment can block venv `.exe` entry-point shims (and can also affect native extensions like `grpcio`, triggering `VectorStore`'s documented in-memory fallback).
2. **Run pytest synchronously:** invoke `& .\.venv\Scripts\python.exe -u -m pytest ... -o addopts= *> $log` directly in a `shell` call with a generous `timeout` and check `$LASTEXITCODE`.
   - Do **not** use `Start-Process -PassThru` and poll `.ExitCode` in PowerShell: launcher handles in this environment produced null/stale `ExitCode` values that looked like hung pytest runs when pytest had already exited or was running normally.
   - Do **not** call `faulthandler.dump_traceback_later(..., repeat=True)` to debug hangs: a repeating native dump timer segfaulted with **`0xc0000005` inside `python311.dll`** while walking `pluggy` frames.
3. **Historical AppTest hangs:** earlier interactive AppTest hangs traced to (a) unbounded `LocalScriptRunner.join()` calls inheriting pipe handles from non-daemon threads, and (b) multiple AppTests sharing the repository's live `data/meetmind.db`/Chroma state concurrently or leaving on-disk locks. Fixed structurally: `test_ui_pages.py` uses `seeded_ui_env` (tmp DB/Chroma), `test_ui_interactions.py` uses tmp paths, AppTest runs are bounded and executed synchronously, and real browser tests use separate processes + temp DBs and CDP idle checks.
4. **Streamlit 1.69.0 deprecation warnings:** server logs contain `use_container_width` deprecation warnings (Streamlit 1.69 deprecates `use_container_width=True` in favour of `width="stretch"`). These are **server-side log warnings only** — browser console error count was **0**. Code was intentionally not churned just to silence a deprecation in this final cycle; recorded as a future maintenance item.

## 8. Test integrity rules verified

- Rubric files `data/evaluation_questions.json` and `data/evaluation_questions_v2.json` are byte-identical to git `HEAD` (`git diff` = 0 chars; enforced by `test_rubric_files_unmodified_against_git_head`).
- No test assertion was weakened to achieve green results. Failures were fixed by generic algorithm/contract changes, not by relaxing `passed` or deleting cases.
- New tests strengthen requirements: strict `context` citation cross-checking, invalid-ID and wrong-timestamp rejection, provider labelling (`local-extractive` when 0 Gemini answers), `PUBLIC_DEMO` reconciliation/transport/ownership isolation, UI interaction assertions on fictional data, live-action rate limiting (per-session + global, denial without quota/log consumption), the plain-text summary prompt contract, prompt-versioned summary cache invalidation, structured-JSON citation binding, grouped marker normalization, and safe diagnostic log privacy.

## 9. Live deployed-app verification (separate from local tests)

After the maintainer applied Secrets and rebooted the app, the public deployment was re-verified in a browser on 2026-12-30 and again post-fix on deployed `298d835` on 2026-12-31. That verification is recorded in full in `docs/DEPLOYMENT_VERIFICATION_REPORT.md`; it is **not** a local pytest result and is **not** a full live 58-case Gemini evaluation. Summary: 16 synthetic meetings indexed (16 chunks, Gemini `gemini-embedding-001` dim 3072), counts 17 decisions / 18 action items / 16 risks, 4 mock MCP tools discovered, admin buttons disabled, committed 58/58 offline snapshot displayed. Post-fix smoke: `What is the final deployment deadline?` → `Mode: gemini` (1029 ms, citations 1–4), `What tasks were assigned to Rahul?` → `Mode: gemini` (1839 ms, citations 1,2,4,7), follow-up `By when will he finish the migration scripts?` → `Mode: gemini` (1061 ms, citations 1–7), timeline `How has the deployment deadline changed over time?` → still `Mode: extractive` (1977 ms; fresh-session retry 2282 ms, citations 1–9), `Who won the 2026 FIFA World Cup?` → `Mode: abstain` (1304 ms, no citations). Deployed `Generate summary` on uncached M02 rendered plain text (`Discussion points`, `Decisions`, `Action items`, `Risks`, `Open questions`) with no raw JSON envelope. Strict citation validation remained unchanged.
