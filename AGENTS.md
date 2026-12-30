# AGENTS.md — MeetMind AI development notes

## Status: V2 REVIEW COMPLETE (local, uncommitted-push pending maintainer approval)

Senior-review cycle implemented Phases 1–14 locally. Do **not** push/deploy or
touch production secrets without explicit maintainer authorization (see
`docs/DEPLOYMENT.md`). Live site still runs v1 code until a push is authorized:
https://meetmind-ai-app.streamlit.app/

- Tests: `.\.venv\Scripts\python.exe -m pytest tests -q` → **70 passed**; core coverage ≈82%
- Evaluation v2 (offline): 47/58 · retrieval hit 0.959 · citation/timestamp/speaker 1.000 · correctness 0.756; original-24 subset **20/24** (baseline 13/24)
- Clean-install verified in a fresh venv; CI added (`.github/workflows/tests.yml`)

## Current architecture

- `app.py` + `pages/` (0 Overview, 1 Meetings, 2 Insights, 3 Evaluation, 4 Monitoring, 5 Connection)
- `rag.py` — segment-aware chunking (hard size bound), hybrid semantic+BM25 retrieval, evidence metrics + retry re-verification, strict moment-level citations, guardrails, embedding-signature compatibility, cosine Chroma collection
- `insights.py` — dynamic DB-only insights (decisions/actions/risks/conflicts); heuristic fallback for unstructured sources
- `mcp_client.py` — modes: MOCK_MCP (real stdio MCP ✅), REAL_KEPT (discovery-based, pending verification), LOCAL_JSON (offline fallback)
- `database.py` — SQLite v2: segments/structured tables, sync/query/eval logs, index metadata, session-scoped conversations, migrations
- `llm.py` — Gemini primary (`gemini-3.5-flash-lite` default; 2.5-flash retired), labelled local fallback

## Resume / next steps

1. Maintainer: review diff, then `git push` → Streamlit Cloud auto-redeploys; set `PUBLIC_DEMO=true` in Secrets for the public instance.
2. Optional live eval: `python evaluate.py` with `GOOGLE_API_KEY` set locally (quota-consuming; keep separate from offline numbers).
3. Real Kept: fill `MCP_MODE=real` + Kept values from official docs only; verify via Connection page discovery + a sync.
4. Known v1-era sandbox quirk may still apply: launch Streamlit via `python -m streamlit ...` if `.exe` shims are blocked.

## Rules

- Never invent Kept endpoints/tool names or fake AI/eval results. Label mock/local modes in UI.
- No API keys in code or git. `.env`, `*.db`, `data/chroma/` are gitignored.
- Keep dependencies minimal (pinned versions in `requirements.txt`).
- Full report: `docs/FINAL_BUILD_REPORT.md`; mistakes log: `docs/AI_USAGE_AND_MISTAKES.md`.
