# MCP Integration (Phase 1 — implemented and verified for mock)

## Modes

| Mode (`MCP_MODE`) | Behaviour | Status |
|---|---|---|
| `mock` → **MOCK_MCP** | Real MCP over stdio to `mock_mcp_server.py` (subprocess, `sys.executable`, SDK `ClientSession`) | ✅ Verified (integration tests spawn the server) |
| `real` → **REAL_KEPT** | Kept server over SSE or Streamable HTTP at `KEPT_MCP_URL` | ⚠️ Implemented, **pending external verification** — no Kept endpoint/tool/auth is assumed anywhere |
| `local_json` → **LOCAL_JSON** | Reads `data/sample_meetings.json` directly | ✅ Offline dev fallback (explicitly *not* MCP) |

Legacy values `mock`/`real` remain accepted for backward compatibility.

## MCP sequence

```mermaid
sequenceDiagram
    participant App as MeetMind App
    participant SDK as MCP SDK ClientSession
    participant Srv as MCP Server (mock or Kept)
    App->>SDK: open transport (stdio / sse / streamable-http)
    SDK->>Srv: initialize
    App->>SDK: list_tools()
    SDK->>Srv: tools/list
    Srv-->>App: names + descriptions + input_schema
    App->>App: select validated tools by schema (see below)
    App->>SDK: call_tool(list, paginated args)
    Srv-->>App: meeting metadata list
    loop per meeting
        App->>SDK: call_tool(detail, {meeting_id})
        App->>SDK: call_tool(transcript, {meeting_id}) if needed
    end
    App->>App: normalize + validate + hash + store + index
    SDK->>Srv: close session/transport
```

## Tool selection (never "first tool containing 'meeting'")

1. Exact known mock names first (`list_meetings`, `get_meeting`, `get_transcript`).
2. Otherwise schema-validated roles: listing tools must have **no required
   arguments**; detail/transcript tools must declare a `meeting_id`/`id` property.
3. A candidate is only accepted if its response parses into valid meetings.
4. Pagination (`limit`/`offset`/`page`) is used only when the schema declares it.

## SDK 2.4.1 compatibility fixes (verified by inspecting installed signatures)

- `streamable_http_client(url, *, http_client=...)` has **no `headers` kwarg**.
  Auth headers are passed via `create_mcp_http_client(headers=...)` and that
  client is handed to the transport (caller-managed, closed afterwards).
- `sse_client(url, headers=...)` does accept headers directly.
- All transports yield a **2-tuple** `(read, write)` — v1 unpacked 3 and crashed.
- Tool schemas live at `tool.input_schema` (snake_case) in SDK 2.x types.
- String tool results arrive as `structured_content={"result": "<json>"}` —
  the payload parser unwraps that envelope before JSON parsing.

## Error handling

Missing URL (REAL_KEPT) → clear `MCPError` naming the missing setting ·
timeouts via `asyncio.wait_for` + session read timeouts · per-meeting detail
failures increment `failed` and never abort the whole sync · meetings without
transcripts are counted failed · embedding failure during indexing preserves
the previous index and marks meetings `failed` (retryable) · full-snapshot
modes (MOCK_MCP/LOCAL_JSON) reconcile deletions.

## Connection status (UI)

Connection page + Meetings page show: selected mode, connected/configured,
last sync time + fetched/indexed/failed counts, discovered tools with their
required args, index signature, and provider configuration (never secret values).

## Kept configuration (manual, from official Kept docs only)

```env
MCP_MODE=real
KEPT_MCP_URL=<from Kept official documentation>
KEPT_MCP_TRANSPORT=http   # or sse
KEPT_MCP_TOKEN=<if Kept uses bearer tokens — confirm officially>
```

Real Kept integration is **not verified** until a successful connection +
transcript retrieval against an actual Kept server has been observed.
