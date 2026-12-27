"""Local mock MCP server (official Python MCP SDK) serving synthetic meetings.

Run:  python mock_mcp_server.py   (stdio transport)
Tools exposed here are MOCK capabilities only — not Kept tool names.
"""
from __future__ import annotations
import json
from pathlib import Path

try:
    from mcp.server.fastmcp import FastMCP as _Server  # mcp 1.x
except ImportError:
    try:
        from mcp.server.mcpserver import MCPServer as _Server  # mcp 2.x (FastMCP renamed)
    except ImportError:
        raise SystemExit("MCP SDK not installed. Run: pip install -r requirements.txt")

mcp = _Server("meetmind-mock")
DATA = Path(__file__).resolve().parent / "data" / "sample_meetings.json"

def _load():
    raw = json.loads(DATA.read_text(encoding="utf-8"))
    return raw.get("meetings", raw) if isinstance(raw, dict) else raw

@mcp.tool()
def list_meetings() -> str:
    """List synthetic meetings (id, title, date)."""
    return json.dumps([{"meeting_id": m["meeting_id"], "title": m["title"], "date": m["date"]} for m in _load()])

@mcp.tool()
def get_meeting(meeting_id: str) -> str:
    """Retrieve one synthetic meeting by id."""
    for m in _load():
        if m["meeting_id"] == meeting_id:
            return json.dumps(m)
    return json.dumps({"error": "meeting not found"})

@mcp.tool()
def get_transcript(meeting_id: str) -> str:
    """Retrieve transcript for a synthetic meeting."""
    for m in _load():
        if m["meeting_id"] == meeting_id:
            return m["transcript"] if isinstance(m["transcript"], str) else json.dumps(m["transcript"])
    return ""

@mcp.tool()
def search_meetings(query: str) -> str:
    """Search synthetic meetings by keyword."""
    q = query.lower()
    hits = [m for m in _load() if q in m["title"].lower() or q in json.dumps(m).lower()]
    return json.dumps([{"meeting_id": m["meeting_id"], "title": m["title"], "date": m["date"]} for m in hits])

if __name__ == "__main__":
    mcp.run()
