import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from mcp_client import MeetingClient, MCPError
import pytest

def test_mock_status():
    c = MeetingClient(mode="mock")  # legacy alias -> canonical MOCK_MCP
    s = c.status()
    assert s["mode"] == "MOCK_MCP" and s["connected"] and s["available_meetings"] >= 15

def test_mock_list_and_search():
    c = MeetingClient(mode="mock")
    meetings = c.list_meetings()
    assert len(meetings) >= 15
    assert all(m["meeting_id"] and m["transcript"] for m in meetings)
    hits = c.search_meetings("deployment")
    assert hits

def test_cross_meeting_story():
    c = MeetingClient(mode="mock")
    by_id = {m["meeting_id"]: m for m in c.list_meetings()}
    assert "December 20" in by_id["M01"]["transcript"]
    assert "December 25" in by_id["M08"]["transcript"]
    assert "December 30" in by_id["M15"]["transcript"]

def test_real_mode_without_url_errors():
    c = MeetingClient(mode="real")
    # ensure URL empty for this test
    import config
    orig = config.CONFIG["kept_mcp_url"]
    config.CONFIG["kept_mcp_url"] = ""
    try:
        with pytest.raises(MCPError):
            c.list_meetings()
    finally:
        config.CONFIG["kept_mcp_url"] = orig

def test_sync_dedup(tmp_path):
    from database import Database
    from rag import VectorStore
    db = Database(str(tmp_path / "sync.db"))
    store = VectorStore(str(tmp_path / "chroma"))
    c = MeetingClient(mode="mock")
    s1 = c.sync_meetings(db, vector_store=store)
    assert s1["fetched"] >= 15 and s1["new_or_changed"] >= 15
    s2 = c.sync_meetings(db, vector_store=store)
    assert s2["new_or_changed"] == 0  # duplicates prevented
