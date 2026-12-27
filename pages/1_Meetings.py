"""Meetings page: sync, list, detail, transcript."""
import streamlit as st
st.set_page_config(page_title="MeetMind AI — Meetings", layout="wide")

from config import CONFIG
from database import Database
from mcp_client import MeetingClient
from rag import index_meetings, get_store

db = Database(CONFIG["database_path"]); store = get_store(); client = MeetingClient()
status = client.status()

st.title("📋 Meetings")
c1, c2, c3, c4 = st.columns(4)
c1.metric("Total meetings (DB)", db.meeting_count())
try: c2.metric("Available via MCP", len(client.list_meetings()))
except Exception: c2.metric("Available via MCP", "—")
c3.metric("Vector chunks", store.count())
c4.metric("Store", store.mode)
st.caption(f"MCP: **{status['mode']}** — {status['label']}")

b1, b2 = st.columns(2)
if b1.button("🔄 Synchronize meetings", use_container_width=True):
    with st.spinner("Syncing via MCP…"):
        try:
            stats = client.sync_meetings(db, vector_store=store)
            st.success(f"Fetched {stats['fetched']}, new/changed {stats['new_or_changed']}, indexed {stats['indexed_chunks']} chunks.")
        except Exception as e:
            st.error(str(e))
if b2.button("♻️ Rebuild index", use_container_width=True):
    with st.spinner("Rebuilding embeddings…"):
        try:
            stats = index_meetings(db.list_meetings(), store=store)
            st.success(f"Rebuilt: {stats['chunks']} chunks from {stats['meetings']} meetings ({stats['provider']} embeddings).")
        except Exception as e:
            st.error(str(e))

meetings = db.list_meetings()
q = st.text_input("Search meetings")
participants = sorted({p for m in meetings for p in (m.get("participants") or [])})
p_filter = st.selectbox("Participant filter", ["All"] + participants)

filtered = meetings
if q:
    ql = q.lower()
    filtered = [m for m in filtered if ql in m["title"].lower() or ql in (m.get("transcript") or "").lower()]
if p_filter != "All":
    filtered = [m for m in filtered if p_filter in (m.get("participants") or [])]

if not filtered:
    st.info("No meetings yet. Click **Synchronize meetings** to import from MCP.")
for m in filtered:
    with st.expander(f"{m['date']} · {m['title']} ({m['meeting_id']}) — indexed: {m.get('indexing_status','')}"):
        st.write(f"**Project:** {m.get('project','')} · **Source mode:** {m.get('source_mode','')}")
        st.write(f"**Participants:** {', '.join(m.get('participants') or [])}")
        st.write(f"**Summary:** {m.get('summary','')}")
        st.text_area("Transcript", m.get("transcript", ""), height=180, key=f"tr_{m['meeting_id']}")
