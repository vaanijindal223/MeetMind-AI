# Deployment Verification Report — MeetMind AI (2026-12-30)

**Scope:** what was actually observed on the deployed Streamlit Community Cloud app
at **https://meetmind-ai-app.streamlit.app/** after the maintainer authorized the
push, applied the Streamlit Secrets, and clicked **Reboot app**. Every value below
was read from the live rendered page or the live app logs in a browser session on
2026-12-30 (last sync timestamp on the deployed instance:
`2026-12-30T14:01:07.470912+00:00`). Nothing in this file is inferred from local
tests; nothing below is a full live 58-case Gemini evaluation.

**Authorization trail:** the maintainer explicitly approved pushing `origin/main`
and updating production Secrets. The agent pushed commits, wrote documentation, and
**never** read, printed, or edited any Secret value (`GOOGLE_API_KEY` was preserved
by the maintainer). The maintainer saved the Secrets and rebooted the app.

**Status sentence (verbatim, required):**
Mock MCP integration verified through actual MCP communication. Real Kept integration implemented but pending official access and end-to-end verification.

---

## 1. Applied production configuration (maintainer action)

Streamlit Cloud → app Settings → Secrets (TOML):

```toml
# existing GOOGLE_API_KEY line/value preserved by the maintainer (never printed)
MCP_MODE = "mock"
PUBLIC_DEMO = true
GEMINI_MODEL = "gemini-3.5-flash-lite"
GEMINI_EMBEDDING_MODEL = "gemini-embedding-001"
```

Then **Save → wait → Reboot app**. Reboot wipes the ephemeral SQLite/Chroma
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
| Last sync | `2026-12-30T14:01:07.470912+00:00 · fetched 16 · indexed 9 · failed 0` |

Note: `indexed 9` in `sync_logs` is the **changed-meeting count** (`len(changed)`),
not the chunk count (16 chunks are present, shown by `Vector chunks 16`).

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
  data). On the deployed app it called Gemini live — see §3.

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

## 3. Live cloud smoke (not a substitute for the full live evaluation)

### 3.1 Insights → `Generate summary` — live Gemini generation observed

- The button invoked Gemini with the live key and returned a Gemini-generated
  summary.
- **Pre-fix observation:** the output appeared as a raw JSON-formatted envelope
  (the chat `SYSTEM_PROMPT` requests `Return JSON: {"answer": ..., "citations": [...]}`
  and was being reused for summaries).
- **Fix (committed and pushed):** `llm.py` now has a dedicated plain-text
  `SUMMARY_PROMPT` ("Return plain text (Markdown bullets are fine), NOT JSON, ...")
  used by `summarize_meeting(..., json_mode=False)`.
  `tests/test_gemini_contract.py` asserts `NOT JSON` is present in the summary
  prompt and `Return JSON` is absent (all 135 tests pass locally; CI passed).
- **Not yet re-checked in the browser:** a post-redeploy browser re-check that the
  deployed summary now renders plain text (not a JSON envelope) was not performed
  before this report. The fix is code- and test-verified only.

### 3.2 AI Chat suggested questions — labelled extractive / abstain observed

| Prompt type | Observed answer caption / behaviour |
|---|---|
| `What is the final deployment deadline?` | `Mode: extractive` with citations |
| `How has the deployment deadline changed?` (timeline) | `Mode: extractive` with citations |
| Follow-up `Why was it moved to December 30?` | resolved context and returned `Mode: extractive` with citations |
| `Who won the 2026 FIFA World Cup?` (unsupported) | `Mode: abstain` with the fixed abstention sentence and no citations |

- **No validated live `Mode: gemini` chat answer was observed** on the deployed
  final code. The live key and Gemini client were active (embeddings + summary
  proved that), so the tested chat prompts fell back to the labelled deterministic
  extractive answerer after strict citation validation. Live Gemini **chat quality
  is therefore unverified** until a validated `Mode: gemini` answer or a full live
  evaluation is observed. Do not claim live Gemini chat from the sidebar alone —
  the per-answer `Mode:` caption is authoritative.

### 3.3 Cross-tab session isolation

- Two independent chat tabs were exercised: each kept **4 messages** in its own
  conversation; neither tab showed the other tab's messages (no cross-session leak
  observed in the UI). This is browser-session isolation, **not authentication**.

---

## 4. Model support verification (official Google documentation)

| Setting in Secrets | Official status checked | Notes |
|---|---|---|
| `GEMINI_MODEL = "gemini-3.5-flash-lite"` | Stable / GA Gemini model supporting structured output (JSON) | Matches `SYSTEM_PROMPT` JSON mode and the plain-text summary call (`json_mode=False`) |
| `GEMINI_EMBEDDING_MODEL = "gemini-embedding-001"` | Stable text embedding model | 2048-token input limit; flexible output dimensions 128–3072. The app requests and stores **3072**-dim vectors (index signature dim 3072; 16 chunks in Chroma) |

---

## 5. Git, CI, and code provenance

| Item | Value |
|---|---|
| Repo / branch | `https://github.com/vaanijindal223/MeetMind-AI.git`, `main` |
| Commits pushed (maintainer-approved) | `c2c14cf` → `a1b71ca` → `961c9fe` → `bf628bd` → `1228363` (security: rate limit live Gemini chat and summary actions) → `0b2f1e4` (plain-text `SUMMARY_PROMPT` fix + refreshed documentation) |
| CI workflow | `.github/workflows/tests.yml` — `ubuntu-latest`, Python 3.11, `MCP_MODE: mock`, `python -m pytest tests -v`, `python evaluate.py` (no API key, no paid calls) |
| Verified CI run | GitHub Actions run **`52762763908`** for commit `1228363`: **completed / success** |
| Final commit CI | GitHub Actions run **`52769049094`** for commit `0b2f1e4` (final code + refreshed docs): **completed / success** (pytest + offline `evaluate.py`, created `2026-12-30T14:22:21Z`, completed `2026-12-30T14:23:43Z`). A docs-only follow-up commit records this result; its own run is verified post-push |

---

## 6. Offline vs live vs mocked — what each number means

| Evidence | What it proves | What it does **not** prove |
|---|---|---|
| Offline evaluation `58/58` (committed `data/evaluation_results.json`) | Deterministic local-extractive pipeline on 58 cases; `local-extractive` embeddings; 0 Gemini calls (`llm_stats` zero) | Live Gemini answer quality |
| 135 passing pytest tests (+1 skipped opt-in live smoke) | Code behaviour, including 12 **mocked** Gemini contract tests (`FakeGeminiClient`, zero network) | Live model quality or availability |
| 4 live-action rate-limit tests (in the 135) | Per-session/global limits, denial without quota/log consumption, AppTest chat + summary caps | Distributed/multi-replica limiting (it is in-process only) |
| Deployed live smoke (this report) | Final code is deployed and serving in public demo mode; Gemini embeddings work live (dim 3072); live summary generation works; unsupported question abstains; suggested chat prompts return labelled extractive with citations | A full live 58-case score; a validated live `Mode: gemini` chat answer; Real Kept connectivity |
| Mock MCP over stdio | Real MCP protocol communication (discovery, tool calls, 4 tools, 16 synthetic meetings) locally and on the deployed app | Real Kept MCP compatibility (pending official access) |

---

## 7. Security & quota-protection observations

- Public-demo lockdowns observed live: `Synchronize meetings`, `Rebuild index`,
  `Run evaluation`, `Discover tools now` are all disabled; `Kept MCP URL configured:
  False`; `Public demo mode: True`; no secret value is rendered anywhere (booleans
  and model labels only).
- Live-action rate limiting (added in `1228363`, active only when `is_live()`):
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

## 8. Not verified / remaining blockers

1. **Full live 58-case Gemini evaluation** — not run (no local `GOOGLE_API_KEY`;
   quota run not authorized). `data/evaluation_results.json` remains the offline
   snapshot; no `data/evaluation_results_live.json` exists.
2. **Validated live `Mode: gemini` chat answer** — not observed; tested deployed
   prompts fell back to labelled `extractive`/`abstain`.
3. **Post-redeploy plain-text summary** — `SUMMARY_PROMPT` fix is committed, pushed,
   and CI-verified; a browser re-check of the deployed summary text after redeploy
   was not performed.
4. **Real Kept** — no official access/endpoint/credentials/schema; implemented but
   unverified end-to-end. Mock MCP integration verified through actual MCP communication. Real Kept integration implemented but pending official access and end-to-end verification.

---

## 9. Honest assessment

Score rationale remains **8.5/10** with the deductions recorded in
`docs/CTO_AUDIT.md` (updated for this deployment): no full live 58-case Gemini run
and no validated live `Mode: gemini` chat answer; Real Kept unverified; session
isolation and rate limiting are not authentication and the limiter is single-process
only; single-instance ephemeral SQLite/Chroma; extractive answers are verbatim
citations (MRR 0.687, citation precision 0.411); small timestamp/speaker
denominators; minor UX leftovers; live smoke exposed the raw-JSON summary envelope
(fixed in code) and the need for quota protection (added and tested).
