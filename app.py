"""MeetMind AI — AI Chat page (Streamlit entry point). Run: streamlit run app.py"""
from __future__ import annotations
import logging, uuid
import streamlit as st

st.set_page_config(page_title="MeetMind AI — Ask My Meetings", page_icon="🧠", layout="wide")

from config import CONFIG, validate_config
from database import Database
from mcp_client import MeetingClient
from rag import answer_question, index_meetings, get_store, ensure_indexed
from llm import is_live
from utils import setup_logging, limit_question

setup_logging(CONFIG.get("log_level", "INFO"))
log = logging.getLogger("meetmind.app")

@st.cache_resource
def init_db():
    return Database(CONFIG["database_path"])

@st.cache_resource
def init_store():
    return get_store()

def ensure_synced(db, store):
    """Auto-sync once per session if DB empty."""
    if db.meeting_count() == 0:
        client = MeetingClient()
        try:
            stats = client.sync_meetings(db, vector_store=store)
            log.info("Auto-sync: %s", stats)
        except Exception as e:
            st.error(f"Initial sync failed: {e}")
    else:
        ensure_indexed(db.list_meetings(), store=store)

db = init_db(); store = init_store()
ensure_synced(db, store)
client = MeetingClient()
status = client.status(db)
last_sync = db.last_sync()
# Session isolation (public demo): conversations are scoped to THIS browser
# session. NOTE: a session id is not authentication — never use this for
# private enterprise data without real user accounts (see docs/MONITORING.md).
if "session_id" not in st.session_state:
    st.session_state.session_id = uuid.uuid4().hex

# ---------- sidebar ----------
with st.sidebar:
    st.title("MeetMind AI")
    st.caption("Your meetings. Your knowledge. One conversation.")
    st.divider()
    st.metric("Indexed meetings", db.meeting_count())
    st.metric("Vector chunks", store.count())
    st.caption(f"Data source: **{status['mode']}** — {status['label']}")
    st.caption(f"Embeddings/provider: {'Gemini' if is_live() else 'Local extractive (no API key)'}")
    if last_sync:
        st.caption(f"Last sync: {last_sync['created_at']} · fetched {last_sync['fetched']} · indexed {last_sync['indexed']} · failed {last_sync['failed']}")
    for w in validate_config():
        st.warning(w)
    if st.button("New conversation", use_container_width=True):
        cid = db.create_conversation(session_id=st.session_state.session_id)
        st.session_state.conversation_id = cid
        st.session_state.messages = []
        st.rerun()
    st.subheader("Previous conversations (this session)")
    for conv in db.list_conversations(st.session_state.session_id)[:10]:
        if st.button(f"{conv['title'] or 'Conversation ' + str(conv['conversation_id'])}", key=f"conv{conv['conversation_id']}"):
            st.session_state.conversation_id = conv["conversation_id"]
            import json as _json
            st.session_state.messages = [
                {"role": m["role"], "content": m["content"],
                 "citations": _json.loads(m.get("citations") or "[]") if m.get("citations") else []}
                for m in db.get_messages(conv["conversation_id"])]
            st.rerun()
    st.divider()
    st.subheader("Filters")
    meetings = db.list_meetings()
    m_filter = st.selectbox("Meeting", ["All"] + [f"{m['meeting_id']} — {m['title']}" for m in meetings])
    participants = sorted({p for m in meetings for p in (m.get("participants") or [])})
    p_filter = st.selectbox("Participant", ["All"] + participants)
    dates = [m["date"] for m in meetings if m.get("date")]
    d_start = st.date_input("From date", value=None)
    d_end = st.date_input("To date", value=None)

if "conversation_id" not in st.session_state:
    st.session_state.conversation_id = db.create_conversation(session_id=st.session_state.session_id)
    st.session_state.messages = []
if "messages" not in st.session_state:
    st.session_state.messages = []

st.title("MeetMind AI — Ask My Meetings")
st.caption("Ask questions in natural language. Answers are grounded in meeting evidence with source citations.")
if status["mode"] == "mock":
    st.info("Demo data: synthetic mock meetings via MCP (MCP_MODE=mock). No real Kept data is connected.")
else:
    st.info(f"Data source: real Kept MCP ({status['label']}) — unverified until a successful retrieval test completes.")

SUGGESTED = ["What is the final deployment deadline?", "Who is responsible for backend development?",
             "What are the current project risks?", "How has the deployment deadline changed?",
             "What action items are assigned to Rahul?", "Why did we choose AWS instead of Azure?",
             "Summarize the latest meeting.", "What decisions were made this week?"]
st.subheader("Suggested questions")
cols = st.columns(4)
for i, q in enumerate(SUGGESTED):
    if cols[i % 4].button(q, key=f"sug{i}", use_container_width=True):
        st.session_state.pending_question = q

for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])
        for c in msg.get("citations") or []:
            with st.expander(f"Source [{c['id']}] — {c.get('title','')} ({c.get('date','')})"):
                who = c.get("speaker") or "Speaker unavailable"
                role = f" ({c['role']})" if c.get("role") else ""
                st.write(f"**Speaker:** {who}{role}")
                st.write(f"**Timestamp:** {c.get('timestamp_display') or c.get('timestamp') or 'Timestamp unavailable'}")
                st.write(f"**Evidence:** \"{c.get('excerpt','')}\"")
                if c.get("source_url"): st.write(f"**Source:** {c['source_url']}")

question = st.chat_input("Ask about your meetings…") or st.session_state.pop("pending_question", None)
if question:
    question = limit_question(question)
    filters = {}
    if m_filter != "All": filters["meeting_id"] = m_filter.split(" — ")[0]
    if p_filter != "All": filters["participant"] = p_filter
    if d_start: filters["date_start"] = str(d_start)
    if d_end: filters["date_end"] = str(d_end)
    hist = st.session_state.messages
    with st.chat_message("user"):
        st.markdown(question)
    with st.chat_message("assistant"):
        with st.spinner("Searching meeting evidence…"):
            try:
                res = answer_question(question, history=hist, filters=filters or None, store=store)
            except Exception as e:
                st.error(f"Something went wrong: {e}")
                res = None
        if res:
            st.markdown(res["answer"])
            st.caption(f"Mode: {res['mode']} · {res['response_ms']:.0f} ms · retrieval retry: {'yes' if res['retried'] else 'no'}")
            for c in res["citations"]:
                with st.expander(f"Source [{c['id']}] — {c.get('title','')} ({c.get('date','')})"):
                    who = c.get("speaker") or "Speaker unavailable"
                    role = f" ({c['role']})" if c.get("role") else ""
                    st.write(f"**Speaker:** {who}{role}")
                    st.write(f"**Timestamp:** {c.get('timestamp_display') or c.get('timestamp') or 'Timestamp unavailable'}")
                    st.write(f"**Evidence:** \"{c.get('excerpt','')}\"")
                    if c.get("source_url"): st.write(f"**Source:** {c['source_url']}")
            db.add_message(st.session_state.conversation_id, "user", question)
            db.add_message(st.session_state.conversation_id, "assistant", res["answer"], res["citations"])
            db.log_query(question, res["retrieval_ms"], res["response_ms"], res.get("status", "answered"),
                         len(res["citations"]), request_id=res.get("request_id", ""),
                         guardrail=1 if res.get("guardrail") else 0)
            st.session_state.messages.append({"role": "user", "content": question})
            st.session_state.messages.append({"role": "assistant", "content": res["answer"], "citations": res["citations"]})

if st.session_state.messages:
    parts = []
    for m in st.session_state.messages:
        parts.append(f"**{m['role']}:** {m['content']}")
        for c in m.get("citations") or []:
            role_s = f" ({c['role']})" if c.get("role") else ""
            ts_s = c.get("timestamp_display") or c.get("timestamp") or "Timestamp unavailable"
            parts.append(f"> Source [{c.get('id')}] {c.get('title','')} ({c.get('date','')}), "
                         f"{c.get('speaker') or 'Speaker unavailable'}{role_s}, {ts_s}: \"{c.get('excerpt','')}\"")
    md = "\n\n".join(parts)
    st.download_button("Download conversation (Markdown)", md, file_name="meetmind_conversation.md", mime="text/markdown")
