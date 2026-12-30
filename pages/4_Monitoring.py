"""Monitoring page — computed from query_logs + sync_logs (no fabricated metrics)."""
import streamlit as st
st.set_page_config(page_title="MeetMind AI — Monitoring", layout="wide")

from config import CONFIG, get_config, is_public_demo

CONFIG.update(get_config())
from database import Database
from rag import get_store
from llm import is_live

db = Database(CONFIG["database_path"])
logs = db.list_query_logs(500)
store = get_store()

st.title("Monitoring")
if not logs:
    st.info("No queries recorded yet. Ask a question in AI Chat and metrics will appear here.")
else:
    total = len(logs)
    answered = sum(1 for r in logs if r["status"] == "answered")
    abstained = sum(1 for r in logs if r["status"] == "abstain")
    errors = sum(1 for r in logs if r["status"] == "error")
    guard = sum(1 for r in logs if r.get("guardrail"))
    times = sorted(r["response_ms"] or 0 for r in logs)
    retr = sorted(r["retrieval_ms"] or 0 for r in logs)
    def pct(vals, p=95):
        import math as _math
        return vals[min(len(vals) - 1, max(0, _math.ceil(p / 100 * len(vals)) - 1))] if vals else 0
    c = st.columns(6)
    c[0].metric("Total questions", total)
    c[1].metric("Answered", answered)
    c[2].metric("Abstentions", abstained)
    c[3].metric("Errors", errors)
    c[4].metric("Guardrail events", guard)
    c[5].metric("Avg response", f"{sum(times)/len(times):.0f} ms")
    c2 = st.columns(4)
    c2[0].metric("p95 response", f"{pct(times):.0f} ms")
    c2[1].metric("Avg retrieval", f"{sum(retr)/len(retr):.0f} ms")
    c2[2].metric("p95 retrieval", f"{pct(retr):.0f} ms")
    c2[3].metric("Error rate", f"{errors/total:.0%}" if total else "—")
    st.subheader("Response time (recent queries)")
    st.line_chart({r["created_at"]: (r["response_ms"] or 0) for r in reversed(logs[-50:])})
    st.subheader("Recent queries")
    st.dataframe(
        [{"Request": r.get("request_id", ""), "Time": r["created_at"], "Status": r["status"],
          "Citations": r["citation_count"], "Response ms": round(r["response_ms"] or 0),
          "Guardrail": bool(r.get("guardrail"))} for r in logs[:50]],
        use_container_width=True)

st.subheader("Alerts (rule-based)")
alerts = []
if logs:
    recent = logs[:20]
    err_rate = sum(1 for r in recent if r["status"] == "error") / max(len(recent), 1)
    if err_rate > 0.2:
        alerts.append(f"High error rate in last {len(recent)} queries: {err_rate:.0%} (threshold 20%).")
    if sum(1 for r in recent if r.get("guardrail")) >= 3:
        alerts.append("Repeated guardrail events in recent queries — possible misuse probing.")
last = db.last_sync()
if last and last.get("status") == "failed":
    alerts.append(f"Last MCP synchronization failed ({last['created_at']}). Check the Connection page.")
if store.count() == 0 and db.meeting_count(synthetic_only=is_public_demo()) > 0:
    alerts.append("Vector index is empty but meetings exist — rebuild the index from the Meetings page.")
if alerts:
    for a in alerts: st.warning(a)
else:
    st.success("No active alerts.")

st.subheader("Providers & storage")
st.write(f"- Generation LLM: {'Gemini client configured (per-answer fallbacks labelled extractive)' if is_live() else 'Local extractive (no Gemini client)'}")
st.write(f"- Index embedding provider: {(store.signature or {}).get('provider', 'none (index not built)')}")
st.write(f"- Vector store: {store.mode} ({store.count()} chunks) · signature: {store.signature or 'none'}")
st.write(f"- Public demo mode: {is_public_demo()}")
st.subheader("Synchronization history")
if last:
    st.caption(f"Last: {last['created_at']} · {last['mode']} · {last['status']} · fetched {last['fetched']} · indexed {last['indexed']} · failed {last['failed']}")
else:
    st.info("No synchronization recorded yet.")
st.caption("Privacy: questions are truncated in logs and transcripts/keys are never logged. Retention: "
           "query_logs keep the most recent rows in this local SQLite file; delete data/meetmind.db to reset.")
