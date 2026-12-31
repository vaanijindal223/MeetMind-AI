# Independent CTO Audit — MeetMind AI (2026-12-30)

> **HISTORICAL AUDIT SNAPSHOT — superseded by the addenda at the end of this file.**
> Everything from this banner to the `Final re-verification addendum` heading records the repository **as it was at the time of that audit**: 71 tests, offline 47/58, original-24 20/24, score 7.5/10, and action-list step 2 ("Rebuild index once"). Those figures and that step are **not current**: the final verification cycle fixed the 13 baseline positions (now 58/58 offline, original-24 24/24), grew the suite to 138 collected (137 passed, 1 skipped), pushed to `origin/main`, deployed the public demo with `PUBLIC_DEMO=true`, and made the manual Rebuild button disabled under `PUBLIC_DEMO=true` (Reboot triggers the automatic rebuild instead). The focused debugging cycle (`298d835`) then added structured JSON citation binding and safe fallback diagnostics. See the addenda below, `docs/DEPLOYMENT_VERIFICATION_REPORT.md`, and `docs/FINAL_BUILD_REPORT.md` for current numbers.

Scope: full repository re-verification against Project 8.2, **not** trusting
prior reports. Methods: source inspection, fresh test execution, a brand-new
synthetic dataset (OrbitPay: different people/dates/project/decisions),
independent metric recomputation from raw results, interactive AppTest chat,
live-server + `/healthz` probes, pin-vs-installed comparison.

## Evidence summary

| Check | Result |
|---|---|
| Test suite | **71/71 passed** (was 70; +1 regression test added by this audit) |
| Evaluation (offline, 58) | 47/58 · hit 0.959 · Recall@K 0.922 · correctness 0.756 · citation 1.000 — **independently recomputed from `evaluation_results.json`: summary matches exactly** |
| Original-24 subset | 20/24 (baseline v1: 13/24) |
| MCP (mock) | Real stdio session: 4 tools discovered with schemas; 16 meetings fetched with transcripts/segments (suite + manual) |
| MCP (real Kept) | Adapter implemented; **not verified** — no endpoint/credentials available |
| Fresh-dataset generalization (OrbitPay, 5 meetings) | **22/22 checks passed** after 1 fix (below): timeline retrieval O1/O3/O4, exact moment citation (Elena Petrova 16:30), vendor reasoning, unseen-person actions, topic-switch, abstention, guardrail, dynamic insights with zero Atlas residue, DB↔vector hash consistency, session isolation |
| Interactive UI | AppTest: load 0 exceptions; chat ask → "December 30" + 3 citation expanders, 0 exceptions; all 7 pages open clean |
| Live boot | `GET /` 200 and `GET /healthz` 200 (Dockerfile HEALTHCHECK valid) |
| Pins | `pip freeze` matches `requirements.txt` exactly (streamlit 1.69.0, chromadb 1.5.9, mcp 2.4.1, google-genai 3.12.0, dotenv 1.2.5, pytest 9.2.0) |
| Hardcoding scan | No dataset facts in production logic. Found: dataset-flavoured *suggested questions* in `app.py` (UI prompts) — genericised. Comments in `utils.py` use example names (documentation only) |

## Issues found by this audit (all fixed + regression-tested)

1. **Follow-up generation used the unresolved question** — `answer_question`
   retrieved with the resolved topic but generated/extracted against the raw
   follow-up ("Who approved it?"), whose content words barely overlap evidence.
   Fresh-dataset follow-up abstained despite perfect retrieval. Fixed: generate
   against the resolved question.
2. **Stemmer mismatch `approved` vs `approval`** — "approv" ≠ "approval"
   silently zeroed overlap. Fixed with a targeted `-al`→`` rule (approval→approv).
3. **Context window was next-sentence only** — the approving sentence *preceded*
   the picked sentence. Extended to ±1 neighbours.
4. **Dead code** — `llm.extract_insights` and `utils.word_count` defined but
   never called anywhere. Removed.
5. **Dataset-specific suggested questions** in `app.py` — replaced with generic prompts.

## Compliance matrix

| Requirement | Status |
|---|---|
| Chat answers across past meetings with moment citations; abstains when unsure | ✅ IMPLEMENTED AND VERIFIED |
| Kept via MCP — mock path | ✅ IMPLEMENTED AND VERIFIED (real stdio MCP) |
| Kept via MCP — real server | ⚠️ IMPLEMENTED BUT NOT VERIFIED (external dependency: official Kept access) |
| RAG building block | ✅ IMPLEMENTED AND VERIFIED |
| Evaluations & guardrails | ✅ IMPLEMENTED AND VERIFIED |
| Dynamic insights (no hardcoding) | ✅ VERIFIED on two independent datasets |
| Conversation persistence + isolation | ✅ VERIFIED (session-scoped; **not** authentication — documented) |
| DB ↔ vector consistency | ✅ VERIFIED (hash sets equal on fresh data; signature guard tested) |
| Frontend (7 pages, interactive chat) | ✅ VERIFIED (AppTest + live boot) |
| Monitoring | ✅ VERIFIED (DB-backed metrics + rule alerts; empty-state clean) |
| Deployment config (Cloud + Docker + CI) | ✅ Config verified locally; v2 **not pushed** per standing instructions — live site still runs v1 |
| Clean install | ✅ VERIFIED (fresh venv from pins, prior phase; pins re-checked identical) |
| Documentation accuracy | ✅ Cross-checked: model defaults code↔`.env.example`↔README consistent; metrics in docs match `evaluation_results.json` |

## Honest score: **7.5 / 10**

Strong, genuinely-working core (real MCP, honest abstention, exact citations,
corrected metrics, real tests). Deductions: real-Kept unverified (external),
offline correctness 0.756 vs 0.85 target with 4 original questions still
failing on rubric phrasing, v2 not yet deployed (live site lags the repo),
session isolation is not auth, single-instance storage limits.

## Remaining issues

- **Critical:** none found in local functionality.
- **Major:** (1) Real Kept unverified — needs official access. (2) v2 code is
  committed locally (`bf628bd` + audit fixes) but **not pushed** — live
  deployment is one version behind. (3) `PUBLIC_DEMO` must be set `true` in
  cloud Secrets after that push, or sync/rebuild/eval actions stay enabled publicly.
- **Minor:** timestamp/speaker accuracy 1.000 rests on small eligible samples
  (disclosed in results); `llm.py` live branches untestable offline (53%);
  local DB retains pre-v2 conversation rows with empty session (invisible in UI).

## Readiness verdicts

- **Internship submission:** ✅ Ready — *after* the two maintainer actions
  below (push + PUBLIC_DEMO secret). Submit with `docs/FINAL_BUILD_REPORT.md`
  + this audit; limitations are documented rather than hidden.
- **Live CTO demo:** ✅ Ready locally now (`streamlit run app.py`, 5-minute
  script in `docs/DEMO_SCRIPT.md`). For the *public URL* demo, push first so
  the cloud app matches this audited code.

## Exact actions for the maintainer (you)

1. `git push origin main` (approves deployment of audited v2; Streamlit Cloud auto-redeploys).
2. In Streamlit Secrets add/keep: `GOOGLE_API_KEY`, `MCP_MODE="mock"`, `PUBLIC_DEMO=true` → Save → Reboot app → Meetings → Rebuild index once.
3. (Optional, strengthens evaluation section) Run one **live** evaluation with your key and file it separately from offline numbers: `python evaluate.py` (uses quota).
4. (Only when Kept access exists) Set `MCP_MODE=real` + Kept's official values, verify via Connection page discovery + one sync; until then keep claiming mock-verified only.

---

## Final re-verification addendum (2026-12-30)

This addendum re-audits the final working tree after the hardening/verification cycle. All earlier sections above are retained as a **historical snapshot** (7.5/10 at that time, 47/58 offline, 71 tests); the evidence and score below supersede them. At the time this addendum was first written nothing had been pushed or deployed; it was subsequently updated after the maintainer authorized the push, applied Streamlit Secrets, and rebooted the app (see the deployment addendum at the end and `docs/DEPLOYMENT_VERIFICATION_REPORT.md`).

### Tests, coverage, and installation

| Check | Fresh result |
|---|---|
| Full suite (`pytest tests -o addopts=`) | 138 collected → **137 passed, 1 skipped, 0 failed** (skip = opt-in live Gemini smoke test, needs `GOOGLE_API_KEY` + `MEETMIND_RUN_LIVE_TESTS=1`); focused `test_gemini_contract.py`: 13 passed, 1 skipped |
| Statement coverage (8 core modules) | **88%** (2161 statements, 267 missed, 1894 covered): `rag` 89%, `database` 94%, `evaluate` 90%, `insights` 95%, `llm` 90%, `mcp_client` 72%, `config` 76%, `utils` 92% (`docs/TESTING_REPORT.md`) |
| Clean-venv install (7 pinned requirements) | Installed cleanly, `pip check` clean, 65-test subset passed |
| Fresh-checkout CI simulation (offline, `MCP_MODE=mock`) | `evaluate.py` 58/58; `pytest tests/test_app.py` 11/11 |

### Evaluation (offline, fresh run — separate from live Gemini)

- **58/58** passed: dev 29/29, heldout 29/29, **original-24 subset 24/24** (historical: v1 13/24, session-start v2 20/24).
- Eligible-only primary metrics: retrieval hit 49/49, strict citation validity 49/49, correctness 49/49, abstention 9/9, incorrect refusal 0/49, timestamp 2/2, speaker 8/8 (original subset timestamp/speaker N/D with 0 eligible cases).
- Secondary metrics (disclosed, not hidden): Recall@K 0.990, MRR 0.687, meeting-level citation precision 0.411, citation coverage 0.990, evidence support 0.907; avg 27.2 ms / p95 48.6 ms (committed snapshot). A fresh end-of-cycle re-run (temp DB/Chroma, temp `--out`) again gave 58/58 with zero non-timing per-case differences and 20.9 ms avg / 35.4 ms p95 — latency varies with load, accuracy metrics did not; the snapshot was verified unchanged.
- `provider="local-extractive"`, `gemini_client_configured=false`, embedding provider `local` / `local-hash-384`; `generation_modes = {gemini: 0, extractive: 49, abstain: 5, guardrail: 4, error: 0}`; `gemini_verified_answers = 0`; `llm_stats` all zero.
- **13 baseline positions fixed generically, zero rubric edits:** all 13 positions (11 failures 4, 7, 8, 16, 30, 34, 39, 42, 47, 48, 56 + 2 false refusals 18, 46) pass under the strict evaluator; `git diff HEAD -- data/evaluation_questions.json data/evaluation_questions_v2.json` is empty. Position 16 is a segment ("Multi-factor…") plus linked decision record ("MFA…"), not a synonym bridge.

### Live Gemini — full live evaluation not run; deployed smoke observed

- No local `GOOGLE_API_KEY` was present (presence checked as a boolean only; value never printed or logged). Secrets were set/rebooted only by the maintainer in Streamlit Cloud. The full live 58-case Gemini evaluation was therefore **not run**; no live evaluation metrics are claimed and `data/evaluation_results.json` remains the offline snapshot.
- Gemini code paths are verified **with mocks** by 13 contract tests in `tests/test_gemini_contract.py` using `FakeGeminiClient` (zero network): embeddings provider/model/dim, whole-batch local fallback on failed/partial batches, JSON-mode request config, plain-text summary prompt (no JSON request), 429-only retry, non-429 immediate `None`, blocked/empty `.text`, `_parse_gemini_json` answer-field check, citation retry, provider labelling, signature rebuild, dimension guards, structured JSON citation binding, grouped marker normalization, and safe diagnostic log privacy. The opt-in live smoke test is skipped. Official Google docs confirm `gemini-3.5-flash-lite` (stable/GA, structured output/JSON) and `gemini-embedding-001` (stable text embedding, 2048-token input, dims 128–3072).
- **Post-fix deployed smoke on `298d835`** (after maintainer authorization; see focused addendum at the end): live Gemini embeddings (`gemini-embedding-001`, dim 3072, 16 chunks), plain-text live `Generate summary` on uncached M02, and validated `Mode: gemini` chat answers for the deadline, Rahul-tasks, and follow-up prompts; the timeline prompt still returned `Mode: extractive`; the unsupported question returned `Mode: abstain`. Details: `docs/DEPLOYMENT_VERIFICATION_REPORT.md`.
- Historical v1 cloud `Mode: gemini` observation belongs to the `43f6c75` era and does not verify this final code.

### Citation robustness, public demo, session isolation, screens

- `tests/test_citation_robustness.py`: 11 scenario tests → **163/163** ledger checks (`data/citation_test_results.json`): speaker 18/18, timestamp 16/16, valid-citation acceptance 43/43, invalid-citation rejection 73/73, segment integrity 13/13; deterministic re-runs byte-identical.
- `tests/test_public_demo_security.py` (11 tests): 7 public-demo/isolation tests (`REAL_KEPT`→`MOCK_MCP` coercion, `MCPError` guards, synthetic-only reconciliation/reads, private-source exclusion, disabled admin actions, session isolation) + **4 rate-limit tests** (per-session window isolation/scope, global cap with bucket pruning, AppTest chat cap, AppTest summary cap; denied requests do not consume quota or persist). Live-action limits (`utils.check_rate_limit`, only when `is_live()`): chat 12/min per session + 30/min app-wide; summary 3/min per session + 12/min app-wide; in-process only, not distributed. Real-browser `PUBLIC_DEMO=true` run (bogus `KEPT_MCP_URL`, port 8518) auto-synced 16 synthetic meetings via stdio mock, showed buttons `disabled: true`, the committed 58/58 snapshot, and a cited chat answer. Session isolation (`owns_conversation`, session-filtered list/messages, `add_message` `PermissionError`) verified; documented as demo isolation, not authentication.
- 7 screens verified: 21 AppTest tests; real Chromium desktop (all 7 screens, 0 console errors, did not click Run evaluation); headless Edge CDP 390×844 mobile (no horizontal overflow; DOM geometry only); the real-browser public-demo run above; plus the deployed-app verification below. Earlier real-browser evidence is preserved and no unperformed browser run is claimed.
- Real MCP: stdio client discovers 4 tools (`list_meetings`, `get_meeting`, `get_transcript`, `search_meetings`), fetches 16 meetings with transcripts/segments. Mock MCP integration verified through actual MCP communication. Real Kept integration implemented but pending official access and end-to-end verification.

### Corrections to the historical action list above

- Step 2's "Meetings → Rebuild index once" is **obsolete** for the public demo: with `PUBLIC_DEMO=true` the Rebuild button is intentionally disabled. Correct flow (now applied): set Secrets `MCP_MODE = "mock"`, `PUBLIC_DEMO = true`, `GEMINI_MODEL = "gemini-3.5-flash-lite"`, `GEMINI_EMBEDDING_MODEL = "gemini-embedding-001"` while **preserving the existing `GOOGLE_API_KEY`** → Save → wait ~1 min → **Reboot app**; the next visit auto-runs `ensure_synced` (16 synthetic meetings via stdio mock) and `ensure_indexed` (fresh compatible index).
- Step 1 (`git push origin main`) was approved and completed; `origin/main` contains the final code including the rate-limit commit `1228363`, summary-prompt commit `0b2f1e4`, and focused fallback fix `298d835`. GitHub Actions run `52773527184` passed for `298d835` (earlier run `52762763908` passed for `1228363`; `52769049094` for `0b2f1e4`).
- Step 3 (optional live eval): not run. Use a local key with `python evaluate.py`, which writes gitignored `data/evaluation_results_live.json`; report separately from offline numbers.

### Remaining issues and honest score: **8.5 / 10**

Deductions from 10: (1) full live 58-case Gemini evaluation not run — Gemini verified by contract mocks plus limited live smoke; the post-fix smoke produced validated `Mode: gemini` answers for 3 of 4 factual prompts but the timeline prompt still falls back to labelled `extractive`; (2) Real Kept integration unverified (external dependency); (3) `session_id` is browser-session isolation, not authentication, and the rate limiter is in-process only (single Cloud instance); (4) single-instance SQLite + embedded Chroma, ephemeral storage on Community Cloud; (5) offline extractive answers are verbatim quoted moments with inclusive context (MRR 0.687, meeting-level citation precision 0.411); (6) small timestamp/speaker denominators (2 and 8 eligible cases); (7) minor UX leftovers (page titles not renamed, `use_container_width` deprecation warnings). Resolved in this cycle: the plain-text summary prompt is verified post-redeploy, and validated live `Mode: gemini` chat answers were observed for 3 of 4 factual prompts.

**Verdict:** pushed, CI-passing, and deployed in public demo mode; ready for internship submission and a local or public-demo walkthrough. Full live evaluator numbers and Real Kept remain gated on a local key + quota authorization and official Kept access respectively.

---

## Deployment verification addendum (2026-12-30, after push + Reboot — pre-fix snapshot, superseded by the 2026-12-31 addendum below)

- `origin/main` synced; GitHub Actions run `52762763908` for `1228363` completed **success** (pytest + offline `evaluate.py`). Final code `298d835` later passed in run `52773527184`.
- Maintainer applied Secrets (`MCP_MODE="mock"`, `PUBLIC_DEMO=true`, `GEMINI_MODEL="gemini-3.5-flash-lite"`, `GEMINI_EMBEDDING_MODEL="gemini-embedding-001"`, existing `GOOGLE_API_KEY` preserved) and rebooted the app.
- Deployed app re-verified at https://meetmind-ai-app.streamlit.app/: **16 synthetic meetings**, **16 chunks**, index signature `{'provider': 'gemini', 'model': 'gemini-embedding-001', 'dim': 3072, 'version': '1'}`, **17 decisions / 18 action items / 16 risks**, 4 mock MCP tools discovered via stdio, `Public demo mode: True`, `Data source: MOCK_MCP`, `Kept MCP URL configured: False`, last sync `2026-12-30T14:01:07.470912+00:00 · fetched 16 · indexed 9 · failed 0`.
- Admin buttons disabled in public demo: Meetings `Synchronize meetings` + `Rebuild index`, Evaluation `Run evaluation`, Connection `Discover tools now`. Evaluation page displays committed **58/58**, `Effective provider: local-extractive`, `Verified Gemini answers: 0`.
- Pre-fix live smoke: `Generate summary` ran live Gemini (output showed a raw JSON envelope, motivating the `SUMMARY_PROMPT` fix); suggested chat questions and follow-up returned labelled `Mode: extractive` with citations; unsupported question returned `Mode: abstain`; session isolation between two chat tabs verified (4 messages each, no cross-session leak). The post-fix smoke below supersedes the chat/summary results.
- Not verified: full live 58-case Gemini evaluation (not authorized/no local key); Real Kept (no official access). Exact status sentence: Mock MCP integration verified through actual MCP communication. Real Kept integration implemented but pending official access and end-to-end verification.

See `docs/DEPLOYMENT_VERIFICATION_REPORT.md` for the full observed-value table and `docs/FINAL_SUBMISSION_CHECKLIST.md` for the submission gate.

---

## Focused Gemini fallback debugging addendum (2026-12-31, final)

**Root cause:** `rag.generate_answer` parsed the JSON response into `(answer, citations)` but dropped the structured `citations` list, relying only on inline `[n]` markers; grouped markers such as `[1, 2]` were not normalized before the strict `validate_citations` gate. Grounded live answers could therefore fail validation and fall back to labelled extractive mode. The summary cache key was also not prompt-versioned, so an old raw-JSON summary could persist after the plain-text `SUMMARY_PROMPT` fix.

**Fix (commit `298d835`):** bind valid structured JSON citation IDs as explicit inline markers before strict validation; normalize grouped markers; ignore out-of-range IDs; clarify prompt/retry wording; log safe reason codes only (never keys, questions, answers, or transcripts); version the summary cache (`summary-prompt-v2`); add regression tests. `validate_citations` was not weakened.

**Post-fix live smoke (deployed `298d835`):**
- `What is the final deployment deadline?` → **`Mode: gemini`** (1029 ms, citations 1–4, validated prose with expander evidence).
- `What tasks were assigned to Rahul?` → **`Mode: gemini`** (1839 ms, citations 1,2,4,7, expander evidence).
- Follow-up `By when will he finish the migration scripts?` → **`Mode: gemini`** (1061 ms, citations 1–7, answer states November 28, 2025).
- Timeline `How has the deployment deadline changed over time?` → **`Mode: extractive`** (1977 ms; fresh-session retry 2282 ms, citations 1–9). Exact safe reason code is in deferred maintainer-only server logs; not read by the agent.
- `Who won the 2026 FIFA World Cup?` → **`Mode: abstain`** (1304 ms, no citations).
- Post-fix `Generate Summary` on uncached M02 rendered plain text (`Discussion points`, `Decisions`, `Action items`, `Risks`, `Open questions`) with no raw JSON envelope; versioned cache ignored old cached JSON.

**Final verification:** 138 collected → 137 passed, 1 skipped, 0 failed; focused Gemini contract tests 13 passed + 1 skipped; coverage reported in `docs/TESTING_REPORT.md`; CI run `52773527184` passed for `298d835`. Remaining blockers: full live 58-case evaluation (no local key/quota authorization), timeline prompt fallback on deployed `298d835`, and Real Kept official access/end-to-end verification. Do not describe the timeline prompt as verified Gemini, and do not claim the full live evaluation.
