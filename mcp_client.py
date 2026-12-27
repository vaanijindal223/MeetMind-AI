"""MCP client: mock mode (synthetic data) + real Kept mode (configured endpoint).

Real-mode tool names are NOT assumed: the client discovers tools via MCP
`list_tools` at connection time. Configure KEPT_MCP_URL / KEPT_MCP_TRANSPORT
once Kept's official MCP documentation is available. Until then mock mode is
the verified path.
"""
from __future__ import annotations
import json, logging
from pathlib import Path
from config import CONFIG, BASE_DIR
from utils import normalize_meeting

log = logging.getLogger("meetmind.mcp")

class MCPError(Exception):
    pass

class MeetingClient:
    """Single abstraction used by the app for both mock and real modes."""
    def __init__(self, mode: str | None = None):
        self.mode = (mode or CONFIG["mcp_mode"]).lower()
        self._mock_data = None

    # ---- mock ----
    def _load_mock(self):
        if self._mock_data is None:
            p = Path(CONFIG["sample_meetings_path"])
            raw = json.loads(p.read_text(encoding="utf-8"))
            items = raw.get("meetings", raw) if isinstance(raw, dict) else raw
            self._mock_data = [normalize_meeting(m, "mock") for m in items]
            self._mock_data = [m for m in self._mock_data if m]
        return self._mock_data

    # ---- real (discovery-based, no invented endpoints) ----
    async def _real_list_meetings(self):
        """Connect via MCP SDK, discover tools, call the first plausible listing tool.
        Raises MCPError with guidance if unconfigured/unreachable — never guesses silently."""
        if not CONFIG["kept_mcp_url"]:
            raise MCPError("MCP_MODE=real but KEPT_MCP_URL is not set. See README 'Real Kept MCP setup'.")
        try:
            from mcp import ClientSession
            from mcp.client.sse import sse_client
            try:
                from mcp.client.streamable_http import streamablehttp_client  # mcp 1.x
            except ImportError:
                from mcp.client.streamable_http import streamable_http_client as streamablehttp_client  # mcp 2.x
        except ImportError as e:
            raise MCPError(f"MCP SDK not installed: {e}. Run: pip install -r requirements.txt")
        transport = (CONFIG["kept_mcp_transport"] or "http").lower()
        headers = {"Authorization": f"Bearer {CONFIG['kept_mcp_token']}"} if CONFIG["kept_mcp_token"] else {}
        try:
            if transport == "sse":
                ctx = sse_client(CONFIG["kept_mcp_url"], headers=headers or None)
            else:
                ctx = streamablehttp_client(CONFIG["kept_mcp_url"], headers=headers or None)
            async with ctx as (read, write, _):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    tools = await session.list_tools()
                    names = [t.name for t in tools.tools]
                    log.info("Kept MCP tools discovered: %s", names)
                    # Try tools in discovery order whose name suggests listing/searching meetings.
                    # This is runtime discovery, not a hardcoded assumption about Kept.
                    candidates = [n for n in names if any(k in n.lower() for k in ("list", "search", "meeting"))]
                    if not candidates:
                        raise MCPError(f"No meeting listing tool found among discovered tools: {names}")
                    results = []
                    for name in candidates[:1]:
                        res = await session.call_tool(name, {})
                        for block in res.content:
                            text = getattr(block, "text", "")
                            if text:
                                try: results.extend(json.loads(text) if text.strip().startswith("[") else [json.loads(text)])
                                except Exception: pass
                    return [normalize_meeting(m, "real") for m in results if normalize_meeting(m, "real")]
        except MCPError:
            raise
        except Exception as e:
            raise MCPError(f"Real Kept MCP connection failed: {e}")

    # ---- public API ----
    def status(self) -> dict:
        if self.mode == "mock":
            try:
                n = len(self._load_mock())
                return {"mode": "mock", "connected": True, "label": "Synthetic mock data", "meetings": n}
            except Exception as e:
                return {"mode": "mock", "connected": False, "label": f"Mock error: {e}", "meetings": 0}
        return {"mode": "real", "connected": bool(CONFIG["kept_mcp_url"]),
                "label": "Real Kept (unverified)" if CONFIG["kept_mcp_url"] else "Real Kept — not configured", "meetings": 0}

    def list_meetings(self) -> list[dict]:
        if self.mode == "mock":
            return self._load_mock()
        import asyncio
        return asyncio.run(self._real_list_meetings())

    def get_meeting(self, meeting_id: str):
        for m in self.list_meetings():
            if m["meeting_id"] == meeting_id: return m
        return None

    def search_meetings(self, query: str):
        q = (query or "").lower()
        return [m for m in self.list_meetings()
                if q in m["title"].lower() or q in m["transcript"].lower() or q in m["summary"].lower()]

    def sync_meetings(self, db, vector_store=None) -> dict:
        """Fetch -> normalize -> save (dedup by hash) -> index new/changed. Returns stats."""
        import rag as rag_mod
        meetings = self.list_meetings()
        added = changed = 0
        to_index = []
        for m in meetings:
            is_new = db.upsert_meeting(m)
            if is_new:
                to_index.append(m); added += 1
        idx = rag_mod.index_meetings(to_index, store=vector_store) if to_index else {"chunks": 0}
        return {"fetched": len(meetings), "new_or_changed": added, "indexed_chunks": idx.get("chunks", 0),
                "mode": self.mode}
