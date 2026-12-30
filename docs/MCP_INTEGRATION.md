# MCP Integration — MeetMind AI (final verified revision, 2026-12-30)

Verified against `mcp_client.py`, `mock_mcp_server.py`, `config.py`, `rag.py`, `pages/5_Connection.py`, `tests/test_mcp.py`, `tests/test_mcp_stdio.py`, and `tests/test_public_demo_security.py`.

**Status in one line:** Mock MCP integration verified through actual MCP communication. Real Kept integration implemented but pending official access and end-to-end verification.

---

## 1. Modes (`MCP_MODE`)

| Mode value | Internal mode | Behaviour | Status |
|---|---|---|---|
| `mock` | `MOCK_MCP` | Real MCP over **stdio** to `mock_mcp_server.py` (subprocess, `sys.executable`, SDK `ClientSession`) | ✅ Verified — integration tests spawn the actual server process |
| `real` | `REAL_KEPT` | Kept server over Streamable HTTP or SSE at `KEPT_MCP_URL` | ⚠️ Implemented, **pending external verification** — no Kept endpoint/tool/auth is invented or assumed anywhere |
| `local_json` | `LOCAL_JSON` | Reads `data/sample_meetings.json` directly | ✅ Offline dev fallback — explicitly **not** MCP |

`MeetingClient` exposes `status()` with labels used by the UI (`Data source: **MOCK_MCP** — ...`). In `PUBLIC_DEMO=true`, `MeetingClient.__init__` coerces `REAL_KEPT` → `MOCK_MCP` and records the reason, so a public instance never attempts to contact a real Kept server (see §6).

---

## 2. MCP sequence (mock verified path)

```mermaid
sequenceDiagram
    participant App as MeetMind App (MeetingClient)
    participant SDK as MCP SDK ClientSession
    participant Srv as MCP Server (mock_mcp_server.py or Kept)
    App->>SDK: open transport (stdio for mock; sse or streamable-http for real)
    SDK->>Srv: initialize
    App->>SDK: list_tools()
    SDK->>Srv: tools/list
    Srv-->>App: names + descriptions + input_schema
    App->>App: _select_tools: exact mock names first, else schema-validated roles
    App->>SDK: call_tool(list tool, paginated args only if schema declares them)
    Srv-->>App: meeting metadata list (possibly {structured_content: {result: json-string}})
    loop per meeting (bounded by fetched list)
        App->>SDK: call_tool(detail tool, {meeting_id})
        App->>SDK: call_tool(transcript tool, {meeting_id}) when needed
        Srv-->>App: meeting detail / transcript
    end
    App->>App: normalise + validate mandatory fields + hash + SQLite upsert + enrichment + index
    SDK->>Srv: close session/transport
```

---

## 3. Tool discovery and selection (`_select_tools`)

The client never picks "the first tool whose name contains meeting". After `list_tools()`:

1. **Exact known names first:** `list_meetings` / `listMeetings`, `get_meeting` / `getMeeting`, `get_transcript` / `getTranscript`.
2. **Otherwise schema-validated roles** using each tool's `input_schema` (SDK 2.x snake_case attribute, with `inputSchema` fallback):
   - listing tool fallback: declares **no required arguments** and its name contains `list`, `search`, `get` or `fetch`;
   - detail tool fallback: declares a `meeting_id` or `id` property and its name does not contain `transcript`;
   - transcript tool fallback: its name contains `transcript`.
3. If no list tool survives validation, `_fetch_mcp` raises `MCPError` naming the discovered tool names. A returned item is used only if `_as_meeting_dicts`/`normalize_meeting` yields a valid meeting with `meeting_id`, `title` and a non-empty transcript; otherwise it is counted as `failed`.
4. **Pagination** (`limit` / `offset` / `page`) is applied only when the list tool's schema declares the parameter; the loop is capped at **50 pages** with `limit=100` per page and stops early when a batch is shorter than 100 (or when no page parameter exists).
5. **Payload unwrapping (`_result_payload`):** SDK 2.4.1 can wrap string tool results as `structured_content = {"result": "<json string>"}`; the parser unwraps that envelope (parsing the inner JSON string), returns any other structured dict as-is, and otherwise joins the `content` text blocks and parses JSON from them (falling back to the raw string).

Mock server tools (`mock_mcp_server.py`, built with the SDK 2.x `MCPServer` / FastMCP API):
`list_meetings`, `get_meeting`, `get_transcript`, `search_meetings`. The Connection page shows the discovered tools and their required arguments.

---

## 4. SDK 2.4.1 compatibility details (verified against installed signatures)

- `streamable_http_client(url, *, http_client=...)` has **no** `headers` keyword. Auth headers go through `create_mcp_http_client(headers=...)`, and that client is handed to the transport (caller-managed and closed afterwards).
- `sse_client(url, headers=...)` **does** accept headers directly.
- Every transport yields a **2-tuple** `(read, write)` stream pair (older code unpacked 3 values and crashed).
- Tool schemas live at `tool.input_schema` (snake_case) in SDK 2.x types.
- Tool results can arrive as `structured_content={"result": ...}` (see §3).
- Timeouts: connect/list calls use `_timeout()` (`MCP_TIMEOUT_SEC`, default 30 s); detail/transcript fetches use `_timeout() + 60` s; async calls are bounded with `asyncio.wait_for`.

---

## 5. Synchronisation semantics

`MeetingClient.sync_meetings(self, db, vector_store=None) -> dict` (called by `app.py` and `pages/1_Meetings.py`):

1. Fetch the meeting list (paginated if supported), then per-meeting detail and transcript. A failure on one meeting increments `failed` and continues; a meeting with no usable transcript counts as failed and is not aborted into a whole-sync failure.
2. Normalise each meeting: `meeting_id`, `title`, `date`, `participants`, `project`, `transcript`, structured `segments` (from `utils.parse_transcript` when the source provides transcript text/segments), source fields; validate mandatory fields.
3. Compute `meeting_change_hash`; `db.upsert_meeting` skips unchanged meetings and replaces changed ones (clearing child rows and setting `indexing_status='pending'`).
4. `insights.enrich_meeting` runs heuristic extraction **only** when the fetched meeting has none of `decisions` / `action_items` / `risks`.
5. `rag.ensure_indexed` (or indexing pass) chunks and embeds changed meetings. **Embed-first:** all embeddings for the batch are computed before any collection reset/delete/upsert. If embedding fails, the previous vectors remain intact, and the failed meetings are marked `failed` (retryable) — `space_changed` collection reset happens only after a successful embed.
6. **Full-snapshot reconciliation** (`MOCK_MCP` / `LOCAL_JSON` only; never `REAL_KEPT`): DB meetings absent from the fetched snapshot are deleted from SQLite and the vector store **only if** their `source_mode` is one of `mock`, `mock_mcp`, `local_json` (checked in `mcp_client.py`). Non-synthetic rows (`real`, `real_kept`, `kept`) are never deleted.
7. **Sync log:** `db.log_sync(self.mode, "success", len(valid), len(changed), failed, f"removed={removed}")` on success, or `db.log_sync(self.mode, "failed", len(valid), 0, failed, str(e)[:400])` on a fatal error.
   - **`sync_logs.indexed` is `len(changed)` — the number of new or changed meetings, not chunks.** `detail` is truncated to 500 chars by `log_sync`.
   - The returned dict has keys `fetched`, `new_or_changed` (same value as `len(changed)`), `indexed_chunks` (chunks written this sync), `failed`, `removed`, `mode`.
   - The Meetings page toast prints `Fetched {fetched}, new/changed {new_or_changed}, indexed {indexed_chunks} chunks, failed {failed}, removed {removed}.`; the sidebar `Last sync:` line and the Monitoring sync caption show `sync_logs.indexed` (meetings).

A second identical sync therefore fetches 16 meetings, changes 0, writes 0 chunks, and logs `indexed=0` (tested).

---

## 6. `PUBLIC_DEMO=true` lockdowns

`is_public_demo()` is true when `CONFIG["public_demo"]` is set or the current environment variable `PUBLIC_DEMO` is truthy (`1/true/yes/on`). When true:

- **Coercion:** `MeetingClient.__init__` turns a requested `REAL_KEPT` into `MOCK_MCP` (recorded in status), so the public app only ever talks to the local stdio mock server and the synthetic JSON.
- **Raise guards:** three `MCPError` gates — in transport setup, tool discovery and sync — refuse `REAL_KEPT` even if a client object was somehow constructed in real mode.
- **Connection page:** the `Discover tools now` button is `disabled=public_demo`. Because the mock server is local, the page still lists the local mock tools: on load, when no tools have been discovered yet and the effective mode is `MOCK_MCP`, discovery runs automatically against the local mock server; the caption reads `Manual discovery button is disabled in public demo; tool schemas above come from the local mock server only.`
- **Reconciliation:** deletion is restricted to `source_mode in ("mock", "mock_mcp", "local_json")`; non-synthetic rows are never removed.
- **Synthetic-only data path:** `rag.index_meetings` skips private meetings (`source_mode` in `real`, `real_kept`, `kept`); `retrieve_context` filters those chunks out before ranking; `Database.meeting_count(synthetic_only=True)` and the Insights builders / Overview metrics use `_syn()` = `is_public_demo()`.
- **Admin UI actions disabled:** Meetings `Synchronize meetings` and `Rebuild index`; Evaluation `Run evaluation`; Connection `Discover tools now`. The app still auto-syncs on boot (`ensure_synced`) from the configured mock source and auto-builds the index (`ensure_indexed`).
- **No real secret is displayed:** Connection shows only booleans such as `Gemini API key configured: True/False (value never shown)` and `Kept MCP URL configured: True/False · Transport: ...`.

All of this is covered by `tests/test_public_demo_security.py` — 7 public-demo/isolation tests plus 4 live-action rate-limit tests (chat 12/min per session + 30/min app-wide; summary 3/min per session + 12/min app-wide; only when `is_live()`; in-process single replica; denied requests do not consume quota or persist) — and was observed in a real-browser `PUBLIC_DEMO=true` run with a deliberately bogus `KEPT_MCP_URL` (no real endpoint was contacted). The deployed public demo (https://meetmind-ai-app.streamlit.app/, after the maintainer's Secrets update and Reboot) likewise showed `Public demo mode: True`, `Selected data source: MOCK_MCP`, 4 mock MCP tools discovered via stdio, 16 synthetic meetings indexed, and the admin buttons disabled (`Synchronize meetings`, `Rebuild index`, `Run evaluation`, `Discover tools now`).

---

## 7. Error handling matrix

| Situation | Behaviour |
|---|---|
| `REAL_KEPT` but `KEPT_MCP_URL` missing | Clear `MCPError` naming the missing setting |
| `PUBLIC_DEMO=true` and real mode requested | Coerced to `MOCK_MCP`; `MCPError` guard on any direct real-mode transport/discovery/sync attempt |
| Transport / initialize / list_tools failure | `MCPError` with context; no partial DB writes before validation |
| Timeout | Bounded by `_timeout()` (+60 s for detail/transcript fetches) and `asyncio.wait_for`; counts as failure |
| Per-meeting detail/transcript failure | Increments `failed`, continues remaining meetings; failed meeting not indexed |
| Meeting without transcript | Counted failed, not silently stored as an indexed empty meeting |
| Embedding failure during indexing | Embed-first: old vectors preserved; meetings marked `failed` (retryable); no collection reset |
| Indexing exception during sync | Changed meetings marked `failed`, `sync_logs` row with `status="failed"`, `indexed=0`, `detail` = first 400 chars of the error, exception re-raised to the caller (old index preserved because embedding happens before any reset) |
| Fatal sync error before indexing | Exception propagates; no `success` log row is written |
| Mock server crash / SDK mismatch | Surfaced as `MCPError`/test failure; `tests/test_mcp_stdio.py` spawns the real server to catch SDK regressions |

---

## 8. Connection page (read-only status)

`pages/5_Connection.py` shows: `Selected data source`, `Label`, `Connected/configured`, `Meetings available/indexed`, `Last synchronization`, `Gemini API key configured: {bool} (value never shown)`, `Configured Gemini models ...`, `Active Gemini client`, `Kept MCP URL configured: {bool} · Transport: ...`, `Public demo mode`, `Index signature ...`, and the **MCP tool discovery** section.

---

## 9. Real Kept configuration (manual, official documentation only)

```env
MCP_MODE=real
KEPT_MCP_URL=<from Kept official documentation>
KEPT_MCP_TRANSPORT=http   # or sse
KEPT_MCP_TOKEN=<only if Kept officially uses bearer tokens>
```

No Kept endpoint, tool name, or schema is assumed in code: `REAL_KEPT` relies entirely on runtime tool discovery, schema-validated role selection, and payload validation. Use `PUBLIC_DEMO=false` locally for any real-mode check. Real Kept is **not verified** until a successful connection + transcript retrieval against an actual Kept server has been observed. **Mock MCP integration verified through actual MCP communication. Real Kept integration implemented but pending official access and end-to-end verification.**
