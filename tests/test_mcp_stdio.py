import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import pytest
from mcp_client import MeetingClient, MCPError, canonical_mode

def test_mode_canonicalisation():
    assert canonical_mode("mock") == "MOCK_MCP"
    assert canonical_mode("mock_mcp") == "MOCK_MCP"
    assert canonical_mode("real") == "REAL_KEPT"
    assert canonical_mode("local_json") == "LOCAL_JSON"
    assert canonical_mode("anything-else") == "MOCK_MCP"

def test_real_stdio_tool_discovery():
    """ACTUAL MCP communication: spawns mock_mcp_server.py over stdio."""
    tools = MeetingClient(mode="mock").discover_tools()
    names = {t["name"] for t in tools}
    assert {"list_meetings", "get_meeting", "get_transcript", "search_meetings"} <= names
    detail = next(t for t in tools if t["name"] == "get_meeting")
    assert "meeting_id" in detail["required"]  # schema inspected, not guessed

def test_real_stdio_list_meetings_with_transcripts():
    ms = MeetingClient(mode="mock").list_meetings()
    assert len(ms) >= 15
    assert all(m["transcript"] and m["segments"] for m in ms)
    first = next(m for m in ms if m["meeting_id"] == "M01")
    assert first["segments"][0]["timestamp"] == "09:00"

def test_local_json_mode_is_explicit_fallback():
    ms = MeetingClient(mode="local_json").list_meetings()
    assert len(ms) >= 15 and ms[0]["source_mode"] == "local_json"

def test_real_kept_without_url_errors_clearly():
    import config
    orig = config.CONFIG["kept_mcp_url"]
    config.CONFIG["kept_mcp_url"] = ""
    try:
        with pytest.raises(MCPError, match="KEPT_MCP_URL"):
            MeetingClient(mode="real_kept").list_meetings()
    finally:
        config.CONFIG["kept_mcp_url"] = orig
