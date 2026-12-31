# MeetMind AI — Final Build & Verification Report

Final hardening, verification, deployment, and documentation cycle on `main`. This file supersedes the historical `docs/BUILD_REPORT.md` (§1–13, v1) and the earlier `docs/FINAL_BUILD_REPORT.md` draft. Companion documents: `docs/ARCHITECTURE.md`, `docs/HLD.md`, `docs/LLD.md`, `docs/RAG_PIPELINE.md`, `docs/DATABASE_SCHEMA.md`, `docs/MCP_INTEGRATION.md`, `docs/TESTING_REPORT.md`, `docs/EVALUATION_REPORT.md`, `docs/MONITORING.md`, `docs/DEPLOYMENT.md`, `docs/DEPLOYMENT_VERIFICATION_REPORT.md`, `docs/FINAL_SUBMISSION_CHECKLIST.md`, `docs/DEMO_SCRIPT.md`, `docs/CTO_AUDIT.md`, `docs/AI_USAGE_AND_MISTAKES.md`, `docs/INTERVIEW_GUIDE.md`, and the beginner guide `docs/COMPLETE_PROJECT_STUDY_GUIDE.md`.

**Everything below is a measured result from this working tree, or is explicitly labelled historical / mocked / externally blocked.** With the maintainer's explicit authorization the commits were pushed to `origin/main`, GitHub Actions passed, and the maintainer updated Streamlit Secrets and rebooted the deployed app. All live/deployed observations are kept separate from offline numbers and from mocked contract tests.

---

## 1. Executive summary

- **Tests:** 138 collected → **137 passed, 1 skipped, 0 failed** (the skip is the opt-in live smoke test `tests/test_gemini_contract.py::test_real_gemini_live_smoke_opt_in`, which needs `GOOGLE_API_KEY` + `MEETMIND_RUN_LIVE_TESTS=1`). Statement coverage **88%** across the 8 core modules (2161 statements, 267 missed). `tests/test_public_demo_security.py` has 11 tests (7 public-demo/isolation + 4 rate-limit); 21 AppTest-oriented tests total.
- **Quota protection:** when Gemini is live, chat is limited to 12/min per browser session + 30/min app-wide and Insights summaries to 3/min per session + 12/min app-wide via a thread-safe in-process sliding-window limiter (`utils.check_rate_limit`). Denied requests do not consume quota or persist; offline extractive mode is unaffected. Caveat: single Streamlit Cloud process only, not distributed.
- **Offline evaluation (no Gemini key, `provider="local-extractive"`):** **58/58** passed (dev 29/29, heldout 29/29; original-24 subset **24/24**). Retrieval hit 49/49, citation validity 49/49 (strict context cross-check), correctness 49/49, abstention 9/9, **0** incorrect refusals on the 49 answerable cases. Secondary metrics are reported unrounded below (Recall@K 0.990, MRR 0.687, citation precision 0.411, evidence support 0.907).
- **Baseline 13 failing positions fixed:** the session-start v2 baseline failed 11 answerable cases (positions 4, 7, 8, 16, 30, 34, 39, 42, 47, 48, 56) and produced 2 false refusals (positions 18, 46). All 13 now pass. **Rubric files are byte-identical to `git HEAD`** (`git diff HEAD -- data/evaluation_questions.json data/evaluation_questions_v2.json` is empty).
- **Citation robustness:** 11 scenario tests → **163/163** ledger checks (`data/citation_test_results.json`), reruns byte-identical when no timestamp is present.
- **Gemini focused fallback debugging (`298d835`):** the root cause was in `rag.generate_answer`, which parsed Gemini's JSON response but discarded the structured `citations` list and relied only on inline `[n]` markers; grouped markers like `[1, 2]` were also not normalized before the unchanged strict `validate_citations` gate, so grounded live answers fell back. The fix binds valid structured IDs as explicit inline markers before strict validation, normalizes grouped markers, ignores out-of-range IDs, adds safe reason-code logs (no key/question/answer/transcript), and prompt-versions the summary cache (`summary-prompt-v2`) so old raw-JSON summaries are not reused. Regression tests cover all of this; strict citation validation was not weakened.
- **Gemini live status:** no local `GOOGLE_API_KEY` was available, so the **full live 58-case Gemini run was not executed** and no live evaluation numbers are claimed. 13 mocked contract tests pass with `FakeGeminiClient` (not live Gemini). Official Google docs confirm `gemini-3.5-flash-lite` (stable/GA, structured output/JSON) and `gemini-embedding-001` (stable text embedding, 2048-token input limit, flexible dims 128–3072). Post-fix deployed smoke on `298d835` observed real Gemini embeddings (16 chunks, dim 3072), plain-text live `Generate summary` on uncached M02, and **validated `Mode: gemini` chat answers** for the deadline question (1029 ms, citations 1–4), Rahul-tasks question (1839 ms, citations 1,2,4,7), and follow-up (1061 ms, citations 1–7); the timeline prompt still returned `Mode: extractive` (1977 ms; fresh-session retry 2282 ms, citations 1–9); the unsupported question returned `Mode: abstain` (1304 ms, no citations).
- **MCP:** Mock MCP verified through actual MCP communication (stdio, 4 tools discovered, 16 synthetic meetings). Real Kept: Mock MCP integration verified through actual MCP communication. Real Kept integration implemented but pending official access and end-to-end verification.
- **Public demo:** `PUBLIC_DEMO=true` lockdowns verified by 7 security tests, 4 rate-limit tests, and real-browser runs (local and deployed); session-scoped conversation ownership verified (demo isolation, **not** authentication).
- **Git / CI / deployment:** pushed to `origin/main` with maintainer approval (`1228363` rate limiting → `0b2f1e4` plain-text summary prompt → `298d835` structured citation binding/grouped markers/safe diagnostics/versioned summary cache). GitHub Actions run `52773527184` for `298d835` completed **success** (pytest + offline `evaluate.py`; created `2026-12-30T14:47:37Z`, completed `14:49:10Z`). Maintainer applied Streamlit Secrets (`MCP_MODE="mock"`, `PUBLIC_DEMO=true`, `GEMINI_MODEL="gemini-3.5-flash-lite"`, `GEMINI_EMBEDDING_MODEL="gemini-embedding-001"`, existing `GOOGLE_API_KEY` preserved) and rebooted; the deployed app at https://meetmind-ai-app.streamlit.app/ served `298d835` for the post-fix smoke (16 synthetic meetings, 16 chunks, 17 decisions / 18 action items / 16 risks, 4 mock MCP tools, admin buttons disabled, committed 58/58 snapshot, `Public demo mode: True`). Details: `docs/DEPLOYMENT_VERIFICATION_REPORT.md`.

---

## 2. Project 8.2 requirements mapping

Capstone Project 8.2: a chat app that answers questions across past meetings, cites the meeting and the exact moment behind every claim, and says when it does not know. Required building blocks: **RAG** and **Evaluations/Guardrails**. Required lifecycle: design → development → testing → deployment → monitoring. Deliverables: public GitHub repo, README, tests, docs, 5-minute demo, AI-mistake explanation.

| Requirement | Status | Evidence |
|---|---|---|
| Chat answers across past meetings | ✅ Implemented & verified (offline) | 7-screen Streamlit app; `rag.answer_question`; 21 AppTest tests + real-browser desktop/mobile run + deployed app verification |
| Moment citations (speaker, role, timestamp, segment, excerpt) | ✅ Implemented & verified | `rag.make_citations`; `data/citation_test_results.json` **163/163**; eval timestamp 2/2, speaker 8/8 on eligible cases |
| Says when it does not know (abstention) | ✅ Implemented & verified | `NO_ANSWER` sentence; eval abstention 9/9; 0 false refusals on 49 answerable cases |
| Kept via MCP — mock path | ✅ Implemented & verified | Real stdio MCP to `mock_mcp_server.py`; `tests/test_mcp_stdio.py` spawns the server |
| Kept via MCP — real server | ⚠️ Implemented, not verified (external) | Discovery-based `REAL_KEPT` adapter; needs official Kept access. Mock MCP integration verified through actual MCP communication. Real Kept integration implemented but pending official access and end-to-end verification. |
| RAG building block | ✅ Implemented & verified | Hybrid retrieval in `rag.py`; offline retrieval hit 49/49; `docs/RAG_PIPELINE.md` |
| Evaluations & guardrails | ✅ Implemented & verified | `evaluate.py` 58-case v2 dataset; guardrail pre-check + transcript-injection filtering; 4 guardrail eval cases |
| Dynamic insights (no hardcoding) | ✅ Verified | `insights.py` DB-only builders + conflict detection; foreign-dataset tests (`tests/test_generalization.py`) |
| SDLC docs (HLD, LLD, etc.) | ✅ Written & source-checked | `docs/` (see tree in `README.md`) + `docs/COMPLETE_PROJECT_STUDY_GUIDE.md` |
| Public GitHub repo | ✅ Public and current | `github.com/vaanijindal223/MeetMind-AI` `main` synced with the final commits |
| Deployment (Streamlit Cloud) | ✅ Deployed & verified in public demo mode | https://meetmind-ai-app.streamlit.app/ serves final code with `PUBLIC_DEMO=true`, 16 synthetic meetings / 16 chunks, admin buttons disabled, committed 58/58 snapshot; see `docs/DEPLOYMENT_VERIFICATION_REPORT.md` |
| Monitoring | ✅ Implemented & verified | `pages/4_Monitoring.py`; AppTest metrics/p95/alerts; `docs/MONITORING.md` |
| CI | ✅ Passing on GitHub Actions | `.github/workflows/tests.yml` (Ubuntu, Python 3.11, `MCP_MODE: mock`, pytest + `evaluate.py`); run `52773527184` succeeded for `298d835` |
| 5-minute demo script | ✅ Written | `docs/DEMO_SCRIPT.md` |
| AI-mistake explanation | ✅ Written | `docs/AI_USAGE_AND_MISTAKES.md` (20 entries) |

---

## 3. Baseline defects and root-cause clusters

The session-start v2 baseline (47/58 offline) and the earlier v1 baseline (13/24) were reproduced, traced, and fixed at the mechanism level. No expected answer, rubric string, or test assertion was weakened.

1. **Retrieval missed multi-meeting/person tasks** (positions 7, 8, 30, 34, 42). The candidate pool (`top_k=5`) was too narrow for cross-meeting action lists; person names in questions were not boosted; action records existed in structured storage but were not eligible as answer evidence. Fixed with `top_k` widening to 12 for list/timeline queries, `_question_persons` / `_person_matches` boosts, round-robin selection across chunks, and linked structured-record supplements rendered verbatim from the real SQLite records.
2. **Offline extractive answerer lacked intent awareness** (positions 4, 18, 46, 47, 48). Why-questions did not favour causal clauses; "decided" (stem `decid`) did not connect to decision statements or meeting titles; praise utterances ("looks excellent") share no words with "praise"; summary questions mixed other meetings into the summary. Fixed generically with causal/commitment verb boosts, a ±1 segment neighbour window, `decision_intent` + `title_topic_flags` + `_DECISION_STMT_RE`, the `praise_hit` rule (`_PRAISE_Q_RE`, `_PRAISE_STEMS`), and a title-targeted summary branch.
3. **Lexical gaps** (positions 16, 39, 56). `Sprint 1` was invisible to `_content_words` because digits are stripped while the transcript says "Sprint one"; `leads` had no synonym link to `responsible`; `must` is a stopword and MFA/Multi-factor are different strings in two real sources. Fixed with the `lead`/`leads` synonym entry, structured-record linking (`structured_text`, `st_ov` boost, verbatim record labels), and the existing decision-record supplement — **no** acronym bridge was added and none fires (see `docs/EVALUATION_REPORT.md` §5 for the exact position-16 trace).
4. **Hardening gaps found during final audit** (not rubric failures, fixed and regression-tested): `.text` blocked/empty exceptions previously masked and conflated with retryable errors; raw JSON could leak when `"answer"` was missing; the evaluator mislabelled all-fallback runs as `"gemini"` and let false refusals pass; mixed 384-dim local vectors could enter a Gemini-dimension collection; `PUBLIC_DEMO` reconciliation could delete non-synthetic rows and per-meeting backfill could fabricate rows; `add_message` lacked a session-ownership check; Insights selectbox collided on duplicate date+title. Details and lessons: `docs/AI_USAGE_AND_MISTAKES.md` entries 11–18.

### 3.1 The 13 baseline positions (1-based indices in `data/evaluation_questions_v2.json`)

| Pos | Question (abridged) | Baseline problem | Generic fix that made it pass |
|---|---|---|---|
| 4 | Why was deployment moved to December 30? | Reason clause not selected; adjacent `client approval` sentence omitted | Causal boost + ±1 neighbour window (`client approval` at char 38, `release train` at 175 of 1479) |
| 7 | What tasks were assigned to Rahul? | Tasks span M06/M08/M13; one task lives in structured action record | `top_k=12`, person match, round-robin, action-record supplement (`reporting API` at char 1515 of 1805) |
| 8 | What action items are assigned to Priya? | Same cross-meeting list gap | Same list mechanism (`training` 252, `navigation` 550, `accessibility` 1073 of 1380) |
| 16 | What must happen for admin accounts regarding login security? | Two real sources: segment says "Multi-factor…" and decision record says "MFA…" | Title overlap + `st_ov>=2` retrieval; segment + linked decision label both emitted (`Multi-factor` 357, `MFA` 1007 of 1139) |
| 18 | What was decided in the architecture planning meeting? *(false refusal)* | `decid` ≠ `decision`; topic words only in title | `decision_intent` + title-anchored `_DECISION_STMT_RE` floor (`AWS` at char 61 of 652) |
| 30 | What task was assigned to Priya for admin training, and by when? | Deadline intent wording; ISO deadline vs "December 28" | `deadline_intent` includes "by when"; `_fmt_deadline` renders `%B %d, %Y` (`training materials` 362, `December 28` 1736 of 2686) |
| 34 | Who must rehearse the rollback plan and by what date? | Passive transcript voice; task verbatim only in action record | `deadline_intent` + linked action record (`December 22` 201, `Rehearse rollback` 1138 of 1311) |
| 39 | When does Sprint 1 end? | Transcript says "Sprint one"; digits ignored by `_content_words` | Linked decision record (`Sprint 1 ends November 27`, char 330 of 360) |
| 42 | Who is responsible for verifying encryption at rest and in transit? | Passive transcript; task verbatim only in action record | Action-record supplement (`Verify encryption` at char 1594 of 1911) |
| 46 | What did the client praise in the feedback session? *(false refusal)* | "looks excellent" shares no words with "praise" | `praise_hit` (+2.0, `ov` floor) and title-anchored floor to `need` (`login design` at char 360 of 1187) |
| 47 | Summarize the security review meeting. | Summary mixed other meetings | Retrieval summary title boost + title-targeted summary branch (`Multi-factor` 31, `Encryption` 127 of 536) |
| 48 | Summarize the budget discussion. | Same summary gap | Same summary branch (`contingency` 66, `QA hours` 182 of 388) |
| 56 | Who leads the backend work? | "leads" not linked to "responsible for" | `_SYNONYMS` `lead`/`leads` → `responsible`/`head` + role-word boost (`responsible for backend` at char 745 of 1046) |

All 13 returned `mode="extractive"`, `retried=False`, and pass under the strict evaluator (retrieval hit + strict context-validated citations + all expected facts + correct non-abstention). The parametrized regression test `test_baseline_11_failures_now_pass` in `tests/test_evaluation_v2.py` locks all 13 positions.

---

## 4. Files changed in this cycle

**Modified (18 code/config/test files):** `.gitignore`, `app.py`, `config.py`, `database.py`, `evaluate.py`, `insights.py`, `llm.py`, `mcp_client.py`, `pages/0_Overview.py`, `pages/1_Meetings.py`, `pages/2_Insights.py`, `pages/3_Evaluation.py`, `pages/4_Monitoring.py`, `pages/5_Connection.py`, `rag.py`, `requirements.txt`, `tests/test_evaluation_v2.py`, `tests/test_ui_pages.py`.

**New test/data files (6):** `tests/test_citation_robustness.py`, `tests/test_gemini_contract.py`, `tests/test_public_demo_security.py`, `tests/test_ui_interactions.py`, `data/evaluation_results.json`, `data/citation_test_results.json`.

**Focused Gemini-fallback fix (commit `298d835`, 6 files):** `rag.py`, `llm.py`, `insights.py`, `pages/2_Insights.py`, `tests/test_gemini_contract.py`, `tests/test_insights_dynamic.py`.

**Documentation:** `README.md`, `AGENTS.md`, and `docs/` — `HLD.md`, `LLD.md`, `ARCHITECTURE.md`, `RAG_PIPELINE.md`, `DATABASE_SCHEMA.md`, `MONITORING.md`, `TESTING_REPORT.md`, `EVALUATION_REPORT.md`, `MCP_INTEGRATION.md`, `DEPLOYMENT.md`, `DEMO_SCRIPT.md`, `INTERVIEW_GUIDE.md`, `AI_USAGE_AND_MISTAKES.md`, `CTO_AUDIT.md`, `BUILD_REPORT.md`, this file, and the new `COMPLETE_PROJECT_STUDY_GUIDE.md`. `docs/Interview_Theory.docx` is an untouched historical export (not regenerated).

**Rubric files:** `data/evaluation_questions.json` and `data/evaluation_questions_v2.json` — **0 diff vs `git HEAD`**.

---

## 5. Major changes, by area

- **MCP (`mcp_client.py`, `mock_mcp_server.py`):** three explicit modes (`MOCK_MCP` real stdio, `REAL_KEPT` discovery-based, `LOCAL_JSON` explicit non-MCP dev fallback); SDK 2.4.1 transport fixes (`create_mcp_http_client(headers=...)` for HTTP, `sse_client(url, headers=...)` for SSE, 2-tuple streams, `input_schema`, `structured_content={"result": ...}` unwrap); schema-validated tool selection; pagination up to 50 pages; sync logging; synthetic-only reconciliation; `PUBLIC_DEMO` coercion of `REAL_KEPT` → `MOCK_MCP`.
- **RAG (`rag.py`):** segment chunking with hard size bound (overlap `_tail` excluded from `segments_json`/`speakers`); cosine Chroma collection `meetmind_version "5"`; embedding signature `{provider, model, dim, version}` in SQLite `index_metadata`; embed-first indexing with `space_changed` reset only after embed success; query-dimension guard; filters-before-ranking hybrid scoring (0.65 semantic + 0.35 BM25, min-max, generic boosts); `top_k` widening (12 timeline/list, 8 tiny queries); per-meeting cap 1 (timeline) / 2 (other) with backfill; evidence metrics + up to `max_retries` re-verified reformulated retry; follow-up resolution (pronoun or ≤3-word question fragment); guardrail pre-check; transcript-injection sentence exclusion; strict moment citations cross-checked against the real context chunk; structured JSON citation IDs bound as explicit inline markers and grouped markers normalized before the unchanged strict validator; Gemini answer loop with at most one constrained retry then extractive fallback; safe fallback reason-code logging (no keys/questions/answers/transcripts); extractive answerer with intent flags, scoring, gates, neighbour window and verbatim linked-record supplements.
- **LLM (`llm.py`):** `gemini-3.5-flash-lite` default generation model (after `gemini-2.5-flash` was retired upstream); `local_embed` 384-dim L2-normalised hash embedding; `embed_texts` whole-batch fallback to local on any failure or partial vector; `generate_text` retries **only** 429 (3 attempts, 0.5 s / 1.0 s backoff) and returns `None` immediately for non-429 exceptions, blocked/empty `.text`; `LLM_STATS` counters (no secrets); safe reason-category logging; chat `SYSTEM_PROMPT` asks for both inline `[n]` markers and JSON `citations`, while `summarize_meeting` uses plain-text `SUMMARY_PROMPT`.
- **Database (`database.py`, `utils.py`):** v2 schema (13 tables), additive idempotent migrations, `meeting_change_hash` vs `meeting_index_hash`, `stable_chunk_id`, per-operation connections with `PRAGMA foreign_keys=ON`, session-scoped conversations (`owns_conversation`, `get_messages` join, `add_message` `PermissionError`), global-empty-only structured backfill, `sync_logs.indexed` = changed meetings count.
- **Insights (`insights.py`):** DB-only decision tracker, action items + CSV, risks, auto-detected conflict pairs, metrics; heuristic enrichment only for source meetings that have none of decisions/actions/risks; offline summaries labelled `stored-records (offline)`; live summaries cached by prompt-versioned content key (`summary-prompt-v2`, `summary_cache_key()`), so old raw-JSON cached summaries are bypassed after the prompt fix.
- **Evaluation (`evaluate.py`):** 58-case v2 dataset (original 24 preserved + 34 new, dev/held-out 29/29); eligible-only metrics with N/D; strict `passed` (false refusal on an answerable case fails); mode-count-derived `provider`; `generation_modes` and `llm_stats` in summary; output routing (offline → `data/evaluation_results.json`, any Gemini → gitignored `data/evaluation_results_live.json`, `--out` overrides).
- **UI (`app.py`, `pages/`):** 7 screens; `PUBLIC_DEMO` disables sync, rebuild, evaluation run and manual tool discovery; per-answer `Mode:` caption; `Source [id]` expanders showing speaker, timestamp, evidence, moments and linked structured records; conversation download; Overview page; Monitoring page (cards, nearest-rank p95, chart, recent table, rule alerts); Connection page (read-only config status, tool discovery).
- **Security (`config.py`, `app.py`, `rag.py`, `mcp_client.py`, `insights.py`, `utils.py`):** `is_public_demo()`; `PUBLIC_DEMO` synthetic-only reads, retrieval, indexing, reconciliation and guard-based coercion; user guardrail regex; in-process live-action rate limiting (`check_rate_limit`) for chat and summaries; API keys only via env/Secrets and never printed or logged (Connection page shows only booleans/labels).
- **LLM prompt fix (`llm.py`):** `summarize_meeting` uses a dedicated plain-text `SUMMARY_PROMPT` (explicitly forbids JSON) instead of the JSON-mode `SYSTEM_PROMPT`; this fixed the deployed Insights summary showing a raw JSON envelope. `tests/test_gemini_contract.py` asserts the summary prompt contains `NOT JSON` and no `Return JSON`. Post-redeploy browser check on commit `298d835` confirmed uncached M02 renders plain-text sections with no raw JSON envelope.
- **Gemini chat fallback fix (`rag.py`, `llm.py`, `insights.py`, `pages/2_Insights.py`):** structured JSON citations are now bound as explicit inline markers before strict validation; grouped `[1, 2]` markers normalize to `[1][2]`; invalid/out-of-range IDs remain rejected; safe reason-code diagnostics are logged; summary cache key includes `SUMMARY_CACHE_VERSION`. See `docs/DEPLOYMENT_VERIFICATION_REPORT.md` §3.

---

## 6. Measured verification results

### 6.1 Automated tests and coverage (fresh runs this cycle)

| Command | Result |
|---|---|
| `python -m pytest tests -o addopts=` | **137 passed, 1 skipped, 0 failed** in 138 collected (skip = opt-in live Gemini smoke test); 107.43s pytest time (109.44s wall) in the final post-fix run |
| `python -m pytest tests --cov=rag --cov=database --cov=mcp_client --cov=insights --cov=utils --cov=llm --cov=evaluate --cov=config --cov-report=term-missing` | **88%** total; per module: `rag` 89%, `database` 94%, `evaluate` 90%, `insights` 95%, `llm` 90%, `mcp_client` 72%, `config` 76%, `utils` 92% (2161 statements, 267 missed, 1894 covered); 120.48s pytest time (122.64s wall), reproduced at 127.32s |
| Clean-venv install from `requirements.txt` (7 pins) | Install OK, `pip check` clean, 65-test subset passed |
| Remote GitHub Actions CI | Run `52773527184` for `298d835` completed **success** (pytest + offline `evaluate.py`; created `2026-12-30T14:47:37Z`, completed `14:49:10Z`); earlier runs passed for `1228363` and `0b2f1e4` |
| Fresh-checkout CI simulation (offline, `MCP_MODE=mock`, temp DB/Chroma) | `evaluate.py` 58/58, `pytest tests/test_app.py` 11/11 |

Test suite composition (17 files, 138 collected): see `docs/TESTING_REPORT.md` for the per-file table. The 4 newer tests are rate-limit unit/AppTest tests in `tests/test_public_demo_security.py` (now 11 tests).

### 6.2 Complete offline evaluation (fresh run this cycle)

Command: `python evaluate.py --out <temp>/final_offline_eval.json` (written to a temp path so the committed snapshot was not overwritten; identical results confirmed against `data/evaluation_results.json`). Provider: `local-extractive`, `gemini_client_configured=false`, embedding provider `local` / `local-hash-384`, zero Gemini calls (`llm_stats` all zero).

| Metric | All 58 | dev 29 | heldout 29 | Original 24 |
|---|---|---|---|---|
| Passed | **58/58** | 29/29 | 29/29 | **24/24** |
| Retrieval hit | 49/49 (1.000) | 25/25 (1.000) | 24/24 (1.000) | 18/18 (1.000) |
| Citation validity (strict) | 49/49 (1.000) | 25/25 | 24/24 | 18/18 |
| Correctness | 49/49 (1.000) | 25/25 | 24/24 | 18/18 |
| Abstention accuracy | 9/9 (1.000) | 4/4 | 5/5 | 6/6 |
| Incorrect refusal (false refusal) | 0/49 (0.000) | 0/25 | 0/24 | 0/18 |
| Timestamp accuracy (eligible) | 2/2 | 1/1 | 1/1 | N/D (0 eligible) |
| Speaker accuracy (eligible) | 8/8 | 3/3 | 5/5 | N/D (0 eligible) |
| Recall@K | 0.990 | 0.980 | 1.000 | 0.972 |
| MRR | 0.687 | 0.718 | 0.655 | 0.542 |
| Citation precision (meeting-level) | 0.411 | 0.442 | 0.379 | 0.390 |
| Citation coverage | 0.990 | 0.980 | 1.000 | 0.972 |
| Evidence support | 0.907 | 0.955 | 0.857 | 0.833 |
| Avg / p95 response time | 27.2 ms / 48.6 ms | 26.1 / 39.8 ms | 28.2 / 49.7 ms | 28.2 / 48.6 ms |

Generation modes observed: `{gemini: 0, extractive: 49, abstain: 5, guardrail: 4, error: 0}`; `gemini_verified_answers = 0`, `fallback_extractive_answers = 49`.

**Fresh end-of-cycle re-run (repeatability check):** an additional offline run with a fresh temporary `DATABASE_PATH`/`CHROMA_PATH` and `--out` to a temp file again produced **58/58** with **zero per-case differences** versus the committed snapshot on every non-timing field (all 13 baseline positions `mode="extractive"`, `passed=true`). Latency on that run was **20.9 ms avg / 35.4 ms p95** (dev 20.6 / 33.5 ms; heldout 21.1 / 35.4 ms), lower than the committed snapshot's 27.2 / 48.6 ms because timing depends on machine load; all accuracy and citation metrics were identical. The repository's `data/evaluation_results.json` was verified unchanged (SHA-256 before == after) and `query_logs`/`evaluation_runs` in the repo DB were not touched.

**Honest reading of secondary metrics:** answer-level accuracy is 100% under the evaluator's rubric (retrieval hit, strict citation validity, expected facts present, correct abstention/refusal), but the extractive answers are deliberately inclusive: they quote supporting transcript lines and labelled linked records, so extra *real* meetings are cited (citation precision 0.411) and exact-phrase ranking is imperfect (MRR 0.687). These are disclosed, not hidden.

### 6.3 Baseline failure resolution check

- `pytest tests/test_evaluation_v2.py -o addopts= -k "baseline_11_failures_now_pass or rubric_files_unmodified"` → passes; the 13 parametrized positions (4, 7, 8, 16, 18, 30, 34, 39, 42, 46, 47, 48, 56) each pass under the strict evaluator.
- Fresh evaluation independently shows 0 incorrect refusals and 58/58.
- `git diff HEAD -- data/evaluation_questions.json data/evaluation_questions_v2.json` → empty.

### 6.4 Live Gemini status — full live evaluation NOT RUN; post-fix deployed smoke observed

- Local credential presence check: no `GOOGLE_API_KEY` in the local environment (only a boolean was checked; no value was read, printed or logged). Secrets were managed only by the maintainer in Streamlit Cloud; this agent never accessed, printed, or edited secret values. Production logs are maintainer-only and were not read by the agent.
- Consequently the **full live 58-case Gemini evaluation was not executed** and no live evaluation metrics are reported in this file. `data/evaluation_results.json` remains the offline snapshot; no `data/evaluation_results_live.json` exists.
- What *is* verified about the Gemini paths: 13 mocked contract tests (`tests/test_gemini_contract.py`, `test_01`…`test_13`) using `FakeGeminiClient` with zero network calls, plus the opt-in live smoke test (skipped). Mocked contract tests prove code behaviour, **not** live model quality.
- **Root cause/fix (`298d835`):** `rag.generate_answer` discarded the structured JSON `citations` list and relied only on inline markers; grouped `[1, 2]` markers were not normalized before the unchanged strict `validate_citations`. Valid structured IDs are now bound as explicit inline markers, grouped markers normalize, invalid/out-of-range IDs still fail, safe reason codes are logged (no key/question/answer/transcript), and the summary cache key is prompt-versioned (`summary-prompt-v2`). Strict validation was not weakened.
- **Post-fix deployed smoke (deployed `298d835`, public demo; from `docs/DEPLOYMENT_VERIFICATION_REPORT.md`, not a substitute for the 58-case run):** the deployed index used live `gemini/gemini-embedding-001` embeddings (16 chunks, dim 3072), and uncached M02 `Generate summary` rendered plain text (`Discussion points`, `Decisions`, `Action items`, `Risks`, `Open questions`) with no raw JSON envelope. Chat results: `What is the final deployment deadline?` → **`Mode: gemini`** (1029 ms, citations 1–4); `What tasks were assigned to Rahul?` → **`Mode: gemini`** (1839 ms, citations 1,2,4,7); follow-up `By when will he finish the migration scripts?` → **`Mode: gemini`** (1061 ms, citations 1–7); timeline `How has the deployment deadline changed over time?` → still `Mode: extractive` (1977 ms; fresh-session retry 2282 ms, citations 1–9); `Who won the 2026 FIFA World Cup?` → `Mode: abstain` (1304 ms, no citations). Citation expanders showed speaker/timestamp/evidence and linked records.
- Historical context only: an earlier v1-era cloud check (commit `43f6c75`, before this rewrite) observed a live `Mode: gemini` answer. That does not verify this final code.

### 6.5 Seven Streamlit screens

| Screen | Verification |
|---|---|
| AI Chat (`app.py`) | AppTest (startup, ask → cited answer, conversation download, session ownership reset); real Chromium desktop + Edge 390×844 mobile; real-browser `PUBLIC_DEMO=true` |
| 0 Overview | AppTest metrics + chart; real browser (desktop & mobile) |
| 1 Meetings | AppTest (filters, disabled buttons in public demo); real browser stdio sync (16 fetched/indexed); Meetings filters verified in UI test |
| 2 Insights | AppTest (metrics, tracker, CSV download, offline summary + cache caption); real browser |
| 3 Evaluation | AppTest (public-demo snapshot shown, Run disabled in public demo); real browser did **not** click Run (would overwrite the snapshot) |
| 4 Monitoring | AppTest (empty state, populated cards, nearest-rank p95 `"19 ms"`, alerts); real browser |
| 5 Connection | AppTest (discovery, read-only config status); real browser discovered 4 tools via stdio mock |

Real-browser evidence from this cycle (previously executed, servers stopped afterwards): Chromium desktop on port 8517 visited all 7 screens with **0 console errors**; headless Edge via CDP at 390×844 reported `innerWidth=390`, document scroll width 390 (no horizontal overflow), off-canvas sidebar, working chat/citations (DOM geometry only — screenshots were not visually inspected); a real browser with `PUBLIC_DEMO=true` on port 8518 and a bogus `KEPT_MCP_URL=https://real-kept-should-never-be-called.invalid/mcp` auto-synced 16 synthetic meetings via stdio mock, showed admin buttons `disabled: true`, displayed the committed evaluation snapshot, and answered a chat question with citation `[1]`.

### 6.6 Public-demo security, rate limiting, and session isolation

- `tests/test_public_demo_security.py` (11 tests): 7 `PUBLIC_DEMO`/isolation tests (`REAL_KEPT` coerced to `MOCK_MCP` under `PUBLIC_DEMO`; guard `MCPError`s in transport/discovery/sync; reconciliation never deletes non-synthetic (`real`/`real_kept`/`kept`) rows; synthetic-only reads; private-source exclusion from retrieval and indexing; admin actions disabled in UI; `PUBLIC_DEMO` read from either CONFIG or current env) + **4 rate-limit tests**: per-session sliding-window isolation and scope, global cap across new sessions with bucket pruning, AppTest chat blocking excess live Gemini calls at the per-session limit, AppTest Insights summary blocking excess live calls at the per-session limit. Denied requests do not consume quota and are not persisted to `query_logs`.
- Rate-limit design (`utils.py`): `RATE_LIMIT_RULES` chat `{window 60s, per_session 12, global 30}`, summary `{window 60s, per_session 3, global 12}`; called only when `is_live()` (offline extractive mode is unaffected); check-and-record is atomic under a lock; stale buckets are pruned. Caveats: in-process only, resets on process restart/reboot, not shared across replicated instances; per-session key is the browser session id (not authentication).
- Session isolation: `tests/test_database_v2.py` covers `owns_conversation`, session-filtered listing, cross-session `get_messages` returning `[]`, and `add_message` raising `PermissionError("Conversation does not belong to this session")`; `app.py` resets foreign conversation IDs on rerun. **Documented limit:** this is browser-session isolation for a synthetic demo, not authentication.
- Real-browser `PUBLIC_DEMO=true` run (above) confirmed the lockdowns end-to-end.

### 6.7 Citation robustness

`pytest tests/test_citation_robustness.py` regenerates `data/citation_test_results.json`: **163/163 (100%)** across 11 scenarios (`multiple_speakers` 10, `multiple_timestamps_in_chunk` 20, `similar_speaker_names` 12, `missing_timestamps` 9, `missing_speakers` 9, `multiple_meetings` 17, `long_segments` 20, `incorrect_ids` 20, `correct_meeting_wrong_statement` 16, `correct_statement_wrong_timestamp` 14, `fabricated_evidence` 16); metrics: speaker accuracy 18/18, timestamp accuracy 16/16, valid citation acceptance 43/43, invalid citation rejection 73/73, segment integrity 13/13.

### 6.8 Documentation consistency

A UTF-8 check script scanned `README.md`, `AGENTS.md` and every tracked `docs/*.md` for stale unqualified numbers, wrong constants (`meetmind_version "3"`, old test counts, old 47/58 in non-historical context), unbalanced code fences, raw pipes in Markdown table cells, and Mermaid block sanity. Historical numbers in this cycle's docs are labelled as historical/baseline; all current numbers match the source and the snapshots. The verbatim Real Kept sentence appears in `README.md`, `docs/FINAL_BUILD_REPORT.md`, `docs/DEMO_SCRIPT.md`, `docs/MCP_INTEGRATION.md`, `docs/CTO_AUDIT.md`, and `docs/COMPLETE_PROJECT_STUDY_GUIDE.md`.

---

## 7. Git review and secret scan

- Branch `main` synced with `origin/main` at the final commits: `c2c14cf` → `a1b71ca` → `961c9fe` → `bf628bd` → `1228363` (rate limiting) → `0b2f1e4` (plain-text `SUMMARY_PROMPT`) → **`298d835`** (structured JSON citation binding, grouped marker normalization, safe fallback diagnostics, versioned summary cache + regression tests), followed by a docs-only refresh. `git push origin main` was authorized by the maintainer.
- GitHub Actions: run `52773527184` for `298d835` completed **success** (pytest + offline `evaluate.py`; created `2026-12-30T14:47:37Z`, completed `14:49:10Z`). Earlier run `52769049094` for `0b2f1e4` also succeeded.
- Secret scan of the full diff and untracked additions (patterns `AIza[0-9A-Za-z_-]{30,}`, `BEGIN ... PRIVATE KEY`, bearer tokens): only labelled fake fixtures (`AIzaFAKE_...`) inside tests, no real credentials. `.env`, `*.db`, `data/chroma/`, `.coverage`, `data/evaluation_results_live.json` remain untracked/gitignored; no private data committed.
- `data/evaluation_results.json` (58/58, `local-extractive`) and `data/citation_test_results.json` (163/163) are committed snapshots; `data/evaluation_questions.json`, `data/evaluation_questions_v2.json`, and `docs/Interview_Theory.docx` are unchanged vs `git HEAD`.

---

## 8. Deployment — applied and verified

**Local:** complete and verified; `python -m streamlit run app.py` serves all 7 screens on `http://localhost:8501`.

**Streamlit Community Cloud (applied 2026-12-30 with maintainer authorization):**

1. `git push origin main` completed (Streamlit Cloud redeployed `https://meetmind-ai-app.streamlit.app/` automatically).
2. In **Settings → Secrets**, the maintainer set (TOML), preserving the existing `GOOGLE_API_KEY` value (never printed or shared):
   ```toml
   MCP_MODE = "mock"
   PUBLIC_DEMO = true
   GEMINI_MODEL = "gemini-3.5-flash-lite"
   GEMINI_EMBEDDING_MODEL = "gemini-embedding-001"
   ```
3. **Save → wait ~1 minute → Reboot app.** Reboot cleared the ephemeral SQLite/Chroma storage; the next visit auto-synced the 16 synthetic meetings through stdio mock MCP and rebuilt the index automatically (`ensure_synced` → `ensure_indexed`). **Do not click Rebuild** in `PUBLIC_DEMO=true` — that button is intentionally disabled; the old checklist item saying "Rebuild index once" is obsolete.
4. **Verified live after reboot** (see `docs/DEPLOYMENT_VERIFICATION_REPORT.md`): initial boot showed `Indexed meetings 16`, `Vector chunks 16`, `Data source: MOCK_MCP`, `Index embeddings: gemini/gemini-embedding-001`, `Public demo mode: synthetic data only; admin sync/eval actions disabled.`, last sync fetched 16 / indexed 9 (changed-meeting count) / failed 0 -> post-fix wake/reload fetched 16 / indexed 16 / failed 0; Overview/Insights 17 decisions / 18 action items / 16 risks; Meetings and Evaluation and Connection admin buttons disabled; Evaluation shows committed 58/58 snapshot with `Effective provider: local-extractive`; Connection shows `Public demo mode: True`, `Kept MCP URL configured: False`, index signature `{'provider': 'gemini', 'model': 'gemini-embedding-001', 'dim': 3072, 'version': '1'}`, 4 mock MCP tools. Post-fix (`298d835`) deployed smoke produced validated `Mode: gemini` answers for deadline, Rahul-task, and follow-up prompts; the timeline prompt still returned `Mode: extractive`; the unsupported question returned `Mode: abstain`; live `Generate summary` on uncached M02 rendered plain text with no raw JSON envelope.
5. (Still optional, not run) a full live evaluation with a local key requires explicit quota authorization: `python evaluate.py` writes gitignored `data/evaluation_results_live.json`; report separately from the offline 58/58.

Do not run `python evaluate.py` or click **Run evaluation** on a local `PUBLIC_DEMO=false` instance unless you intend to overwrite `data/evaluation_results.json`. Do not modify production Secrets or reboot the deployed app without maintainer authorization.

---

## 9. Monitoring verification

`pages/4_Monitoring.py` renders from SQLite `query_logs` (latest 500 rows, instance-global), `sync_logs`, `index_metadata` and the live vector-store count: 10 metric cards with nearest-rank p95, a chronological response-time line chart (newest 50), a 50-row recent-queries table showing request IDs (not question text), four rule-based alerts, provider/storage status, sync history and an explicit empty state. Verified by AppTest (empty and populated; p95 nearest-rank test) and real browser. No token/cost metrics exist and none are displayed. Full details and caveats: `docs/MONITORING.md`.

---

## 10. Limitations and external dependencies

- **Externally blocked:** full live 58-case Gemini evaluation (no local key; quota/cost needs maintainer authorization); Real Kept end-to-end verification (no official access/endpoint/credentials/schema).
- **Live chat fallback:** the structured-JSON citation fix (`298d835`) produced validated `Mode: gemini` answers for 3 of 4 factual live prompts, but the timeline prompt still falls back to labelled `extractive` under strict citation validation. The exact safe reason code is now in deployed server logs for the maintainer; logs are not agent-readable. Live Gemini chat quality is therefore partially verified, not fully verified.
- **Rate limiter scope:** in-process only (single Streamlit Cloud process); not distributed across replicas, resets on reboot, and is keyed by browser session id (not authentication).
- **Architecture limits:** single-instance SQLite + embedded ChromaDB; Streamlit Community Cloud storage is ephemeral (auto re-sync mitigates); session isolation is not authentication; monitoring is instance-global with a 500-row window; UI catch-all errors are not written to `query_logs`.
- **Quality limits (disclosed):** offline extractive answers are inclusive verbatim quotes and labelled linked records, not fluent prose — timeline answers are chronological cited moments rather than a synthesized narrative; citation precision (meeting-level) is 0.411 and MRR 0.687; timestamp/speaker accuracy denominators are small (2 and 8 eligible cases); conflict detection is decision-pair heuristics, not logical proof; one-time minor UX items (page titles not renamed, `use_container_width` deprecation warnings) remain.
- **Historical-only materials:** `docs/Interview_Theory.docx` is an untouched earlier export; `docs/BUILD_REPORT.md` §1–13 and `docs/CTO_AUDIT.md` main body are labelled historical snapshots.

---

## 11. Exact commands

```bash
# from MeetMind-AI/
.\.venv\Scripts\python.exe -m pytest tests -o addopts=            # 137 passed, 1 skipped (138 collected)
.\.venv\Scripts\python.exe -m pytest tests --cov=rag --cov=database --cov=mcp_client --cov=insights --cov=utils --cov=llm --cov=evaluate --cov=config --cov-report=term-missing
.\.venv\Scripts\python.exe evaluate.py --out <temp-path>.json     # offline; does not overwrite committed snapshot
.\.venv\Scripts\python.exe evaluate.py --split heldout            # held-out split only
.\.venv\Scripts\python.exe -m streamlit run app.py                # http://localhost:8501
.\.venv\Scripts\python.exe mock_mcp_server.py                     # optional standalone stdio mock MCP server
```

On Linux/CI use `python` in place of `.\.venv\Scripts\python.exe`. `-o addopts=` only matters on this machine because a parent directory `pyproject.toml` adds `-q`.

---

## 12. Five-minute demo

See `docs/DEMO_SCRIPT.md`: sidebar labels → final deadline → timeline evolution (offline extractive lists cited chronological moments; Gemini synthesizes the narrative when validated; the live timeline prompt currently still falls back to extractive) → Priya action items → abstention + guardrail → Meetings/Connection (real stdio MCP) → Insights → Evaluation snapshot (`58/58`, original 24/24, `local-extractive`) → Monitoring → close with 137 passed + 1 skipped, 88% coverage, limitations, and the verbatim Real Kept status.

---

## 13. Accuracy statement

Every current number in this report was produced by executing this working tree in this environment during the final verification cycle (offline/local provider unless explicitly labelled mocked, live-deployed, or historical). Live and offline results are kept strictly separate. No expected answer, rubric file, or test assertion was altered to improve a score. Where verification was impossible (full live 58-case evaluation without a local key, Real Kept without access), the status is stated as externally blocked rather than estimated.
