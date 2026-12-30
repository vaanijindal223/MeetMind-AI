# AGENTS.md — MeetMind AI development notes

## Status: FINAL VERIFICATION COMPLETE LOCALLY (commit on `main`; push & deploy pending maintainer approval)

Final hardening, verification, and documentation cycle is complete locally.
Do **not** push, deploy, or touch production secrets without explicit maintainer
authorization (see `docs/DEPLOYMENT.md`). The live URL
https://meetmind-ai-app.streamlit.app/ still runs **historical v1 cloud code**
until a push is authorized.

- Tests: 132 collected → **131 passed, 1 skipped, 0 failed** (skip is opt-in
  `test_real_gemini_live_smoke_opt_in`, needs `GOOGLE_API_KEY` + `MEETMIND_RUN_LIVE_TESTS=1`).
  Statement coverage **89%** over 8 modules (`rag`, `database`, `mcp_client`,
  `insights`, `utils`, `llm`, `evaluate`, `config`; 2075 stmts, 235 missed).
  Clean-install verified in a fresh venv from the 7 pins (+ 65-test subset passed).
- Evaluation v2 (offline, `provider="local-extractive"`): **58/58** passed
  (dev **29/29**, heldout **29/29**); retrieval hit **49/49 (1.0)**, citation validity
  **49/49 (1.0)**, correctness **49/49 (1.0)**, abstention **9/9 (1.0)**, timestamp
  **2/2**, speaker **8/8**, incorrect refusal **0/49**; Recall@K 0.990, MRR 0.687,
  citation precision 0.411, evidence support 0.907, avg 27.2 ms, p95 48.6 ms.
  Original-24 subset: **24/24** (vs 13/24 v1 baseline and 20/24 session-start v2).
  Session-start v2 baseline (47/58: 11 failures at positions 4,7,8,16,30,34,39,42,47,48,56
  + 2 false refusals at 18,46) fixed generically — rubric JSONs unchanged vs git `HEAD`.
- Citation robustness: `test_citation_robustness.py` = 11 scenario tests →
  **163/163** ledger checks (100%), snapshot `data/citation_test_results.json`.
- Gemini: **no local `GOOGLE_API_KEY`** this cycle → no full live 58 run.
  12 Gemini contract tests (`test_gemini_contract.py` `test_01`–`test_12`) pass with a
  **mocked** `FakeGeminiClient` (never claim they are live Gemini). Never print/log the key.

## Current architecture

- 7 screens = `app.py` (AI Chat) + 6 `pages/` files: `0_Overview`, `1_Meetings`,
  `2_Insights`, `3_Evaluation`, `4_Monitoring`, `5_Connection`.
- `rag.py` — segment chunking (≤`chunk_size` hard bound, `_tail` overlap excluded from
  `segments_json`/`speakers`), cosine Chroma collection `meetmind_version = "5"`,
  embedding signature `{provider, model, dim, version}` in SQLite `index_metadata`,
  embed-first indexing (`reset_collection` on space change only after embed succeeds),
  filters-first hybrid `0.65*sem + 0.35*bm` min-max + boosts (`top_k` widens to 12 for
  timeline/list, 8 for ≤2-word queries; per-meeting cap 1 timeline / 2 other + backfill),
  `evidence_metrics` + up to `max_retries` (1) re-verified reformulated retry,
  context-cross-checked moment citations (`validate_citations(..., context=ctx)`),
  `generate_answer` max 2 attempts (1 constrained citation retry; provider `None` breaks
  immediately) → `extractive` fallback (always labelled `extractive`, never `gemini`) → `abstain`,
  guardrail pre-check (`_GUARDRAIL_RE`) + `_INJECTION_STMT_RE` exclusion.
- `llm.py` — `gemini-3.5-flash-lite` default (`gemini-2.5-flash` retired); `local_embed`
  384-dim L2-normalised MD5 hash; `embed_texts` falls back the **whole batch** to local
  on any embed failure/partial vector (never mixes vector spaces); `generate_text`
  retries **only** 429/rate-limit (3 attempts, 0.5s/1.0s backoff) and returns `None`
  immediately on non-429 exception or empty/blocked `.text`; `LLM_STATS` counters.
- `insights.py` — dynamic DB-only insights (decisions/actions/risks/conflict pairs);
  `enrich_meeting` heuristic only when a meeting source has no structured rows.
  `Database.backfill_structured_from_segments` runs **only** when global `decisions`
  AND `action_items` counts are both 0 (never fabricates per-meeting rows).
- `mcp_client.py` — `MOCK_MCP` (real stdio MCP ✅), `REAL_KEPT` (discovery-based,
  pending verification — never invent endpoints/tool names), `LOCAL_JSON` (not MCP).
  SDK 2.4.1: `create_mcp_http_client(headers=...)` for HTTP, `sse_client(url, headers=...)`
  for SSE, 2-tuple streams, `input_schema`, `structured_content={"result": ...}` unwrap.
- `database.py` — SQLite v2 DDL, `content_hash` via `meeting_change_hash`, `meeting_index_hash`,
  `stable_chunk_id`, session-owned conversations (`owns_conversation`, `PermissionError` in
  `add_message` when `session_id` given and foreign — **demo isolation, not auth**),
  `sync_logs.indexed` = changed meeting count (`len(changed)`).
- `evaluate.py` — 58-case deterministic evaluator, strict `passed` rules (false refusal on
  answerable case fails; `passed` requires retrieval hit + valid citations with `context=ctx`
  + `expected_facts`/`expected_facts_any` + correct abstention), effective `provider`
  (`local-extractive` / `gemini` / `mixed-gemini+extractive-fallback`) from `mode` counts,
  `generation_modes`/`llm_stats` inside `summary`. Default output: `data/evaluation_results.json`
  for pure offline, gitignored `data/evaluation_results_live.json` otherwise (`--out` overrides;
  UI Run passes `RESULTS` explicitly and is disabled in `PUBLIC_DEMO`).
- `PUBLIC_DEMO` lockdowns — `MeetingClient` coerces `REAL_KEPT` → `MOCK_MCP` (plus `MCPError`
  guards in transport/discovery/sync), reconciliation deletes only `mock`/`mock_mcp`/`local_json`,
  `synthetic_only=True` reads + retrieval/index private-source exclusion, Meetings sync/rebuild,
  Evaluation Run, and Connection Discover buttons disabled.

## Resume / next steps (require maintainer approval first)

1. Maintainer reviews the local commit on `main` and explicitly approves push →
   `git push origin main` (Streamlit Cloud auto-redeploys https://meetmind-ai-app.streamlit.app/).
2. In Streamlit Secrets set `MCP_MODE = "mock"`, `PUBLIC_DEMO = true` (and keep
   `GEMINI_MODEL = "gemini-3.5-flash-lite"`, `GEMINI_EMBEDDING_MODEL = "gemini-embedding-001"`)
   while **preserving the existing `GOOGLE_API_KEY` value** → **Save → wait ~1 min → Reboot app**.
   Reboot clears ephemeral SQLite/Chroma; next visit auto-syncs 16 synthetic meetings via
   `MOCK_MCP` and builds a fresh index (`ensure_synced` / `ensure_indexed`). Do **not** tell
   the maintainer to click Rebuild on public demo — that button is disabled when `PUBLIC_DEMO=true`
   (manual rebuild is only for `PUBLIC_DEMO=false`).
3. On the cloud deployment, verify `Mode: gemini` caption on a suggested question **only if**
   the key is active and Gemini answers pass validation (caption shows `extractive` on fallback).
   Optional local live eval with a local key: `python evaluate.py` → writes gitignored
   `data/evaluation_results_live.json`; report separately from offline numbers.
4. Real Kept: only with official Kept docs/access (`MCP_MODE=real` + official `KEPT_MCP_*`),
   `PUBLIC_DEMO=false` locally; verify via Connection page discovery + one sync. Until then:
   Mock MCP integration verified through actual MCP communication. Real Kept integration implemented but pending official access and end-to-end verification.

## Local runner & Windows rules

- Run tests **synchronously** from `MeetMind-AI`:
  `& .\.venv\Scripts\python.exe -u -m pytest tests -o addopts= *> $env:TEMP\mm_tests.log`
  (`-o addopts=` suppresses parent `pyproject.toml` `-q`; clean CI has no parent config.
  Do **not** use `Start-Process -PassThru` exit-code polling or `faulthandler.dump_traceback_later`.)
- Launch Streamlit via `python -m streamlit run app.py` (or `.\.venv\Scripts\python.exe -m streamlit`)
  because sandbox App Control can block `.exe` shims.
- Tests use temp DBs/Chroma via fixtures; `test_ui_pages.py` is isolated in `seeded_ui_env`.
  Never click `Run evaluation` locally with `PUBLIC_DEMO=false` unless you intend to overwrite
  `data/evaluation_results.json`.

## Rules

- Never invent Kept endpoints/tool names or fake AI/eval results. Label mock/local modes in UI
  and label every reported metric offline vs live/mocked. Never claim mocked Gemini tests are live.
- Never weaken rubrics, edit `expected_facts` to inflate scores, or hardcode answers/names/dates/meeting IDs.
- No API keys in code, logs, or git. `.env`, `*.db`, `data/chroma/`, `.coverage`, and
  `data/evaluation_results_live.json` are gitignored. Verify `git diff` on both evaluation question JSONs is empty.
- Keep dependencies minimal (7 pinned versions in `requirements.txt`).
- Full report: `docs/FINAL_BUILD_REPORT.md`; mistakes log: `docs/AI_USAGE_AND_MISTAKES.md`;
  test results: `docs/TESTING_REPORT.md`; eval numbers: `docs/EVALUATION_REPORT.md`;
  beginner study guide: `docs/COMPLETE_PROJECT_STUDY_GUIDE.md`.
