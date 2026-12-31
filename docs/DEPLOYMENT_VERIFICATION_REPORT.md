# Deployment Verification Report — MeetMind AI (2026-12-31)

**Scope:** what was actually observed on the deployed Streamlit Community Cloud app
at **https://meetmind-ai-app.streamlit.app/** after the maintainer authorized pushes,
applied the Streamlit Secrets, and clicked **Reboot app**. The initial deployment was
verified on 2026-12-30; the final focused Gemini-fallback debugging cycle and its
controlled live smoke were completed on the deployed `298d835` code on 2026-12-31.
Nothing in this file is inferred from local tests, and nothing here is a full live
58-case Gemini evaluation.

**Authorization trail:** the maintainer explicitly approved pushing `origin/main`,
updating production Secrets, and rerunning the controlled post-fix smoke test. The
agent pushed code/docs, wrote documentation, and **never** read, printed, or edited
any Secret value (`GOOGLE_API_KEY` was preserved by the maintainer). The maintainer
saved Secrets and rebooted the app; production logs remain maintainer-only and were
not read by the agent.

**Status sentence (verbatim, required):**
Mock MCP integration verified through actual MCP communication. Real Kept integration implemented but pending official access and end-to-end verification.

---

## 1. Applied production configuration (maintainer action)

Streamlit Cloud -> app Settings -> Secrets (TOML):

```toml
# existing GOOGLE_API_KEY line/value preserved by the maintainer (never printed)
MCP_MODE = "mock"
PUBLIC_DEMO = true
GEMINI_MODEL = "gemini-3.5-flash-lite"
GEMINI_EMBEDDING_MODEL = "gemini-embedding-001"
```

Then **Save -> wait -> Reboot app**. Reboot wipes the ephemeral SQLite/Chroma
storage; the first page load auto-synced 16 synthetic meetings through the local
stdio mock MCP server (`ensure_synced`) and built a fresh index (`ensure_indexed`)
without any manual button click.

---

## 2. Observed deployed state (per screen)

### 2.1 Sidebar / AI Chat root

| Element | Observed value |
|---|---|
| `Indexed meetings` | `16` |
| `Vector chunks` | `16` |
| `Data source` | `MOCK_MCP` — Mock MCP server (stdio, synthetic data) |
| `Generation LLM` | Gemini configured (per-answer Mode caption shows gemini vs extractive fallback) |
| `Index embeddings` | `gemini/gemini-embedding-001` |
| Public-demo notice | `Public demo mode: synthetic data only; admin sync/eval actions disabled.` |
| Last sync (post-fix wake + reload) | `2026-12-31T10:28:21.345685+00:00 · fetched 16 · indexed 16 · failed 0` |

Note: the initial 2026-12-30 boot showed `fetched 16 · indexed 9 · failed 0`;
`indexed` in `sync_logs` is the **changed-meeting count** (`len(changed)`), not the
chunk count (16 chunks are present, shown by `Vector chunks 16`). After the wake and
reload on 2026-12-31 the fresh instance fetched and indexed all 16.

### 2.2 Connection page

| Field | Observed value |
|---|---|
| `Selected data source` | `MOCK_MCP` |
| Connected | `True` |
| Meetings available / indexed | `16` / `16` |
| `Gemini API key configured` | `True (value never shown)` |
| Generation model | `gemini-3.5-flash-lite` |
| Embedding model | `gemini-embedding-001` |
| Active Gemini client | initialised |
| `Kept MCP URL configured` | `False` · transport `http` (default) |
| `Public demo mode` | `True` |
| `Index signature` | `{'provider': 'gemini', 'model': 'gemini-embedding-001', 'dim': 3072, 'version': '1'}` |
| Chunks / store | `16` / `chroma` |
| MCP tool discovery | **4** tools discovered from the local mock server (stdio) |
| `Discover tools now` | disabled |

### 2.3 Overview page

| Card | Observed value |
|---|---|
| Meetings | `16` |
| Indexed | `16` |
| Decisions | `17` |
| Action items | `18` |
| Risks | `16` |

Public-demo synthetic-only caption shown.

### 2.4 Meetings page

- 16 meetings in database, **16 indexed**, **0 failed**, **16 vector chunks**.
- All 16 synthetic meetings listed with `index: indexed`.
- `Synchronize meetings` — **disabled**.
- `Rebuild index` — **disabled** (manual rebuild is intentionally unavailable under
  `PUBLIC_DEMO=true`; recovery is automatic via `ensure_indexed` or Reboot).

### 2.5 Insights page

- Counts: **17 decisions / 18 action items / 16 risks**.
- Decision history and auto-detected conflict pairs render from stored records.
- Action-items CSV download available.
- `Generate summary` remains **enabled** (user-clicked, single-meeting synthetic
  data). On the deployed app it calls Gemini live when not cached — see Section 6.

### 2.6 Evaluation page

- Displays the **committed offline snapshot** `data/evaluation_results.json`:
  **58/58** passed (dev 29/29, heldout 29/29), original-24 subset **24/24** passed.
- `Effective provider: local-extractive`; `Verified Gemini answers: 0`.
- Timestamp accuracy 100%, speaker accuracy 100%, abstention accuracy 100%,
  incorrect refusal 0%, avg ~27 ms / p95 ~49 ms.
- `Run evaluation` — **disabled** (`Public demo mode: interactive evaluation runs
  are disabled (quota/cost protection). Showing the committed offline evaluation
  snapshot below.`).

This page proves the deployed app serves the committed offline snapshot; it is
**not** a live Gemini evaluation.

### 2.7 Monitoring page

- `Public demo mode: True`; sync history and metrics rendered from the ephemeral
  SQLite logs created since the reboot.

---

## 3. Focused Gemini chat-fallback investigation and fix

### 3.1 Root cause

The generation key, model label, and request path were active: on the same deployed
instance, Gemini embeddings were live (`gemini/gemini-embedding-001`, dim 3072) and
live Insights summaries returned (see Section 6). The failure was therefore not
"no key" or "auth unavailable".

The primary code cause was in `rag.generate_answer`:

1. `_parse_gemini_json` parsed the model's JSON response into `(answer, citations)`,
   but `generate_answer` discarded the structured `citations` list and relied only on
   inline `[n]` markers in `answer`.
2. Live model output can put cited IDs in JSON `citations` without inline markers, or
   can group markers like `[1, 2]`.
3. `validate_citations` (strict and unchanged) requires inline markers bound to each
   claim. It therefore rejected otherwise grounded JSON answers; the one constrained
   retry did not fix the parsing gap, and the answer fell back to labelled
   `Mode: extractive`.

A secondary bug affected only summaries: the Insights summary cache key was not
prompt-versioned, so a raw-JSON summary produced before the plain-text
`SUMMARY_PROMPT` fix could remain cached after redeploy.

### 3.2 Smallest maintainable fix (commit `298d835`)

- `rag.py`: propagate valid structured JSON citation IDs to uncited sentences as
  explicit inline markers **before** strict validation; normalize grouped markers
  such as `[1, 2]` to `[1][2]`; ignore out-of-range IDs; clarify the retry prompt.
- `llm.py`: clarify in `SYSTEM_PROMPT` that inline `[n]` markers and the JSON
  `citations` list are both required.
- `rag.py` / `llm.py` safe diagnostics: log reason codes only, such as
  `generation_failed:<category>`, `invalid_json_shape`, `empty_answer`,
  `missing_citations`, `citations_out_of_range`, `citation_validation_failed`,
  `model_no_answer`, `model_safe_refusal`, and accepted-mode counts. Logs never
  contain the API key, question text, answer text, transcript, or secrets.
- `insights.py` / `pages/2_Insights.py`: `SUMMARY_CACHE_VERSION = "summary-prompt-v2"`
  and `summary_cache_key()` so old raw-JSON cached summaries are not reused.
- Regression tests: `test_13_structured_json_citations_grouped_markers_and_safe_diagnostics`
  in `tests/test_gemini_contract.py` (structured-only citations accepted, grouped
  markers normalized, fabricated claims still rejected, out-of-range IDs rejected,
  logs contain no key/question/answer) and
  `test_summary_cache_key_is_prompt_versioned` in `tests/test_insights_dynamic.py`.

**Guardrail unchanged:** `validate_citations` was not weakened or bypassed. A
`Mode: gemini` answer still requires strict citation validation; fabricated sentences
and out-of-range IDs still fall back. If a live prompt still fails strict validation,
it remains honestly labelled `extractive`.

---

## 4. Model support verification (official Google documentation)

| Setting in Secrets | Official status checked | Notes |
|---|---|---|
| `GEMINI_MODEL = "gemini-3.5-flash-lite"` | Stable / GA Gemini model supporting structured output (JSON) | Matches `SYSTEM_PROMPT` JSON mode and the plain-text summary call (`json_mode=False`) |
| `GEMINI_EMBEDDING_MODEL = "gemini-embedding-001"` | Stable text embedding model | 2048-token input limit; flexible output dimensions 128–3072. The app requests and stores **3072**-dim vectors (index signature dim 3072; 16 chunks in Chroma) |

---

## 5. Post-fix controlled live smoke on the deployed app (2026-12-31)

After the app was awakened and reloaded, the sidebar showed `Indexed meetings 16`,
`Vector chunks 16`, `Index embeddings: gemini/gemini-embedding-001`, and Gemini
configured. The following prompts were run in the deployed AI Chat; the per-answer
`Mode:` caption is authoritative.

| # | Prompt | Actual mode (caption) | Time | Citations shown | Observed result |
|---|---|---|---|---|---|
| 1 | `What is the final deployment deadline?` | **`Mode: gemini`** | `1029 ms` | Source 1–4 | Validated Gemini prose: final deadline December 30 `[1][4]`; previously revised December 20 -> December 25 `[2]`, then December 25 -> December 30 because release-train slots were unavailable and after client approval `[3]`. |
| 2 | `How has the deployment deadline changed over time?` | **`Mode: extractive`** | `1977 ms` (fresh-session retry `2282 ms`) | Source 1–9 | Still falls back to labelled extractive chronological cited moments. The caption does not expose the reason code; the new safe reason code is in deployed server logs (maintainer-only, not read by the agent). |
| 3 | `What tasks were assigned to Rahul?` | **`Mode: gemini`** | `1839 ms` | Source 1, 2, 4, 7 | Validated Gemini prose lists authentication/customer APIs (Nov 27) `[1]`, migration scripts on staging (Nov 28) `[4]`, duplicate ticket-search defect (Dec 12) `[7]`, and responsibility for production deployment scripts and rollback `[2]`. |
| 4 | Follow-up `By when will he finish the migration scripts?` | **`Mode: gemini`** | `1061 ms` | Source 1–7 | Resolved against the preceding Rahul conversation; validated answer states he will finish writing/testing the migration scripts **by November 28, 2025** `[1]` and lists his assigned tasks with citations. |
| 5 | `Who won the 2026 FIFA World Cup?` | **`Mode: abstain`** | `1304 ms` | None | Standard refusal `I couldn't find sufficient information in the available meetings to answer this question reliably.` No citations. |

Additional observations:

- The pre-fix controlled smoke on the old deployed code showed `Mode: extractive`
  for prompts 1, 2, and 3 (and `Mode: gemini` only for the follow-up). On the post-fix
  code, prompts 1 and 3 and the follow-up return `Mode: gemini`.
- **Citation verification:** for the `Mode: gemini` answers, source expanders opened
  in the browser showed `Speaker`, `Timestamp`, `Evidence`, `Additional cited
  moments`, and `Linked structured records`, matching the answer's inline `[n]`
  markers. Example: Source `[1]` for the deadline answer showed Sarah Chen (Project
  Manager), timestamp `12:30`, and the exact "final deployment deadline is confirmed
  for December 30" quote plus linked decision/action records. Citation creation still
  passes `validate_citations(..., context=context)`.
- The timeline prompt remains a **known blocker**: it is still labelled
  `Mode: extractive`, not `gemini`. Strict citation validation was not relaxed.
- `Mode:` captions are rendered only for the current answer; older chat messages do
  not retain the caption in `st.session_state.messages` (stored fields are
  role/content/citations), so the observed modes above were read at answer time.

---

## 6. Deployed `Generate Summary` verification after the plain-text prompt fix

- **Pre-fix (2026-12-30):** the cached summary for M01 displayed a raw JSON envelope;
  uncached live summaries for M15 and M02 also returned the raw JSON envelope,
  confirming the deployed code was still using the JSON-oriented chat prompt.
- **Post-fix (deployed `298d835`, 2026-12-31):** `Generate Summary` was rechecked in
  the browser on the **uncached** meeting `Requirement Gathering (M02)`. It rendered
  plain-text Markdown sections:
  **Discussion points**, **Decisions**, **Action items**, **Risks**, **Open questions**.
  No `{"answer": ...}` / JSON envelope appeared.
- The versioned summary cache key (`summary-prompt-v2`) ignored old cached raw-JSON
  output, and new summaries are stored under the versioned key.

**Status:** verified live on the deployed post-fix app.

---

## 7. Git, CI, and code provenance

| Item | Value |
|---|---|
| Repo / branch | `https://github.com/vaanijindal223/MeetMind-AI.git`, `main` |
| Key commits | `c2c14cf` -> `a1b71ca` -> `961c9fe` -> `bf628bd` -> `1228363` (rate limiting) -> `0b2f1e4` (plain-text `SUMMARY_PROMPT`) -> **`298d835`** (structured JSON citations, grouped markers, safe diagnostics, versioned summary cache) |
| CI workflow | `.github/workflows/tests.yml` — `ubuntu-latest`, Python 3.11, `MCP_MODE: mock`, `python -m pytest tests -v`, `python evaluate.py` (no API key, no paid calls) |
| Verified CI run for final code | GitHub Actions run **`52773527184`** for commit **`298d835`**: **completed / success** (pytest + offline `evaluate.py`, created `2026-12-30T14:47:37Z`, completed `2026-12-30T14:49:10Z`) |
| Earlier verified run | Run `52769049094` for `0b2f1e4`: completed / success |
| Documentation refresh | A docs-only commit follows `298d835`; code is unchanged from `298d835` and the docs commit is verified post-push through the GitHub API |

---

## 8. Offline vs live vs mocked — what each number means

| Evidence | What it proves | What it does **not** prove |
|---|---|---|
| Offline evaluation `58/58` (committed `data/evaluation_results.json`) | Deterministic local-extractive pipeline on 58 cases; `local-extractive` embeddings; 0 Gemini calls (`llm_stats` zero) | Live Gemini answer quality |
| 137 passing pytest tests (+1 skipped opt-in live smoke) | Code behaviour, including 13 **mocked** Gemini contract tests (`FakeGeminiClient`, zero network) | Live model quality or availability |
| 4 live-action rate-limit tests (in the 137) | Per-session/global limits, denial without quota/log consumption, AppTest chat + summary caps | Distributed/multi-replica limiting (it is in-process only) |
| Post-fix deployed live smoke (this report) | Deployed `298d835` serves `Mode: gemini` with valid citations for 3 of 4 factual test prompts; timeline still falls back; unanswerable prompt abstains; live summary renders plain text | A full live 58-case score; a timeline Gemini answer; Real Kept connectivity |
| Mock MCP over stdio | Real MCP protocol communication (discovery, tool calls, 4 tools, 16 synthetic meetings) locally and on the deployed app | Real Kept MCP compatibility (pending official access) |

---

## 9. Security & quota-protection observations

- Public-demo lockdowns observed live: `Synchronize meetings`, `Rebuild index`,
  `Run evaluation`, `Discover tools now` are all disabled; `Kept MCP URL configured:
  False`; `Public demo mode: True`; no secret value is rendered anywhere (booleans
  and model labels only).
- Safe diagnostics log reason codes/counts only; never keys, questions, answers, or
  transcripts. The new tests assert the key, question, answer, and fabricated-detail
  text are absent from captured logs.
- Live-action rate limiting (active only when `is_live()`):
  - chat: **12/min per session + 30/min app-wide**;
  - Insights summary: **3/min per session + 12/min app-wide**;
  - denied requests do not consume quota, persist a message, or write a query log;
  - thread-safe in-process sliding window (`utils.check_rate_limit`).
- **Caveats:** the limiter is **in-process only** — it protects the single Streamlit
  Cloud process, resets on restart/reboot, and is not shared across multiple
  replicas. Session keys are browser session ids, not authentication. Offline
  extractive mode is unaffected.
- Full report: `docs/DEPLOYMENT.md`.

---

## 10. Automation and coverage after the fix

- Full local suite: **138 collected -> 137 passed, 1 skipped, 0 failed** (skip is the
  opt-in live Gemini smoke test requiring `GOOGLE_API_KEY` +
  `MEETMIND_RUN_LIVE_TESTS=1`).
- Focused `tests/test_gemini_contract.py`: **13 passed, 1 skipped**.
- Coverage (8 core modules): **88% total**, **2161 statements / 267 missed / 1894
  covered**. Per module: `rag.py` 1204/137 = 89%, `database.py` 198/12 = 94%,
  `evaluate.py` 154/15 = 90%, `insights.py` 83/4 = 95%, `llm.py` 108/11 = 90%,
  `mcp_client.py` 244/68 = 72%, `utils.py` 128/10 = 92%, `config.py` 42/10 = 76%.
- `data/evaluation_questions.json`, `data/evaluation_questions_v2.json`,
  `data/evaluation_results.json`, `data/citation_test_results.json`, and
  `docs/Interview_Theory.docx` remain unchanged vs `HEAD`.

---

## 11. Not verified / remaining blockers

1. **Full live 58-case Gemini evaluation** — not run (no local `GOOGLE_API_KEY`;
   quota run not authorized). `data/evaluation_results.json` remains the offline
   snapshot; no `data/evaluation_results_live.json` exists.
2. **Timeline prompt still falls back** — `How has the deployment deadline changed
   over time?` returns `Mode: extractive` on the deployed post-fix code. The exact
   safe reason code is in deployed server logs, which are maintainer-only and were
   not accessed; the agent does not claim which reason was logged.
3. **Real Kept** — no official access/endpoint/credentials/schema; implemented but
   unverified end-to-end. Mock MCP integration verified through actual MCP communication. Real Kept integration implemented but pending official access and end-to-end verification.
4. **Streamlit Cloud Secrets/reboot/logs** remain maintainer-only. No further code
   development is planned after this focused task.

---

## 12. Honest assessment

Score rationale remains **8.5/10** with the deductions recorded in
`docs/CTO_AUDIT.md`: no full live 58-case Gemini run; one of four factual live chat
prompts (timeline) still falls back to extractive; Real Kept unverified; session
isolation and rate limiting are not authentication and the limiter is single-process
only; single-instance ephemeral SQLite/Chroma; extractive answers are verbatim
citations (MRR 0.687, citation precision 0.411); small timestamp/speaker
denominators; minor UX leftovers. The focused debugging task did, however, produce
validated live `Mode: gemini` chat answers with supporting citations for the
deadline, Rahul-tasks, and follow-up prompts, and verified plain-text summary
rendering on the deployed app.
