"""MCP client — three clearly separated data-source modes.

Modes (select via MCP_MODE env; legacy values still accepted):
- MOCK_MCP  (aliases: "mock", "mock_mcp"): ACTUAL MCP communication over stdio
  with the local mock MCP server (mock_mcp_server.py). This is the verified path.
- REAL_KEPT (aliases: "real", "real_kept"): Kept MCP server over SSE/HTTP.
  IMPLEMENTED BUT NOT VERIFIED — no Kept endpoint/tool names are assumed; tools
  are discovered at runtime and validated by schema + response shape before use.
- LOCAL_JSON (aliases: "local_json", "offline", "json"): explicit offline dev
  fallback reading data/sample_meetings.json directly. NOT MCP communication.

SDK notes (mcp 2.4.1, verified by inspecting installed signatures):
- streamable_http_client(url, *, http_client=...) has NO headers kwarg; auth
  headers go through create_mcp_http_client(headers=...) passed as http_client.
- sse_client(url, headers=...) DOES accept headers.
- All transports yield a 2-tuple (read_stream, write_stream) — not 3.
Tool selection never blindly executes "the first tool containing 'meeting'":
candidates are ranked by exact known names, then by input-schema validation
(no required args for listing; a meeting-id parameter for detail/transcript),
and a candidate is only accepted if its response parses into valid meetings.
"""
from __future__ import annotations
import asyncio, json, logging, sys
from pathlib import Path
from config import CONFIG, BASE_DIR, is_public_demo
from utils import normalize_meeting

log = logging.getLogger("meetmind.mcp")

class MCPError(Exception):
    pass

_ALIASES = {"mock": "MOCK_MCP", "mock_mcp": "MOCK_MCP",
            "real": "REAL_KEPT", "real_kept": "REAL_KEPT", "kept": "REAL_KEPT",
            "local_json": "LOCAL_JSON", "offline": "LOCAL_JSON", "json": "LOCAL_JSON"}

def canonical_mode(raw: str | None) -> str:
    return _ALIASES.get(str(raw or "mock").lower(), "MOCK_MCP")

def _timeout() -> float:
    try: return float(CONFIG.get("mcp_timeout", 30))
    except Exception: return 30.0

class MeetingClient:
    def __init__(self, mode: str | None = None):
        self.mode = canonical_mode(mode or CONFIG.get("mcp_mode", "mock"))
        if self.mode == "REAL_KEPT" and is_public_demo():
            # Public demo is restricted to synthetic data: a public visitor must
            # never be able to connect to a configured real Kept server.
            log.warning("PUBLIC_DEMO enabled: REAL_KEPT disallowed, using synthetic MOCK_MCP instead")
            self.mode = "MOCK_MCP"
        self._json_cache = None
        self.discovered_tools: list[dict] = []

    # ---------------- LOCAL_JSON ----------------
    def _load_json(self):
        if self._json_cache is None:
            p = Path(CONFIG["sample_meetings_path"])
            raw = json.loads(p.read_text(encoding="utf-8"))
            items = raw.get("meetings", raw) if isinstance(raw, dict) else raw
            self._json_cache = [m for m in (normalize_meeting(x, "local_json") for x in items) if m]
        return self._json_cache

    # ---------------- MCP plumbing ----------------
    def _transport_cm(self):
        """Returns an async context manager yielding (read, write) for the mode."""
        if self.mode == "MOCK_MCP":
            from mcp.client.stdio import stdio_client, StdioServerParameters
            params = StdioServerParameters(command=sys.executable,
                                           args=[str(BASE_DIR / "mock_mcp_server.py")],
                                           cwd=str(BASE_DIR))
            return stdio_client(params)
        if self.mode == "REAL_KEPT":
            if is_public_demo():
                raise MCPError("REAL_KEPT connections are disabled in PUBLIC_DEMO mode")
            url = CONFIG.get("kept_mcp_url", "")
            if not url:
                raise MCPError("MCP_MODE=real but KEPT_MCP_URL is not set. "
                               "See docs/MCP_INTEGRATION.md — real Kept values must come from Kept's official docs.")
            transport = (CONFIG.get("kept_mcp_transport") or "http").lower()
            token = CONFIG.get("kept_mcp_token", "")
            headers = {"Authorization": f"Bearer {token}"} if token else {}
            if transport == "sse":
                from mcp.client.sse import sse_client
                return sse_client(url, headers=headers or None)
            from mcp.client.streamable_http import streamable_http_client, create_mcp_http_client
            # headers are carried by a caller-managed httpx client in SDK 2.x
            return _HttpTransport(url, headers)
        raise MCPError(f"Mode {self.mode} does not use an MCP transport")

    async def _with_session(self, fn):
        from mcp import ClientSession
        async with self._transport_cm() as streams:
            read, write = streams[0], streams[1]  # 2-tuple in SDK 2.x transports
            async with ClientSession(read, write, read_timeout_seconds=_timeout()) as session:
                await session.initialize()
                return await fn(session)

    async def _discover(self, session) -> list[dict]:
        res = await session.list_tools()
        tools = []
        for t in res.tools:
            schema = getattr(t, "input_schema", None) or getattr(t, "inputSchema", None) or {}
            tools.append({"name": t.name, "description": getattr(t, "description", "") or "",
                          "required": list(schema.get("required") or []),
                          "properties": list((schema.get("properties") or {}).keys())})
        self.discovered_tools = tools
        return tools

    @staticmethod
    def _result_payload(res):
        """Extract JSON payload (list/dict/str) from a CallToolResult.

        SDK 2.x wraps string tool results as structured_content={"result": "<json>"} —
        that envelope is unwrapped (and the inner string parsed) before use."""
        structured = getattr(res, "structuredContent", None) or getattr(res, "structured_content", None)
        if isinstance(structured, dict) and set(structured.keys()) == {"result"}:
            v = structured["result"]
            if isinstance(v, str):
                try: return json.loads(v)
                except Exception: return v
            return v
        if structured is not None:
            return structured
        texts = []
        for block in getattr(res, "content", []) or []:
            txt = getattr(block, "text", None)
            if txt: texts.append(txt)
        if not texts: return None
        joined = "\n".join(texts).strip()
        try: return json.loads(joined)
        except Exception: return joined

    @staticmethod
    def _as_meeting_dicts(payload, source_mode: str) -> list[dict]:
        items = payload if isinstance(payload, list) else ([payload] if isinstance(payload, dict) else [])
        out = []
        for it in items:
            if isinstance(it, dict):
                m = normalize_meeting(it, source_mode)
                if m: out.append(m)
        return out

    def _select_tools(self, tools: list[dict]):
        """Validated role assignment. Returns (list_tool, detail_tool, transcript_tool)."""
        def exact(names):
            for n in names:
                for t in tools:
                    if t["name"] == n: return t
            return None
        list_tool = exact(["list_meetings", "listMeetings"]) or next(
            (t for t in tools if not t["required"] and any(k in t["name"].lower() for k in ("list", "search", "get", "fetch"))), None)
        detail_tool = exact(["get_meeting", "getMeeting"]) or next(
            (t for t in tools if any(p in ("meeting_id", "id") for p in t["properties"])
             and "transcript" not in t["name"].lower()), None)
        transcript_tool = exact(["get_transcript", "getTranscript"]) or next(
            (t for t in tools if "transcript" in t["name"].lower()), None)
        return list_tool, detail_tool, transcript_tool

    async def _fetch_mcp(self) -> tuple[list[dict], int]:
        """Full MCP workflow: connect -> initialize -> discover -> select ->
        list (with pagination if schema supports it) -> per-meeting detail/
        transcript -> normalise. Returns (meetings, failed_count)."""
        async def run(session):
            tools = await self._discover(session)
            list_tool, detail_tool, transcript_tool = self._select_tools(tools)
            if not list_tool:
                raise MCPError(f"No validated meeting-listing tool among discovered tools: {[t['name'] for t in tools]}")
            source = "mock_mcp" if self.mode == "MOCK_MCP" else "real_kept"
            metas: list[dict] = []
            page_params = [p for p in ("limit", "offset", "page") if p in list_tool["properties"]]
            offset, page_no = 0, 0
            while page_no < 50:
                args = {}
                if "limit" in page_params: args["limit"] = 100
                if "offset" in page_params: args["offset"] = offset
                if "page" in page_params: args["page"] = page_no
                res = await session.call_tool(list_tool["name"], args)
                batch = self._as_meeting_dicts(self._result_payload(res), source)
                if not batch: break
                metas.extend(batch)
                if not page_params or len(batch) < (100 if "limit" in page_params else 10**9):
                    break
                offset += len(batch); page_no += 1
            meetings, failed = [], 0
            for meta in metas:
                mid = meta["meeting_id"]
                full = meta
                try:
                    if detail_tool:
                        arg_name = "meeting_id" if "meeting_id" in detail_tool["properties"] else "id"
                        payload = self._result_payload(await session.call_tool(detail_tool["name"], {arg_name: mid}))
                        got = self._as_meeting_dicts(payload, source)
                        if got: full = got[0]
                    if (not full.get("transcript")) and transcript_tool:
                        arg_name = "meeting_id" if "meeting_id" in transcript_tool["properties"] else "id"
                        payload = self._result_payload(await session.call_tool(transcript_tool["name"], {arg_name: mid}))
                        if isinstance(payload, str) and payload.strip():
                            from utils import parse_transcript
                            full = dict(full)
                            full["segments"] = parse_transcript(payload)
                            from utils import segments_to_text
                            full["transcript"] = segments_to_text(full["segments"])
                except MCPError:
                    raise
                except Exception as e:
                    log.warning("MCP detail fetch failed for %s: %s", mid, e); failed += 1; continue
                if not full.get("transcript"):
                    failed += 1; continue
                meetings.append(full)
            return meetings, failed
        return await asyncio.wait_for(self._with_session(run), timeout=_timeout() + 60)

    async def _discover_only(self):
        async def run(session):
            return await self._discover(session)
        return await asyncio.wait_for(self._with_session(run), timeout=_timeout())

    # ---------------- public API ----------------
    def discover_tools(self) -> list[dict]:
        if self.mode == "LOCAL_JSON":
            return []
        if is_public_demo() and self.mode == "REAL_KEPT":
            raise MCPError("REAL_KEPT discovery is disabled in PUBLIC_DEMO mode")
        return asyncio.run(self._discover_only())

    def status(self, db=None) -> dict:
        base = {"mode": self.mode, "tools": self.discovered_tools}
        if self.mode == "LOCAL_JSON":
            try:
                n = len(self._load_json())
                base.update(connected=True, label="Local JSON fallback (offline, not MCP)", available_meetings=n)
            except Exception as e:
                base.update(connected=False, label=f"Local JSON error: {e}", available_meetings=0)
            return base
        if self.mode == "MOCK_MCP":
            server_ok = (BASE_DIR / "mock_mcp_server.py").exists()
            n = db.meeting_count(synthetic_only=is_public_demo()) if db else 0
            base.update(connected=server_ok, label="Mock MCP server (stdio, synthetic data)",
                        available_meetings=n or len(self._load_json()) if server_ok else 0)
            return base
        # REAL_KEPT
        url_set = bool(CONFIG.get("kept_mcp_url"))
        base.update(connected=url_set, label="Real Kept MCP (UNVERIFIED)" if url_set else "Real Kept — KEPT_MCP_URL not configured",
                    available_meetings=0)
        return base

    def list_meetings(self) -> list[dict]:
        if self.mode == "LOCAL_JSON":
            return self._load_json()
        meetings, _failed = asyncio.run(self._fetch_mcp())
        return meetings

    def get_meeting(self, meeting_id: str):
        for m in self.list_meetings():
            if m["meeting_id"] == meeting_id: return m
        return None

    def search_meetings(self, query: str):
        q = (query or "").lower()
        return [m for m in self.list_meetings()
                if q in m["title"].lower() or q in m["transcript"].lower() or q in m["summary"].lower()]

    def sync_meetings(self, db, vector_store=None) -> dict:
        """Fetch -> validate -> upsert (pending) -> index changed (indexed/failed)
        -> reconcile deletions for full-snapshot modes -> log sync."""
        import rag as rag_mod
        if is_public_demo() and self.mode == "REAL_KEPT":
            raise MCPError("REAL_KEPT synchronization is disabled in PUBLIC_DEMO mode")
        fetched_all = self.list_meetings()
        failed = 0
        from insights import enrich_meeting
        valid = []
        for m in fetched_all:
            if not (m.get("meeting_id") and m.get("title") and m.get("transcript")):
                failed += 1; continue
            valid.append(enrich_meeting(m))  # heuristic rows only when source gave none
        changed = []
        for m in valid:  # upsert sets 'pending' only for new/changed meetings
            if db.upsert_meeting(m):
                changed.append(m)
        indexed_chunks = 0
        if changed:
            try:
                for m in changed: db.set_indexing_status(m["meeting_id"], "processing")
                idx = rag_mod.index_meetings(changed, store=vector_store)
                indexed_chunks = idx.get("chunks", 0)
                for m in changed: db.set_indexing_status(m["meeting_id"], "indexed")
            except Exception as e:
                log.warning("Indexing failed (meetings preserved, old index kept): %s", e)
                for m in changed: db.set_indexing_status(m["meeting_id"], "failed")
                failed += len(changed)
                try: db.log_sync(self.mode, "failed", len(valid), 0, failed, str(e)[:400])
                except Exception: pass
                raise
        # reconciliation: full-snapshot modes remove meetings absent from source
        removed = 0
        if self.mode in ("MOCK_MCP", "LOCAL_JSON"):
            keep = {m["meeting_id"] for m in valid}
            for existing in db.list_meetings():
                if existing["meeting_id"] not in keep and existing.get("source_mode") in ("mock", "mock_mcp", "local_json"):
                    db.delete_meeting(existing["meeting_id"])
                    if vector_store: vector_store.delete_meeting(existing["meeting_id"])
                    removed += 1
        try: db.log_sync(self.mode, "success", len(valid), len(changed), failed, f"removed={removed}")
        except Exception: pass
        return {"fetched": len(valid), "new_or_changed": len(changed), "indexed_chunks": indexed_chunks,
                "failed": failed, "removed": removed, "mode": self.mode}

class _HttpTransport:
    """Streamable-HTTP transport with caller-managed httpx client (SDK 2.x way
    to pass auth headers). Yields a 2-tuple (read, write)."""
    def __init__(self, url: str, headers: dict):
        self.url, self.headers = url, headers
    async def __aenter__(self):
        from mcp.client.streamable_http import streamable_http_client, create_mcp_http_client
        self._http = create_mcp_http_client(headers=self.headers or None, timeout=_timeout())
        self._cm = streamable_http_client(self.url, http_client=self._http)
        streams = await self._cm.__aenter__()
        return streams
    async def __aexit__(self, *exc):
        await self._cm.__aexit__(*exc)
        await self._http.aclose()
