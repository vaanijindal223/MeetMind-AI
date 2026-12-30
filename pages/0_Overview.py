"""Overview page: live metrics from the database + navigation."""
import streamlit as st
st.set_page_config(page_title="MeetMind AI — Overview", layout="wide")

from config import CONFIG, get_config, is_public_demo
from database import Database
from rag import get_store
from llm import is_live
from insights import meeting_metrics

CONFIG.update(get_config())
db = Database(CONFIG["database_path"])
metrics = meeting_metrics(db)
store = get_store()

st.title("MeetMind AI — Overview")
st.caption("Ask questions across past meetings, with citations to the exact speaker moment. The app abstains when evidence is insufficient.")
c = st.columns(5)
c[0].metric("Meetings", metrics["total_meetings"])
c[1].metric("Indexed", metrics["indexed_meetings"])
c[2].metric("Decisions", metrics["decisions"])
c[3].metric("Action items", metrics["action_items"])
c[4].metric("Risks", metrics["risks"])
st.caption(f"Vector chunks: {store.count()} · Store: {store.mode} · "
           f"Generation LLM: {'Gemini configured (per-answer Mode shown in Chat)' if is_live() else 'Local extractive (no Gemini client)'} · "
           f"Embedding signature: {store.signature or 'not built yet'}")
if is_public_demo():
    st.caption("Public demo mode: metrics count synthetic meetings only (real Kept data is excluded).")
if metrics["meetings_by_month"]:
    st.subheader("Meeting activity by month")
    st.bar_chart(metrics["meetings_by_month"])
st.subheader("Go to")
for label, target in [("AI Chat — ask questions with citations", "app.py"),
                      ("Meetings — sync, search, transcripts", "pages/1_Meetings.py"),
                      ("Insights — decisions, actions, risks, conflicts", "pages/2_Insights.py"),
                      ("Evaluation — measured RAG quality", "pages/3_Evaluation.py"),
                      ("Monitoring — usage, latency, alerts", "pages/4_Monitoring.py"),
                      ("Connection — MCP and data-source status", "pages/5_Connection.py")]:
    try:
        st.page_link(target, label=label)
    except Exception:
        st.write(f"- {label}")
