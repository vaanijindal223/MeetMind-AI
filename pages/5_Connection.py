"""Connection / Settings page: MCP mode, tool discovery, index signature.
Never displays secret values — only whether they are configured."""
import streamlit as st
st.set_page_config(page_title="MeetMind AI — Connection", layout="wide")

from config import CONFIG, has_gemini_key, validate_config, get_config, is_public_demo
from database import Database
from mcp_client import MeetingClient
from rag import get_store
from llm import is_live

CONFIG.update(get_config())
db = Database(CONFIG["database_path"])
client = MeetingClient()
status = client.status(db)
store = get_store()
public_demo = is_public_demo()

st.title("Connection")
st.write(f"**Selected data source:** {status['mode']}")
st.write(f"**Label:** {status['label']}")
st.write(f"**Connected/configured:** {status['connected']}")
st.write(f"**Meetings available/indexed:** {status.get('available_meetings', '—')}")
last = db.last_sync()
if last:
    st.write(f"**Last synchronization:** {last['created_at']} · {last['status']} · fetched {last['fetched']} · indexed {last['indexed']} · failed {last['failed']}")
st.write(f"**Gemini API key configured:** {has_gemini_key()} (value never shown)")
st.write(f"**Configured Gemini models (when API key active):** generation {CONFIG['gemini_model']} · embedding {CONFIG['embedding_model']}")
st.write(f"**Active Gemini client:** {'initialised (fallbacks still labelled extractive)' if is_live() else 'none — local fallback active'}")
st.write(f"**Kept MCP URL configured:** {bool(CONFIG.get('kept_mcp_url'))} · **Transport:** {CONFIG.get('kept_mcp_transport') or 'http (default)'}")
st.write(f"**Public demo mode:** {public_demo} (admin actions restricted when true)")
st.write(f"**Index signature:** {store.signature or 'none'} · chunks: {store.count()} · store: {store.mode}")
for w in validate_config():
    st.warning(w)

st.subheader("MCP tool discovery")
tools = client.discovered_tools
if not tools and client.mode == "MOCK_MCP":
    # Read-only tool listing against the local synthetic mock server is safe
    # (never connects to real Kept; REAL_KEPT is unreachable in public demo).
    try:
        tools = client.discover_tools()
    except Exception:
        tools = []
if public_demo:
    st.caption("Manual discovery button is disabled in public demo; tool schemas above come from the local mock server only.")
if st.button("Discover tools now", disabled=public_demo):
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
