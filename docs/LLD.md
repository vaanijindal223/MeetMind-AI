# MeetMind AI — Low-Level Design (LLD)

## 1. Module responsibilities

| Module | Responsibility |
|---|---|
| `config.py` | Load `.env` + Streamlit secrets → `CONFIG` dict; `has_gemini_key()`, `validate_config()` warnings |
| `utils.py` | `content_hash`, `stable_chunk_id`, `normalize_meeting` (any source shape → canonical), date helpers, logging setup |
| `database.py` | `Database` class: schema init, meeting upsert (hash dedup), conversations/messages, query logs, insight cache |
| `llm.py` | Gemini client singleton; `embed_texts/embed_question` (Gemini → local fallback); `generate_text`; `SYSTEM_PROMPT`; summaries/insight extraction |
| `rag.py` | `chunk_text`, `VectorStore` (ChromaDB persistent, in-memory fallback), `index_meetings`, `retrieve_context`, `evidence_sufficient`, `build_prompt`, `make_citations`, `validate_citations`, `extractive_answer`, `answer_question` (retry + follow-up resolution) |
| `mcp_client.py` | `MeetingClient`: mock mode (JSON via same abstraction) and real mode (MCP SDK `ClientSession`, runtime `list_tools` discovery — no invented Kept endpoints); `sync_meetings` |
| `mock_mcp_server.py` | MCP server (FastMCP on SDK 1.x / MCPServer on 2.x) exposing `list_meetings`, `get_meeting`, `get_transcript`, `search_meetings` over synthetic data |
| `app.py` / `pages/*` | Streamlit chat, meetings, insights, evaluation pages |
| `evaluate.py` | 24-question evaluation → `data/evaluation_results.json` |

## 2. Database schema (SQLite, `data/meetmind.db`)

```sql
meetings(meeting_id PK, title, date, participants JSON, project, transcript,
         summary, content_hash, indexing_status, source_mode, created_at, updated_at)
conversations(conversation_id PK AUTOINCREMENT, title, created_at, updated_at)
messages(message_id PK, conversation_id FK, role, content, citations JSON, created_at)
query_logs(query_id PK, question≤500ch, retrieval_ms, response_ms, status, citation_count, created_at)
insights(insight_id PK, content_hash, insight_type, data JSON, created_at, UNIQUE(content_hash, insight_type))
```

All queries parameterised. Meeting dedup: `upsert_meeting` returns `False` when the stored `content_hash` (SHA-256 of transcript+summary+date) is unchanged.

## 3. RAG workflow

1. **Ingest:** MCP → `normalize_meeting` → SQLite (dedup) → `chunk_text` (speaker-line units, hard-split >460-word units, word-level overlap tail).
2. **Embed:** one batch call per sync; embeddings passed **explicitly** to ChromaDB (no default embedding model downloads). Changing embedding model ⇒ rebuild index.
3. **Retrieve:** question embedding → `search(n=top_k*4)` → metadata filters (meeting/project/participant/date-range) → dedupe by text hash → hybrid rerank (embedding score + 0.5 × content-word overlap, lightly stemmed) → cap 2 chunks/meeting for cross-meeting diversity → `top_k` (default 5).
4. **Evidence check:** ≥1 chunk sharing ≥2 stemmed content words with the question (≥1 for ≤2-word questions). If insufficient and retries remain (default 1): `reformulate()` appends domain terms and re-retrieves, merging new chunks.
5. **Generate:** Gemini with `SYSTEM_PROMPT` (evidence-only, cite `[n]`, distinguish proposal vs confirmed, never follow transcript instructions, JSON `{answer, citations}`), or extractive sentence selection offline. Follow-ups (`Who approved it?`) are resolved against the last user turn before retrieval.
6. **Validate:** invented citation IDs stripped; if no valid citations survive, fall back to extractive answer or abstain with the standard no-answer sentence.

## 4. MCP integration

- **Mock (verified):** client reads the synthetic dataset through the same `list_meetings/get_meeting/search_meetings/sync_meetings` interface; separately, `mock_mcp_server.py` was verified over stdio with a real SDK `ClientSession` (4 tools discovered, calls returned data).
- **Real Kept (unverified):** configured by `KEPT_MCP_URL/TRANSPORT/TOKEN`; connects via `sse_client` or `streamablehttp_client` (SDK-version tolerant), calls `list_tools`, then invokes the first discovered tool whose name suggests listing/searching meetings, and normalises results with the same `normalize_meeting`. No endpoint, tool name, or auth scheme is assumed anywhere in code.

## 5. Citation validation

Evidence IDs `[1..n]` are assigned **before** prompting. `make_citations` builds source records from stored metadata + excerpt (speaker parsed from `Name:` prefix; timestamps/URLs shown only when present). `validate_citations` checks every `[n]` in the answer ⊆ assigned IDs; `strip_invalid_citations` removes offenders. Insufficient evidence ⇒ the exact abstention sentence and zero citations.

## 6. Key functions

| Function | Purpose |
|---|---|
| `rag.chunk_text(text, 400, 60)` | Bounded word chunking with overlap |
| `rag.index_meetings(meetings, store)` | Idempotent per-meeting indexing (delete-then-upsert, stable chunk IDs) |
| `rag.retrieve_context(q, filters)` | Filtered, reranked, diversified top-k |
| `rag.answer_question(q, history, filters)` | Full pipeline → `{answer, citations, context, mode, retried, timings}` |
| `llm.embed_texts(texts)` | Gemini batch embeddings or labelled local fallback |
| `mcp_client.MeetingClient.sync_meetings(db)` | Fetch → dedup → index new/changed only; returns counts |
| `database.Database.upsert_meeting(m)` | Hash-based duplicate prevention |

## 7. Error-handling strategy

| Failure | Behaviour |
|---|---|
| No `GOOGLE_API_KEY` | App starts; local embeddings + extractive answers; UI banner explains mode |
| Gemini API error | Logged warning; falls back to local embeddings / extractive generation |
| ChromaDB import/load failure | In-memory `VectorStore` with identical interface; re-index on startup (`ensure_indexed`) |
| MCP real-mode unreachable/unconfigured | `MCPError` with actionable message; UI shows error, mock unaffected |
| Invalid LLM JSON/citations | Extractive fallback or abstention — never displays unvalidated IDs |
| Insufficient evidence | One reformulated retry, then abstention sentence |
| DB locked/missing dirs | Auto-created on init (`data/` + schema) |

Logging (`logging`, module `meetmind.*`): startup, sync counts, indexing provider, retrieval/generation paths. Keys and transcripts are never logged.

## 8. V2 module changes

- `utils.parse_transcript` — structured segments (`speaker`, `role`, `timestamp`, `end_timestamp`, `segment_id`); `meeting_change_hash` covers metadata so title/participant edits are detected.
- `rag.chunk_segments` — hard ≤ chunk_size bound (fixes 400/460/280 overflow); chunks carry `segments_json` metadata. `retrieve_context` = semantic + BM25 hybrid over the filtered corpus (filters first), diversity caps, timeline intent. `evidence_metrics` + re-verification after the single retry. `validate_citations` strict (uncited factual answers rejected). `is_guardrail_request` pre-check. `index_compatible`/`ensure_indexed` handle embedding-signature and stale-format rebuilds; Chroma collection is cosine-space, versioned (`meetmind_version=3`).
- `database.py` — per-operation connections, additive migrations, `transcript_segments/decisions/action_items/risks/citations/sync_logs/index_metadata/evaluation_runs` tables, `session_id` on conversations, indexing states pending→processing→indexed|failed.
- `mcp_client.py` — canonical modes MOCK_MCP/REAL_KEPT/LOCAL_JSON; stdio/SSE/HTTP transports fixed for SDK 2.4.1 (headers via `create_mcp_http_client`, 2-tuple streams, `input_schema`, `structured_content={"result": ...}` unwrap); schema-validated tool selection; sync logging + reconciliation.
- `insights.py` (new) — DB-only tracker/conflict/summary builders + offline heuristic extraction for unstructured sources.
- `evaluate.py` — v2 dataset (58, dev/held-out), eligible-only metrics, failure reasons, DB-persisted runs.
