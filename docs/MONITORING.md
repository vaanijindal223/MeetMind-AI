# Monitoring & Observability — final verified revision (2026-12-30)

Verified line-by-line against `pages/4_Monitoring.py` (81 lines), `database.py` (`log_query`, `log_sync`, `list_query_logs`, `last_sync`), `app.py` query-logging call, and `rag.py` `answer_question` status semantics.

---

## 1. What is recorded

| Signal | Storage | Written by | Notes |
|---|---|---|---|
| Question text | `query_logs.question` | `app.py` via `db.log_query(...)` | Truncated to `question[:500]` (plaintext) |
| Request ID | `query_logs.request_id` | `answer_question` → `uuid.uuid4().hex[:12]` | 12 lowercase hex characters; shown in the recent-queries table instead of question text |
| Retrieval / total latency | `query_logs.retrieval_ms`, `response_ms` | `answer_question` wall-clock timings | Milliseconds (REAL) |
| Answer status | `query_logs.status` | `answer_question` return value | `"answered"` for `mode` in `gemini`/`extractive`; `"abstain"` for every non-answer including offline pre-abstain and Gemini-emitted `NO_ANSWER`/`SAFE_REFUSAL`; `"guardrail"` only for the `is_guardrail_request` pre-check |
| Citation count | `query_logs.citation_count` | `len(res["citations"])` | 0 on abstentions by design; chat citations are also persisted in `messages.citations` and `citations` rows |
| Guardrail flag | `query_logs.guardrail` | `1 if res.get("guardrail") else 0` | `True` only on the pre-check refusal (`mode="guardrail"`); Gemini's own `SAFE_REFUSAL` text returns `mode="abstain"`, `guardrail=False` |
| Sync runs | `sync_logs` (mode, status, fetched, indexed, failed, detail, created_at) | `MeetingClient.sync_meetings` | `indexed` column = **changed meetings count** (`len(changed)`), not chunk count; `detail` truncated to 500 chars; on indexing failure `status="failed"`, `indexed=0` |
| Evaluation history | `evaluation_runs` | `evaluate.run_evaluation` | Dataset version, derived provider, JSON summary, JSON results |
| Insights cache | `insights` | Insights page `Generate summary` when Gemini summary succeeds | Keyed by `(content_hash, insight_type)` |
| Index health | `index_metadata` + `meetings.indexing_status` + vector store `count()` | `index_meetings` / `sync_meetings` | Signature `{provider, model, dim, version}`; failed meetings stay `failed` and are listed on Meetings page metric `Failed indexing` |

**Not recorded anywhere:** API keys, Kept tokens, full `.env`, raw transcripts in logs, per-user identities, token usage/cost metrics, or prompt/completion traces.

---

## 2. Monitoring page layout & exact formulas (`pages/4_Monitoring.py`)

The page reads `logs = db.list_query_logs(500)` — the **500 most recent rows** ordered by `query_id DESC` across the entire SQLite database (instance-wide, **not** filtered by browser `session_id`). It loads `store = get_store()` and `is_live()`.

### 2.1 Empty state
If `not logs`: `st.info("No queries recorded yet. Ask a question in AI Chat and metrics will appear here.")` — no metrics/cards are rendered. The `Alerts (rule-based)`, `Providers & storage`, and `Synchronization history` subheaders still render below.

### 2.2 Metric cards (when logs exist)
Let `total = len(logs)` (≤500), `answered = count(status == "answered")`, `abstained = count(status == "abstain")`, `errors = count(status == "error")`, `guard = count(truthy guardrail)`, `times = sorted(response_ms or 0)`, `retr = sorted(retrieval_ms or 0)`.

Row 1 (6 cards):
- `Total questions` = `total`
- `Answered` = `answered`
- `Abstentions` = `abstained` (**status == "abstain" only** — guardrail rows are counted separately, so `answered + abstained + guard` = `total` in normal operation)
- `Errors` = `errors` (status == "error"; note `answer_question` never emits `"error"` and the UI catch-all path writes no query log, so this normally stays `0` unless rows were inserted by another caller)
- `Guardrail events` = `guard`
- `Avg response` = `f"{sum(times)/len(times):.0f} ms"`

Row 2 (4 cards):
- `p95 response` = `f"{pct(times):.0f} ms"`
- `Avg retrieval` = `f"{sum(retr)/len(retr):.0f} ms"`
- `p95 retrieval` = `f"{pct(retr):.0f} ms"`
- `Error rate` = `f"{errors/total:.0%}"` (`"—"` if `total == 0`)

**Nearest-rank p95 formula:**
```python
def pct(vals, p=95):
    return vals[min(len(vals) - 1, max(0, math.ceil(p / 100 * len(vals)) - 1))] if vals else 0
```
i.e. nearest-rank `ceil(0.95 * n)`-th value (1-based), clamped to the last index. Verified by `tests/test_ui_interactions.py` on 20 synthetic logs → `"19 ms"`.

### 2.3 Response time chart
Subheader `Response time (recent queries)` → `st.line_chart({r["created_at"]: (r["response_ms"] or 0) for r in reversed(logs[-50:])})`. Because `logs` is newest-first, `logs[-50:]` is the newest 50 rows in reverse order; `reversed(...)` restores chronological order for the chart. Dict keys are `created_at` ISO timestamps (two logs with identical timestamps would collide in the dict; timestamps are UTC isoformat with microseconds so collisions are practically impossible).

### 2.4 Recent queries table
Subheader `Recent queries` → dataframe of `logs[:50]` (most recent 50 rows) with columns:
| Column | Source | Display detail |
|---|---|---|
| `Request` | `r.get("request_id", "")` | 12-hex-char request ID (question text is **not** displayed) |
| `Time` | `r["created_at"]` | UTC ISO timestamp |
| `Status` | `r["status"]` | `answered` / `abstain` / `guardrail` |
| `Citations` | `r["citation_count"]` | Integer |
| `Response ms` | `round(r["response_ms"] or 0)` | Integer milliseconds |
| `Guardrail` | `bool(r.get("guardrail"))` | True/False |

### 2.5 Rule-based alerts
Subheader `Alerts (rule-based)`. `alerts = []`; evaluated in order:
1. `recent = logs[:20]` (the 20 most recent query logs). `err_rate = count(status == "error" in recent) / max(len(recent), 1)`. If `err_rate > 0.2` → `"High error rate in last {len(recent)} queries: {err_rate:.0%} (threshold 20%)."`
2. If `sum(guardrail truthy in recent) >= 3` → `"Repeated guardrail events in recent queries — possible misuse probing."`
3. If last sync exists and `last["status"] == "failed"` → `f"Last MCP synchronization failed ({last['created_at']}). Check the Connection page."`
4. If `store.count() == 0 and db.meeting_count(synthetic_only=is_public_demo()) > 0` → `"Vector index is empty but meetings exist — rebuild the index from the Meetings page."` *(Note: when `PUBLIC_DEMO=true`, the manual Rebuild button on Meetings is disabled; recovery is via the automatic `ensure_indexed` boot path or Reboot app. The alert string still points at the Meetings page because it is shared code.)*
5. If `alerts` non-empty → each rendered with `st.warning(...)`; else `st.success("No active alerts.")`.

With no queries and a healthy sync/index, the page shows `No active alerts.`

### 2.6 Providers & storage
Subheader `Providers & storage` → bullet lines (`st.write("- ...")`):
- `Generation LLM: Gemini client configured (per-answer fallbacks labelled extractive)` if `is_live()` else `Generation LLM: Local extractive (no Gemini client)`.
- `Index embedding provider: {(store.signature or {}).get('provider', 'none (index not built)')}` — explicitly the **index** embedding provider (`local` / `gemini`), independent of generation mode.
- `Vector store: {store.mode} ({store.count()} chunks) · signature: {store.signature or 'none'}`
- `Public demo mode: {is_public_demo()}`

### 2.7 Synchronization history
Subheader `Synchronization history`:
- If `last = db.last_sync()` exists: caption `Last: {last['created_at']} · {last['mode']} · {last['status']} · fetched {last['fetched']} · indexed {last['indexed']} · failed {last['failed']}`.
- Else: `st.info("No synchronization recorded yet.")`

Footer privacy caption (verbatim): `"Privacy: questions are truncated in logs and transcripts/keys are never logged. Retention: query_logs keep the most recent rows in this local SQLite file; delete data/meetmind.db to reset."`

---

## 3. Privacy, tenancy, and honest caveats

1. **Question text is stored (truncated to 500 chars) in SQLite `query_logs`**, even though the Monitoring table displays only `Request` IDs — anyone with SQLite access or a custom query can read the stored questions. Transcripts and API keys are never written to logs. Error category strings like `gen:ClientError429` / `resp_text:...` may be stored in memory in `LLM_STATS["last_error"]` only.
2. **Monitoring is instance-global, not per-session:** `list_query_logs(500)` has no `session_id` predicate. In the public demo, all visitors' query metrics aggregate into the same cards/table/alerts on a shared server. This is observability for the app operator, not a per-user dashboard. Conversations themselves are session-isolated (`conversations.session_id` + `Conversation does not belong to this session` guard).
3. **Guardrail count accounting:** `guardrail` rows have `status="guardrail"` and `guardrail=1`; the `Abstentions` card filters `status == "abstain"` only, so guardrail events appear in `Guardrail events` and are excluded from `Abstentions` (`Total = Answered + Abstentions + Guardrail events` when there are no error rows). `evaluate.py` treats guardrail-mode rows as correct abstentions for `expected_abstain` cases.
4. **No fabricated metrics:** every card, chart point, table row, and alert is computed only from rows actually inserted into SQLite; with an empty database the page shows the explicit empty state. Latency numbers are wall-clock times from the actual run; offline latencies (~27 ms avg / ~48.6 ms p95 on the 58-case eval) are local extractive timings and must not be presented as Gemini latency.
5. **Error rate caveat:** exceptions caught by `app.py`'s `try/except` around `answer_question` show `st.error("Something went wrong: ...")` and do **not** call `db.log_query`, so they do not increment `Errors`/`Error rate` on this dashboard; the `error` status is a defensive bucket for callers that log it explicitly.
6. **Retention:** logs are kept indefinitely in `data/meetmind.db`; deleting that file (or running in ephemeral Streamlit Cloud storage) resets them. There is no rotation job.
7. **What is not tracked:** token usage/quota/cost, per-user request counts, HTTP access logs (handled by Streamlit Cloud if deployed), alert notification delivery (alerts are rendered only when the page is opened — no email/webhook).
