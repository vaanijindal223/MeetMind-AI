# AGENTS.md — MeetMind AI development notes

## Status: COMPLETE (mock/offline verified)

End-to-end build finished. See `docs/BUILD_REPORT.md` for measured test/eval results.

- Tests: `.\.venv\Scripts\python.exe -m pytest tests -q` → **20 passed**
- Evaluation (no API key): retrieval 0.875, citation 0.833, correctness 0.583, abstention 0.833 (24 Qs)
- Streamlit verified live: HTTP 200 via `python -m streamlit run app.py`

## Architecture (one line each)

- `app.py` + `pages/` — Streamlit UI (chat / meetings / insights / evaluation)
- `rag.py` — chunking, ChromaDB (in-memory fallback), retrieval+rerank, retry, citations, abstention
- `llm.py` — Gemini (`google-genai`) or labelled local embeddings + extractive answers
- `mcp_client.py` — mock JSON mode; real mode does runtime `list_tools` discovery (no invented Kept tools)
- `mock_mcp_server.py` — MCP server over synthetic data (SDK 1.x FastMCP / 2.x MCPServer tolerant)
- `database.py` — SQLite: meetings (hash dedup), conversations, messages, query_logs, insights

## Resume / next steps (if continuing)

1. Set `GOOGLE_API_KEY` in `.env` → verify Gemini embedding model name → Meetings page → **Rebuild index** → re-run `python evaluate.py` for live scores.
2. Real Kept: fill `MCP_MODE=real`, `KEPT_MCP_URL`, `KEPT_MCP_TRANSPORT`, `KEPT_MCP_TOKEN` from official Kept MCP docs only; verify via a sync.
3. Environment quirk: this sandbox's Windows App Control blocks venv `.exe` shims and the grpcio DLL → launch with `python -m streamlit ...`; ChromaDB falls back to in-memory automatically.

## Rules

- Never invent Kept endpoints/tool names or fake AI/eval results. Label mock/local modes in UI.
- No API keys in code or git. `.env`, `*.db`, `data/chroma/` are gitignored.
- Keep dependencies minimal (see `requirements.txt`, pinned working versions).
