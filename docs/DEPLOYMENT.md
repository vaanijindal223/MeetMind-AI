# Deployment Guide — MeetMind AI (final verified revision, 2026-12-31)

> **Current state:** the final code is pushed to `origin/main` and deployed. The maintainer authorized and applied the Streamlit Secrets below (existing `GOOGLE_API_KEY` preserved) and rebooted the app. The public URL `https://meetmind-ai-app.streamlit.app/` serves the final code in **public demo mode**. Verified state and live-vs-offline evidence: `docs/DEPLOYMENT_VERIFICATION_REPORT.md`. Do not change production Secrets or reboot the app without maintainer authorization.

---

## 1. Environments at a glance

| | Local development | Streamlit Community Cloud (public demo, applied) |
|---|---|---|
| Start | `python -m streamlit run app.py` → `http://localhost:8501` | GitHub `vaanijindal223/MeetMind-AI` → share.streamlit.io (main file `app.py`) |
| Secrets / config | `.env` (copy `.env.example`) | App **Settings → Secrets** (TOML) |
| `PUBLIC_DEMO` | `false` — sync, rebuild, evaluation run, discovery enabled | `true` — admin actions disabled, synthetic data only |
| Data source | `MCP_MODE=mock` (real stdio MCP to `mock_mcp_server.py`) | `MCP_MODE="mock"` (same stdio mock; a cloud instance cannot reach a local MCP server) |
| Storage | `data/meetmind.db` + `data/chroma/` persist across restarts | **Ephemeral** — reset on reboot/redeploy; `ensure_synced` + `ensure_indexed` rebuild automatically on the next visit |
| Gemini | Optional; `GOOGLE_API_KEY` in `.env` (never committed) | Existing `GOOGLE_API_KEY` secret **preserved**; embeddings use `gemini/gemini-embedding-001`; chat answers fall back to labelled `extractive` whenever Gemini is missing/fails/does not validate |

---

## 2. Streamlit Secrets (applied 2026-12-30 with maintainer authorization)

```toml
# Preserve the EXISTING GOOGLE_API_KEY line/value exactly as it already is.
# Do NOT overwrite, regenerate, rotate, or print its value.
MCP_MODE = "mock"
PUBLIC_DEMO = true
GEMINI_MODEL = "gemini-3.5-flash-lite"
GEMINI_EMBEDDING_MODEL = "gemini-embedding-001"
```

Applied sequence:

1. **`git push origin main`** (explicit maintainer approval given). Streamlit Cloud redeploys automatically.
2. Open **Manage app → Settings → Secrets**. Add/update only the four keys above; **leave the existing `GOOGLE_API_KEY = "..."` line untouched** (the key value is never printed in logs, UI, or docs).
3. **Save → wait ~1 minute → Reboot app.**
4. Reboot wipes the ephemeral SQLite/Chroma storage. On the next page load the app runs `ensure_synced(...)` (real stdio MOCK_MCP → 16 synthetic meetings) and `ensure_indexed(...)` (builds a fresh compatible Chroma index). No manual action is needed.
5. **Do not tell anyone to click “Rebuild index”** while `PUBLIC_DEMO=true`: the Meetings page Rebuild and Synchronize buttons, the Evaluation **Run evaluation** button, and the Connection **Discover tools now** button are all intentionally disabled in public demo mode. (The Rebuild button is only for `PUBLIC_DEMO=false` local/admin use; the Monitoring empty-index alert text still mentions the Meetings page because it is shared code.)
6. Verify on the live URL (`docs/DEPLOYMENT_VERIFICATION_REPORT.md` records the observed values):
   - Sidebar: `Indexed meetings 16`; `Vector chunks 16`; `Data source: MOCK_MCP — Mock MCP server (stdio, synthetic data)`; `Generation LLM: Gemini configured (per-answer Mode caption shows gemini vs extractive fallback)`; `Index embeddings: gemini/gemini-embedding-001`; `Public demo mode: synthetic data only; admin sync/eval actions disabled.`
   - Ask a suggested question (e.g. the final deployment deadline). The caption under the answer shows `Mode: gemini · … ms · retrieval retry: …` **only** when a validated Gemini answer was returned; `Mode: extractive` means the labelled offline extractive fallback answered. Never claim live Gemini chat from the sidebar alone — the per-answer caption is authoritative. (Observed post-fix on `298d835`: `What is the final deployment deadline?` → `Mode: gemini` (1029 ms, citations 1–4); `What tasks were assigned to Rahul?` → `Mode: gemini` (1839 ms, 1,2,4,7); follow-up `By when will he finish the migration scripts?` → `Mode: gemini` (1061 ms, 1–7); timeline `How has the deployment deadline changed over time?` → still `Mode: extractive` (1977 ms; fresh-session retry 2282 ms, 1–9); `Who won the 2026 FIFA World Cup?` → `Mode: abstain` (1304 ms, no citations). Deployed `Generate summary` on uncached M02 rendered plain text with no raw JSON envelope.)
   - Evaluation page shows the committed offline snapshot (`58/58`, `Effective provider: local-extractive`, `Verified Gemini answers: 0`) with **Run evaluation** disabled.
   - Connection page shows `Kept MCP URL configured: False · Transport: http (default)`, `Public demo mode: True`, 4 tools discovered from the local mock server, and `Index signature: {'provider': 'gemini', 'model': 'gemini-embedding-001', 'dim': 3072, 'version': '1'} · chunks: 16 · store: chroma`.
   - Overview / Insights show **17 decisions, 18 action items, 16 risks** for the 16 synthetic meetings.
7. Optional live evaluation with a **local** key and explicit quota authorization (kept separate from offline numbers): `python evaluate.py` writes gitignored `data/evaluation_results_live.json`; report it separately. Remote secrets remain untouched. This was **not** run (no local key; not authorized).

---

## 3. Historical live state (v1 cloud verification, `43f6c75` era — NOT the final code)

Recorded earlier and kept for context only; it does **not** verify the current working tree:

- Cloud build cloned the repo and installed dependencies (Python 3.14 environment on Streamlit Cloud; ChromaDB persistence not guaranteed there).
- Auto-sync fetched 16 mock meetings and indexed 16 chunks; `gemini-embedding-001:batchEmbedContents 200 OK` was observed in cloud logs.
- Generation initially returned 404 because `gemini-2.5-flash` was retired for new users; the default was changed to `gemini-3.5-flash-lite` (historical commit `43f6c75`), after which the v1 app answered in **Mode: gemini** with citations.
- `GET https://meetmind-ai-app.streamlit.app/` returned HTTP 200.

The v1 code had 4 pages, 24 questions, 13/24 offline, and lacked the `PUBLIC_DEMO` lockdowns, session ownership, moment-citation validation and v2 schema described in this repository. Do not cite those cloud observations as verification of the final build.

---

## 4. Local install, run, test, evaluate (exact commands)

```powershell
# from MeetMind-AI\   (Windows PowerShell)
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env                 # optional: set GOOGLE_API_KEY, keep MCP_MODE=mock, PUBLIC_DEMO=false
.\.venv\Scripts\python.exe -m streamlit run app.py     # http://localhost:8501
```

```bash
# tests (Linux/macOS or CI)
python -m pytest tests -v              # 138 collected → 137 passed, 1 skipped (opt-in live smoke)
python -m pytest tests --cov=rag --cov=database --cov=mcp_client --cov=insights --cov=utils --cov=llm --cov=evaluate --cov=config --cov-report=term-missing
```

Windows notes for this sandbox: run tests synchronously with `-o addopts=` (a parent directory `pyproject.toml` adds `-q`), launch Streamlit via `python -m streamlit run app.py` (the `.exe` shim can be blocked by Application Control), and expect a coverage warning that the pure-Python tracer is used.

**Fresh-install verification:** a clean virtual environment created from `requirements.txt` (7 pins: `streamlit==1.69.0`, `google-genai==3.12.0`, `chromadb==1.5.9`, `mcp==2.4.1`, `python-dotenv==1.2.5`, `pytest==9.2.0`, `pytest-cov==7.1.0`) installed cleanly, `pip check` reported no broken requirements, and a 65-test subset passed.

**Remote CI:** `.github/workflows/tests.yml` (Ubuntu, Python 3.11, `MCP_MODE: mock`, `python -m pytest tests -v`, `python evaluate.py`) ran and passed on final code commit `298d835` (run `52773527184`; completed 2026-12-30T14:49:10Z). Earlier runs passed for `1228363` (`52762763908`) and `0b2f1e4` (`52769049094`). A docs-only follow-up commit's run is checked after push. A local fresh-checkout simulation had already matched the CI steps (58/58 offline, 11/11 AppTest).

### Evaluation snapshots and overwrite caution

- `python evaluate.py` (all offline): rewrites `data/evaluation_results.json` with the same deterministic 58/58 snapshot (committed).
- To inspect a fresh run **without overwriting the committed snapshot**, pass `--out`, e.g. `python evaluate.py --out $env:TEMP\final_offline_eval.json` (and optionally point `DATABASE_PATH` / `CHROMA_PATH` at a temp directory so the repo database/vector store are not touched).
- Any run that actually verifies Gemini answers writes gitignored `data/evaluation_results_live.json` instead of the offline snapshot.
- **Never click “Run evaluation”** in a local `PUBLIC_DEMO=false` session unless you intend to overwrite `data/evaluation_results.json` — the button passes the committed snapshot path explicitly. In `PUBLIC_DEMO=true` it is disabled.
- `pytest tests/test_citation_robustness.py` rewrites `data/citation_test_results.json` deterministically (byte-identical when timestamps are absent).

---

## 5. Docker (optional local container)

`Dockerfile` facts (verified against the file):

- `FROM python:3.11-slim`; `WORKDIR /app`; installs `requirements.txt` with `--no-cache-dir`; `COPY . .`.
- `EXPOSE 8501`.
- `HEALTHCHECK CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8501/healthz')" || exit 1`.
- `CMD ["streamlit", "run", "app.py", "--server.port=8501", "--server.address=0.0.0.0", "--server.headless=true"]`.

```bash
docker build -t meetmind-ai .
docker run -p 8501:8501 --env-file .env meetmind-ai
```

Streamlit Community Cloud **ignores** the Dockerfile (it runs `app.py` directly); the Dockerfile is for reproducible local/container runs. `GET /healthz` returned 200 on a local boot. A full Docker build was not executed in this sandbox.

---

## 6. Rollback

1. Identify the last good commit (`git log --oneline`). Prefer `git revert <bad-sha>` on `main` and push normally after approval; a hard reset + force-push is destructive and must only be done with explicit maintainer approval.
2. Streamlit Cloud redeploys `main` automatically. If the previous commit is also bad, disable the app in share.streamlit.io settings while fixing.
3. Data: delete `data/meetmind.db` + `data/chroma/` locally (or reboot the cloud app) to force a clean re-sync/re-index. Cloud conversations and logs are lost on reboot/redeploy by design (ephemeral storage).

---

## 7. Known deployment limitations

- Public deployment is synthetic-data only and has **no authentication**; session-scoped conversations are demo isolation, not login. Do not point a public instance at real meeting data.
- SQLite + embedded ChromaDB are single-instance and ephemeral on Community Cloud; Monitoring aggregates the latest 500 query logs instance-wide.
- The live-action rate limiter (`utils.check_rate_limit`) is **in-process only** — it protects one Streamlit process (12 chat/min per session, 30/min app-wide; 3 summaries/min per session, 12/min app-wide) and is **not distributed** across multiple replicas. Offline extractive mode is unaffected.
- A locally-running stdio MCP server is unreachable from the cloud; `PUBLIC_DEMO=true` coerces `REAL_KEPT` to `MOCK_MCP`, and REAL_KEPT needs a publicly reachable Kept endpoint plus official credentials (pending external verification).
- Meeting text sent to Gemini leaves the machine — only process meetings you are permitted to share with Google.
- On the final deployed code (`298d835`), Gemini embeddings, plain-text live `Generate summary`, and validated `Mode: gemini` chat answers for 3 of 4 factual smoke prompts are observed; the timeline prompt still falls back to labelled `extractive` under strict citation validation (exact safe reason code is in maintainer-only server logs). No full live 58-case evaluation has been run.
- No Secret change, reboot, or deployment modification is authorized without the maintainer's explicit approval.
