"""Meetings page: MCP sync status, searchable list, structured transcript viewer."""
import streamlit as st
st.set_page_config(page_title="MeetMind AI — Meetings", layout="wide")

from config import CONFIG, get_config, is_public_demo
from database import Database
from mcp_client import MeetingClient
from rag import index_meetings, get_store

CONFIG.update(get_config())
db = Database(CONFIG["database_path"]); store = get_store(); client = MeetingClient()
status = client.status(db)
public_demo = is_public_demo()

st.title("Meetings")
c1, c2, c3, c4 = st.columns(4)
meetings_all = db.list_meetings(synthetic_only=public_demo)
c1.metric("Meetings in database", len(meetings_all))
c2.metric("Indexed", sum(1 for m in meetings_all if m.get("indexing_status") == "indexed"))
c3.metric("Failed indexing", sum(1 for m in meetings_all if m.get("indexing_status") == "failed"))
c4.metric("Vector chunks", store.count())
st.caption(f"Data source: **{status['mode']}** — {status['label']} · Vector store: {store.mode} · "
           f"Embedding signature: {store.signature or 'none (index builds on first sync)'}")
last = db.last_sync()
if last:
    st.caption(f"Last synchronization: {last['created_at']} · mode {last['mode']} · status {last['status']} · "
               f"fetched {last['fetched']} · indexed {last['indexed']} · failed {last['failed']}")

if public_demo:
    st.info("Public demo mode: synchronization and index rebuild are disabled. "
            "Data auto-syncs from the configured source on startup. Set PUBLIC_DEMO=false in Secrets to enable admin actions.")
b1, b2 = st.columns(2)
if b1.button("Synchronize meetings", use_container_width=True, disabled=public_demo):
    with st.spinner("Syncing via MCP..."):
        try:
            stats = client.sync_meetings(db, vector_store=store)
            st.success(f"Fetched {stats['fetched']}, new/changed {stats['new_or_changed']}, "
                       f"indexed {stats['indexed_chunks']} chunks, failed {stats['failed']}, removed {stats['removed']}.")
        except Exception as e:
            st.error(f"Synchronization failed: {e}")
if b2.button("Rebuild index", use_container_width=True, disabled=public_demo):
    with st.spinner("Rebuilding embeddings..."):
        try:
            db.backfill_structured_from_segments()  # offline-only, pre-v2 DBs with globally empty structured tables
            vis = db.list_meetings(synthetic_only=public_demo)
            stats = index_meetings(vis, store=store)
            for m in vis:
                db.set_indexing_status(m["meeting_id"], "indexed")
            st.success(f"Rebuilt: {stats['chunks']} chunks from {stats['meetings']} meetings ({stats['provider']} embeddings).")
        except Exception as e:
            st.error(f"Rebuild failed (previous index preserved): {e}")

q = st.text_input("Search meetings")
participants = sorted({p for m in meetings_all for p in (m.get("participants") or [])})
p_filter = st.selectbox("Participant filter", ["All"] + participants)
filtered = meetings_all
if q:
    ql = q.lower()
    filtered = [m for m in filtered if ql in m["title"].lower() or ql in (m.get("transcript") or "").lower() or ql in (m.get("summary") or "").lower()]
if p_filter != "All":
    filtered = [m for m in filtered if p_filter in (m.get("participants") or [])]

if not filtered:
    st.info("No meetings match. Synchronize to import meetings from the configured MCP source.")
for m in filtered:
    with st.expander(f"{m['date']} · {m['title']} ({m['meeting_id']}) — index: {m.get('indexing_status','')}"):
        st.write(f"**Project:** {m.get('project','')} · **Source mode:** {m.get('source_mode','')}")
        st.write(f"**Participants:** {', '.join(m.get('participants') or [])}")
        st.write(f"**Summary:** {m.get('summary','')}")
        if m.get("source_url"):
            st.write(f"**Source:** {m['source_url']}")
        segs = m.get("segments") or []
        if segs:
            st.dataframe(
                [{"Timestamp": s.get("timestamp") or "Timestamp unavailable",
                  "Speaker": (s.get("speaker") or "Unknown") + (f" ({s['role']})" if s.get("role") else ""),
                  "Text": s.get("text", "")} for s in segs],
                use_container_width=True)
        else:
            st.text_area("Transcript", m.get("transcript", ""), height=180, key=f"tr_{m['meeting_id']}")
