# AGENTS.md — MeetMind AI development notes

## Status: FINAL DEBUGGING COMPLETE, PUSHED, AND DEPLOYED (2026-12-31)

The focused Gemini-fallback debugging cycle is complete, and further development is
stopped. With the maintainer's explicit authorization the fix commit `298d835` was
pushed to `origin/main`, GitHub Actions passed, and the maintainer's deployed app at
https://meetmind-ai-app.streamlit.app/ auto-picked up the updated code. The post-fix
controlled live smoke and summary recheck are recorded in
`docs/DEPLOYMENT_VERIFICATION_REPORT.md`; the submission gate is
`docs/FINAL_SUBMISSION_CHECKLIST.md`.

- Tests: 138 collected → **137 passed, 1 skipped, 0 failed** (skip is opt-in
  `test_real_gemini_live_smoke_opt_in`, needs `GOOGLE_API_KEY` + `MEETMIND_RUN_LIVE_TESTS=1`).
  Statement coverage **88%** over 8 modules (`rag`, `database`, `mcp_client`,
  `insights`, `utils`, `llm`, `evaluate`, `config`; 2161 stmts, 267 missed).
  Focused `tests/test_gemini_contract.py`: **13 passed, 1 skipped**.
  Clean-install verified earlier in a fresh venv from the 7 pins (+ 65-test subset).
- Evaluation v2 (offline, `provider="local-extractive"`): **58/58** passed
  (dev **29/29**, heldout **29/29**); retrieval hit **49/49 (1.0)**, citation validity
  **49/49 (1.0)**, correctness **49/49 (1.0)**, abstention **9/9 (1.0)**, timestamp
  **2/2**, speaker **8/8**, incorrect refusal **0/49**; Recall@K 0.990, MRR 0.687,
  citation precision 0.411, evidence support 0.907, avg 27.2 ms, p95 48.6 ms
  (fresh repeat 20.9/35.4 ms, identical non-timing fields). Original-24 subset:
  **24/24** (vs 13/24 v1 baseline and 20/24 session-start v2). Session-start v2
  baseline (47/58: 11 failures at positions 4,7,8,16,30,34,39,42,47,48,56 + 2 false
  refusals at 18,46) fixed generically — rubric JSONs unchanged vs git `HEAD`.
- Citation robustness: `test_citation_robustness.py` = 11 scenario tests →
  **163/163** ledger checks (100%), snapshot `data/citation_test_results.json`.
- Gemini root cause/fix (`298d835`): `rag.generate_answer` discarded the parsed JSON
  `citations` list and only read inline `[n]` markers, while grouped markers like
  `[1, 2]` were not recognized; strict `validate_citations` therefore rejected
  otherwise grounded live answers. Valid structured IDs are now bound as explicit
  inline markers before the unchanged strict validator; grouped markers normalize;
  out-of-range IDs are ignored; safe reason-code logs identify fallback causes
  without keys/questions/answers/transcripts. `SUMMARY_CACHE_VERSION` /
  `summary_cache_key()` version the summary cache so old raw-JSON summaries are not
  reused. Regression tests cover all of the above.
- Gemini live status: **no local `GOOGLE_API_KEY`** → full live 58-case run still
  not executed. 13 mocked contract tests (`test_gemini_contract.py`
  `test_01`–`test_13`) pass with a **mocked** `FakeGeminiClient` (never claim they
  are live Gemini). Post-fix deployed smoke on `298d835`: `What is the final
  deployment deadline?` → `Mode: gemini` (1029 ms, citations 1–4); `What tasks were
  assigned to Rahul?` → `Mode: gemini` (1839 ms, citations 1,2,4,7); follow-up `By
  when will he finish the migration scripts?` → `Mode: gemini` (1061 ms, citations
  1–7); timeline `How has the deployment deadline changed over time?` → still
  `Mode: extractive` (1977 ms; fresh-session retry 2282 ms, citations 1–9);
  `Who won the 2026 FIFA World Cup?` → `Mode: abstain` (1304 ms, no citations).
  Deployed post-fix `Generate Summary` on uncached M02 rendered plain text sections
  (`Discussion points`, `Decisions`, `Action items`, `Risks`, `Open questions`) with
  no raw JSON envelope.
- Deployed public demo (`PUBLIC_DEMO=true`, `MCP_MODE=mock`, Gemini key present):
  16 synthetic meetings indexed, 16 chunks, 4 mock MCP tools discovered,
  Overview/Insights show **17 decisions / 18 action items / 16 risks**,
  admin buttons disabled, committed 58/58 offline snapshot displayed,
  index embedding signature `gemini/gemini-embedding-001` dim 3072.
  Post-fix wake/reload last sync: `2026-12-31T10:28:21.345685+00:00 · fetched 16 ·
  indexed 16 · failed 0`.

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
  `generate_answer` normalizes grouped markers, binds valid structured JSON citations
  as explicit inline markers, then runs the unchanged strict validator; max 2 attempts
  (1 constrained citation retry; provider `None` breaks immediately) → `extractive`
  fallback (always labelled `extractive`, never `gemini`) → `abstain`; safe reason-code
  logging only (no question/answer/transcript/key), guardrail pre-check
  (`_GUARDRAIL_RE`) + `_INJECTION_STMT_RE` exclusion.
- `llm.py` — `gemini-3.5-flash-lite` default (`gemini-2.5-flash` retired); `local_embed`
  384-dim L2-normalised MD5 hash; `embed_texts` falls back the **whole batch** to local
  on any embed failure/partial vector (never mixes vector spaces); `generate_text`
  retries **only** 429/rate-limit (3 attempts, 0.5s/1.0s backoff) and returns `None`
  immediately on non-429 exception or empty/blocked `.text`; `LLM_STATS` counters;
  `SYSTEM_PROMPT` is JSON-mode for chat answers, while `summarize_meeting` uses a
  dedicated plain-text `SUMMARY_PROMPT` (explicitly forbids JSON, so the Insights
  summary is not a raw JSON envelope).
- `utils.py` — in-process thread-safe sliding-window rate limiter for live
  Gemini-consuming UI actions (`RATE_LIMIT_RULES`: chat 12/min per session + 30/min
  app-wide; summary 3/min per session + 12/min app-wide; applied only when `is_live()`;
  denied requests do not consume quota or persist). **Caveat:** single Streamlit Cloud
  process only, not distributed across replicas; offline extractive mode is unaffected.
- `insights.py` — dynamic DB-only insights (decisions/actions/risks/conflict pairs);
  `enrich_meeting` heuristic only when a meeting source has no structured rows;
  `SUMMARY_CACHE_VERSION = "summary-prompt-v2"` and `summary_cache_key()` include
  prompt version + meeting content so old generated-summary formats are not reused.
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

## Remaining blockers (not code tasks)

1. Real Kept: only with official Kept docs/access (`MCP_MODE=real` + official `KEPT_MCP_*`),
   `PUBLIC_DEMO=false` locally; verify via Connection page discovery + one sync. Until then:
   Mock MCP integration verified through actual MCP communication. Real Kept integration implemented but pending official access and end-to-end verification.
2. Full live 58-case Gemini evaluation: needs a local `GOOGLE_API_KEY` and explicit
   maintainer authorization for quota. Run `python evaluate.py` (writes gitignored
   `data/evaluation_results_live.json`); report live numbers separately from offline.
3. Timeline prompt fallback: `How has the deployment deadline changed over time?` still
   returns `Mode: extractive` on deployed `298d835`; strict validation was not relaxed.
   The safe reason code is logged server-side for the maintainer (production logs are
   not agent-readable). The post-redeploy plain-text summary check is complete.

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
  Never change Streamlit Secrets or reboot production without maintainer authorization.
- Keep dependencies minimal (7 pinned versions in `requirements.txt`).
- Full report: `docs/FINAL_BUILD_REPORT.md`; mistakes log: `docs/AI_USAGE_AND_MISTAKES.md`;
  test results: `docs/TESTING_REPORT.md`; eval numbers: `docs/EVALUATION_REPORT.md`;
  deployment verification: `docs/DEPLOYMENT_VERIFICATION_REPORT.md`;
  submission checklist: `docs/FINAL_SUBMISSION_CHECKLIST.md`;
  beginner study guide: `docs/COMPLETE_PROJECT_STUDY_GUIDE.md`.
