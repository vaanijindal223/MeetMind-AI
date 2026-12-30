# Monitoring & Observability

## What is recorded (SQLite `query_logs` / `sync_logs`)

| Signal | Source | Notes |
|---|---|---|
| Total / answered / abstentions / errors | `query_logs.status` | Per-question with `request_id` (UUID) |
| Guardrail events | `query_logs.guardrail` | Credential/internal-instruction reveal attempts |
| Latency | `retrieval_ms`, `response_ms` | Avg + p95 computed on the Monitoring page |
| Citations per answer | `citation_count` | 0 on abstentions by design |
| MCP syncs | `sync_logs` | Mode, fetched/indexed/failed, timestamp |
| Index health | `index_metadata` + meeting `indexing_status` | Provider/model/dim signature; failed meetings listed on Meetings page |
| Evaluation runs | `evaluation_runs` | Dataset version, provider, summary |

## Dashboard

`pages/4_Monitoring.py` computes everything from recorded rows: totals, rates,
avg/p95 latency, recent-query table (request IDs, no question text shown),
sync history, provider/index status. Nothing is fabricated; with no queries it
shows an explicit empty state.

## Alerts (rule-based, evaluated on page load)

- Error rate > 20% in the last 20 queries
- ≥3 guardrail events in recent queries (possible probing)
- Last synchronization failed
- Vector index empty while meetings exist in the DB (rebuild needed)

## Privacy & retention

- Questions are truncated to 500 chars in logs; transcripts and API keys are
  never logged. Structured logs use Python `logging` (`meetmind.*` loggers)
  with `LOG_LEVEL` from env.
- Retention is local-file based: rows live in `data/meetmind.db` until deleted.
  For production, export/prune `query_logs` periodically (retention job is a
  documented future enhancement, not silently implied).

## Session isolation caveat (important)

Public-demo conversation isolation uses a random per-browser-session ID
(`conversations.session_id`). **This is not authentication** — anyone with the
database file (or a modified client) can read other sessions' rows. Real
per-user isolation requires accounts (Streamlit auth / OIDC) plus scoping
every query by the authenticated user. The app must remain synthetic-data-only
in public mode until that exists. Token usage/cost are **not** displayed
because the Gemini SDK responses used here don't reliably expose them —
showing invented numbers would be worse than showing none.
