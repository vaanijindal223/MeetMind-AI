# Testing Report (measured, senior review cycle)

## Commands

```bash
python -m pytest tests -v
python -m pytest tests --cov=rag --cov=database --cov=mcp_client --cov=insights --cov=utils --cov=llm --cov=evaluate --cov-report=term-missing
python evaluate.py
```

## Results (this environment, Python 3.11.9, no API key)

- **70 tests collected, 70 passed** (was 20 before the review).
- Core-module coverage: rag 84% · database 94% · insights 89% · utils 87% ·
  evaluate 93% · mcp_client 70% · llm 53% (live Gemini branches untested offline
  by design) → **82% weighted core coverage**. Page/UI code is covered via
  AppTest execution. `mock_mcp_server.py` shows 0% in-process coverage because
  it runs as a subprocess — it *is* exercised by the real stdio integration tests.
- Clean-install verification: fresh venv from pinned `requirements.txt` →
  imports OK, test subset (28) passed. Temp venv removed afterwards.

## Coverage by area

| Area | Tests | Highlights |
|---|---|---|
| Transcript parsing | 5 | `[12:30] Name (Role):` parsing, end-times, no fabricated timestamps, metadata-aware change hash |
| Chunking | 5 + existing | Hard ≤ chunk_size bound incl. 900-word input (v1 bug), speaker-turn preservation |
| Citations | 4 + existing | Exact moment (M15/Sarah Chen/12:30), "Timestamp unavailable", strict rejection of uncited facts & invented IDs, guardrail patterns |
| Retrieval/RAG | 7 + existing | Title boost, filters must actually match (empty-result assertion), date filters, evidence metrics, follow-up vs topic-switch, timeline intent, guardrail end-to-end |
| Insights dynamic | 4 | Foreign dataset (Harbor/Kenji/Maya) — proves zero hardcoded Atlas content; conflict detection; heuristic extraction |
| Database v2 | 6 + existing 4 | Segments/structured storage, indexing states, index metadata, session isolation, citations table, sync log, **v1→v2 migration preserves data**, cascade delete |
| MCP stdio | 5 + existing | **Real subprocess MCP**: tool discovery with schemas, 16 meetings with transcripts/segments, LOCAL_JSON explicitness, REAL_KEPT missing-URL error |
| Evaluation v2 | 6 + existing | Alternative-phrase correctness, p95 nearest-rank, dataset shape (58 ≥ 50, originals verbatim, splits, categories), full dev-split evaluator run persisted to DB, embedding-compatibility guard |
| UI (AppTest) | 8 + existing | All 7 pages open with zero exceptions; suggested questions present |

## Notes

- No paid/live API calls in the routine suite (deterministic local embeddings).
  Live Gemini was verified separately on Streamlit Cloud (see EVALUATION_REPORT).
- No tests were skipped or weakened; the one updated assertion is the MCP mode
  rename (`mock` → canonical `MOCK_MCP`) in `test_mcp.py::test_mock_status`,
  with the count assertion preserved.
- CI: `.github/workflows/tests.yml` runs the suite + evaluator on push/PR.
