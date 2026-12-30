# Deployment

## Environments

| | Local development | Streamlit Community Cloud (public demo) |
|---|---|---|
| Start | `streamlit run app.py` | GitHub `vaanijindal223/MeetMind-AI` → share.streamlit.io (already deployed: https://meetmind-ai-app.streamlit.app/) |
| Secrets | `.env` (copy `.env.example`) | App **Settings → Secrets** (TOML) |
| `PUBLIC_DEMO` | `false` (sync/rebuild/eval enabled) | `true` — admin actions disabled, synthetic data only |
| Storage | `data/meetmind.db`, `data/chroma/` persist | Ephemeral — resets on reboot/redeploy; app auto-syncs mock dataset on empty DB |

Streamlit Secrets example (never commit real values):

```toml
GOOGLE_API_KEY = "..."
MCP_MODE = "mock"
GEMINI_MODEL = "gemini-3.5-flash-lite"
GEMINI_EMBEDDING_MODEL = "gemini-embedding-001"
PUBLIC_DEMO = true
```

After saving secrets: **wait ~1 minute → Reboot app → Meetings page → Rebuild
index** (only needed when the embedding provider/model changes).

## Verified live state (2026-12-30)

- Cloud build: repo cloned, dependencies installed, ChromaDB cosine collection
  persisted, 16 meetings auto-synced/indexed.
- Gemini embeddings: `batchEmbedContents 200 OK`.
- Gemini generation: `gemini-2.5-flash` returned **404 (retired for new users)**;
  default changed to `gemini-3.5-flash-lite` (commit `43f6c75`) and the live app
  then answered in **Mode: gemini** with citations.
- Health check: `GET https://meetmind-ai-app.streamlit.app/` → HTTP 200.

## Install / run / test (exact commands)

```bash
python -m venv .venv
# Windows: .\.venv\Scripts\activate   | macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py                    # http://localhost:8501
python -m pytest tests -v
python -m pytest tests --cov=rag --cov=database --cov=mcp_client --cov=insights --cov=utils --cov=llm --cov=evaluate --cov-report=term-missing
python evaluate.py                      # offline deterministic metrics (v2 dataset)
python evaluate.py --split heldout      # held-out split only
python mock_mcp_server.py               # optional: standalone mock MCP server (stdio)
```

Docker (optional, reproducible local container):

```bash
docker build -t meetmind-ai .
docker run -p 8501:8501 --env-file .env meetmind-ai
```

## Rollback

1. GitHub → revert/previous commit (`git revert <sha>` or reset branch to a known-good SHA and force-push **only** with maintainer approval).
2. Streamlit Cloud auto-redeploys `main`. If the previous commit is bad too, disable the app in share.streamlit.io settings while fixing.
3. Data: delete `data/meetmind.db` + `data/chroma/` locally (or reboot the cloud app) to force a clean re-sync/re-index — conversations are lost on cloud reboot by design.

## CI

`.github/workflows/tests.yml`: installs pinned deps, runs pytest (offline, no
key) and the evaluator on every push/PR.

## Known deployment limitations

- Public deployment is synthetic-data only (no authentication). Do not point a
  public instance at real meeting data.
- SQLite/ChromaDB on Community Cloud are ephemeral and single-instance.
- A locally-running MCP server is unreachable from the cloud; REAL_KEPT needs
  a publicly reachable Kept endpoint (pending external verification).
- Meeting text sent to Gemini leaves the machine — only process meetings you
  are permitted to share with Google.
