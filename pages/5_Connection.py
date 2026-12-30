"""Connection / Settings page: MCP mode, tool discovery, index signature.
Never displays secret values — only whether they are configured."""
import streamlit as st
st.set_page_config(page_title="MeetMind AI — Connection", layout="wide")

from config import CONFIG, has_gemini_key, validate_config
from database import Database
from mcp_client import MeetingClient
from rag import get_store
from llm import is_live

db = Database(CONFIG["database_path"])
client = MeetingClient()
status = client.status(db)
store = get_store()

st.title("Connection")
st.write(f"**Selected data source:** {status['mode']}")
st.write(f"**Label:** {status['label']}")
st.write(f"**Connected/configured:** {status['connected']}")
st.write(f"**Meetings available/indexed:** {status.get('available_meetings', '—')}")
last = db.last_sync()
if last:
    st.write(f"**Last synchronization:** {last['created_at']} · {last['status']} · fetched {last['fetched']} · indexed {last['indexed']} · failed {last['failed']}")
st.write(f"**Gemini API key configured:** {has_gemini_key()} (value never shown)")
st.write(f"**Generation model:** {CONFIG['gemini_model']} · **Embedding model:** {CONFIG['embedding_model']}")
st.write(f"**Live provider check:** {'Gemini client initialised' if is_live() else 'Local fallback (no key)'}")
st.write(f"**Kept MCP URL configured:** {bool(CONFIG.get('kept_mcp_url'))} · **Transport:** {CONFIG.get('kept_mcp_transport') or 'http (default)'}")
st.write(f"**Public demo mode:** {CONFIG.get('public_demo', False)} (admin actions restricted when true)")
st.write(f"**Index signature:** {store.signature or 'none'} · chunks: {store.count()} · store: {store.mode}")
for w in validate_config():
    st.warning(w)

st.subheader("MCP tool discovery")
tools = client.discovered_tools
if st.button("Discover tools now"):
    try:
        with st.spinner("Connecting to MCP server and listing tools..."):
            tools = client.discover_tools()
        st.success(f"Discovered {len(tools)} tools.")
    except Exception as e:
        st.error(f"Discovery failed: {e}")
        tools = client.discovered_tools
if tools:
    st.dataframe([{"Tool": t["name"], "Required args": ", ".join(t["required"]) or "—",
                   "Properties": ", ".join(t["properties"]) or "—", "Description": t["description"]} for t in tools],
                 use_container_width=True)
else:
    st.info("No tools discovered yet in this session. In MOCK_MCP mode discovery runs a real stdio session "
            "against mock_mcp_server.py. In REAL_KEPT mode it connects to the configured Kept endpoint.")
st.caption("Modes: MOCK_MCP = actual MCP to the local synthetic server (verified). "
           "REAL_KEPT = Kept via the configured endpoint (pending external verification — no endpoints are assumed). "
           "LOCAL_JSON = offline file fallback (not MCP). Set MCP_MODE in .env/Secrets to switch.")
