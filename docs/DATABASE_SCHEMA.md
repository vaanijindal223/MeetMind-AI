# Database Schema — SQLite (`data/meetmind.db`), final verified revision (2026-12-30)

Verified directly against `database.py` lines 23–85 (DDL) and lines 87–368 (methods). SQLite is the **source of truth**; ChromaDB vectors are a derived index rebuildable from SQLite. ChromaDB's embedding signature (`provider, model, dim, version`) is stored in the `index_metadata` table.

Simple terms: every meeting gets one row in `meetings`; its spoken lines go in `transcript_segments`; its extracted decisions/action items/risks go in three child tables; chat history goes in `conversations` → `messages` → `citations`; operational logs go in `query_logs`, `sync_logs`, `evaluation_runs`; cached AI summaries go in `insights`; index signature goes in `index_metadata`.

---

## 1. ER diagram

```mermaid
erDiagram
    meetings ||--o{ transcript_segments : has
    meetings ||--o{ decisions : has
    meetings ||--o{ action_items : has
    meetings ||--o{ risks : has
    conversations ||--o{ messages : contains
    messages ||--o{ citations : has

    meetings {
        text meeting_id PK
        text title
        text date
        text participants "JSON array string"
        text project
        text transcript
        text summary
        text content_hash "meeting_change_hash sha256 16"
        text indexing_status "pending / processing / indexed / failed"
        text source_mode "mock / mock_mcp / local_json / real / real_kept / kept"
        text source_url
        text created_at
        text updated_at
    }
    transcript_segments {
        text meeting_id PK "composite PK with segment_id, FK to meetings ON DELETE CASCADE"
        text segment_id PK "seg-0000 format"
        int idx
        text speaker
        text role
        text timestamp
        text end_timestamp
        text text
    }
    decisions {
        int decision_id PK
        text meeting_id FK "ON DELETE CASCADE"
        text text
        text status "Confirmed / Unresolved / Proposed / Superseded / Revised"
        text speaker
        text timestamp
        text segment_id
        text date
    }
    action_items {
        int item_id PK
        text meeting_id FK "ON DELETE CASCADE"
        text task
        text assignee
        text deadline
        text status "Open / Unknown / etc"
        text speaker
        text timestamp
        text segment_id
    }
    risks {
        int risk_id PK
        text meeting_id FK "ON DELETE CASCADE"
        text text
        text severity
        text owner
        text status "Open"
        text speaker
        text timestamp
        text segment_id
    }
    conversations {
        int conversation_id PK
        text title "default New conversation, saved as title up to 80 chars"
        text session_id "random per-browser-session id, demo isolation only"
        text created_at
        text updated_at
    }
    messages {
        int message_id PK
        int conversation_id FK "ON DELETE CASCADE"
        text role "user / assistant"
        text content
        text citations "JSON array text"
        text created_at
    }
    citations {
        int citation_row_id PK
        int message_id FK "ON DELETE CASCADE"
        int citation_id "1-based evidence id within that answer"
        text meeting_id "plain text, NOT a FK to meetings"
        text title
        text date
        text speaker
        text role
        text timestamp
        text segment_id
        text excerpt
        text source_url
    }
    query_logs {
        int query_id PK
        text request_id "12 hex chars from answer_question"
        text question "truncated to 500 chars"
        real retrieval_ms
        real response_ms
        text status "answered / abstain / guardrail"
        int citation_count
        int guardrail "0 or 1"
        text created_at
    }
    sync_logs {
        int sync_id PK
        text mode "MOCK_MCP / REAL_KEPT / LOCAL_JSON"
        text status "success / failed"
        int fetched
        int indexed "count of changed meetings, not chunks"
        int failed
        text detail "truncated to 500 chars"
        text created_at
    }
    index_metadata {
        int meta_id PK "CHECK meta_id = 1, single row"
        text provider "local / gemini"
        text model "local-hash-384 / gemini-embedding-001"
        int dim
        text version
        text updated_at
    }
    evaluation_runs {
        int run_id PK
        text created_at
        text dataset_version "2.0"
        text provider "local-extractive / gemini / mixed-gemini+extractive-fallback"
        text summary "JSON text"
        text results "JSON text"
    }
    insights {
        int insight_id PK
        text content_hash "cache key part 1"
        text insight_type "e.g. summary"
        text data "JSON text"
        text created_at
        text unique_pair "UNIQUE constraint on content_hash plus insight_type"
    }
```

Note on relationships: `citations.meeting_id` is intentionally a plain `TEXT` column (not a foreign key), so deleting/re-syncing a meeting does not erase the historical citation snapshot saved with a chat message. `query_logs`, `sync_logs`, `index_metadata`, `evaluation_runs`, and `insights` are standalone operational tables with no foreign keys.

---

## 2. Exact DDL (verbatim from `database.py` lines 23–85)

```sql
CREATE TABLE IF NOT EXISTS meetings (
    meeting_id TEXT PRIMARY KEY, title TEXT, date TEXT, participants TEXT,
    project TEXT, transcript TEXT, summary TEXT, content_hash TEXT,
    indexing_status TEXT DEFAULT 'pending', source_mode TEXT, source_url TEXT DEFAULT '',
    created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS transcript_segments (
    meeting_id TEXT REFERENCES meetings(meeting_id) ON DELETE CASCADE,
    segment_id TEXT, idx INTEGER, speaker TEXT DEFAULT '', role TEXT DEFAULT '',
    timestamp TEXT DEFAULT '', end_timestamp TEXT DEFAULT '', text TEXT,
    PRIMARY KEY (meeting_id, segment_id));
CREATE TABLE IF NOT EXISTS decisions (
    decision_id INTEGER PRIMARY KEY AUTOINCREMENT,
    meeting_id TEXT REFERENCES meetings(meeting_id) ON DELETE CASCADE,
    text TEXT, status TEXT DEFAULT 'Confirmed', speaker TEXT DEFAULT '',
    timestamp TEXT DEFAULT '', segment_id TEXT DEFAULT '', date TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS action_items (
    item_id INTEGER PRIMARY KEY AUTOINCREMENT,
    meeting_id TEXT REFERENCES meetings(meeting_id) ON DELETE CASCADE,
    task TEXT, assignee TEXT DEFAULT '', deadline TEXT DEFAULT '',
    status TEXT DEFAULT 'Unknown', speaker TEXT DEFAULT '',
    timestamp TEXT DEFAULT '', segment_id TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS risks (
    risk_id INTEGER PRIMARY KEY AUTOINCREMENT,
    meeting_id TEXT REFERENCES meetings(meeting_id) ON DELETE CASCADE,
    text TEXT, severity TEXT DEFAULT '', owner TEXT DEFAULT '',
    status TEXT DEFAULT 'Open', speaker TEXT DEFAULT '',
    timestamp TEXT DEFAULT '', segment_id TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS conversations (
    conversation_id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT,
    session_id TEXT DEFAULT '', created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS messages (
    message_id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER REFERENCES conversations(conversation_id) ON DELETE CASCADE,
    role TEXT, content TEXT, citations TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS citations (
    citation_row_id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id INTEGER REFERENCES messages(message_id) ON DELETE CASCADE,
    citation_id INTEGER, meeting_id TEXT, title TEXT, date TEXT,
    speaker TEXT DEFAULT '', role TEXT DEFAULT '', timestamp TEXT DEFAULT '',
    segment_id TEXT DEFAULT '', excerpt TEXT DEFAULT '', source_url TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS query_logs (
    query_id INTEGER PRIMARY KEY AUTOINCREMENT, request_id TEXT DEFAULT '',
    question TEXT, retrieval_ms REAL, response_ms REAL, status TEXT,
    citation_count INTEGER, guardrail INTEGER DEFAULT 0, created_at TEXT);
CREATE TABLE IF NOT EXISTS sync_logs (
    sync_id INTEGER PRIMARY KEY AUTOINCREMENT, mode TEXT, status TEXT,
    fetched INTEGER DEFAULT 0, indexed INTEGER DEFAULT 0, failed INTEGER DEFAULT 0,
    detail TEXT DEFAULT '', created_at TEXT);
CREATE TABLE IF NOT EXISTS index_metadata (
    meta_id INTEGER PRIMARY KEY CHECK (meta_id=1), provider TEXT, model TEXT,
    dim INTEGER, version TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS evaluation_runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT,
    dataset_version TEXT, provider TEXT, summary TEXT, results TEXT);
CREATE TABLE IF NOT EXISTS insights (
    insight_id INTEGER PRIMARY KEY AUTOINCREMENT, content_hash TEXT,
    insight_type TEXT, data TEXT, created_at TEXT,
    UNIQUE(content_hash, insight_type));
CREATE INDEX IF NOT EXISTS idx_segments_meeting ON transcript_segments(meeting_id);
CREATE INDEX IF NOT EXISTS idx_decisions_meeting ON decisions(meeting_id);
CREATE INDEX IF NOT EXISTS idx_actions_meeting ON action_items(meeting_id);
```

---

## 3. Connection & migration rules

- **Per-operation connection:** `Database._conn()` opens `sqlite3.connect(path, timeout=30)`, sets `row_factory=sqlite3.Row`, executes `PRAGMA foreign_keys = ON`, commits on normal exit and always closes. No shared mutable connection across Streamlit sessions/threads.
- **Timestamps:** all `created_at`/`updated_at` are UTC ISO strings via `datetime.now(timezone.utc).isoformat()`.
- **Additive idempotent migrations** run in `_init_schema` on every startup (a v1 database upgrades in place — covered by `tests/test_database_v2.py`):
  - `ALTER TABLE meetings ADD COLUMN source_url TEXT DEFAULT ''` if missing.
  - `ALTER TABLE conversations ADD COLUMN session_id TEXT DEFAULT ''` if missing.
  - `ALTER TABLE query_logs ADD COLUMN request_id TEXT DEFAULT ''` if missing.
  - `ALTER TABLE query_logs ADD COLUMN guardrail INTEGER DEFAULT 0` if missing.
  - `CREATE INDEX IF NOT EXISTS idx_conversations_session ON conversations(session_id)`.
- `meetings.participants` is stored as a JSON array string (`json.dumps(list)`); `Database._meeting_from_row` parses it back into a Python list.

---

## 4. Example rows (from the 16 synthetic meetings)

| Table | Example row (synthetic) |
|---|---|
| `meetings` | `meeting_id='M07'`, `title='Security Review'`, `date='2025-12-05'`, `participants='["David Kim", ...]'` (JSON string), `project='Atlas Customer Portal'`, `content_hash='<16 hex>'`, `indexing_status='indexed'`, `source_mode='mock_mcp'` (after stdio sync) or `'mock'` (local JSON) |
| `transcript_segments` | `meeting_id='M07'`, `segment_id='seg-0000'`, `idx=0`, `speaker='David Kim'`, `role='Architect'`, `timestamp='13:00'`, `end_timestamp='13:05'`, `text='Multi-factor authentication is mandatory for admin accounts.'` |
| `decisions` | `meeting_id='M07'`, `text='MFA mandatory for admin accounts'`, `status='Confirmed'`, `speaker='David Kim'`, `timestamp='13:00'`, `segment_id='seg-0000'`, `date='2025-12-05'` |
| `action_items` | `meeting_id='M07'`, `task='Verify encryption at rest and in transit'`, `assignee='Anita Verma'`, `deadline='2025-12-05'`, `status='Open'`, `speaker='...'`, `timestamp='...'`, `segment_id='...'` |
| `conversations` | `conversation_id=1`, `title='New conversation'`, `session_id='<32 hex chars>'`, `created_at=...`, `updated_at=...` |
| `messages` | `message_id=1`, `conversation_id=1`, `role='user'`, `content='What is the final deployment deadline?'`, `citations='[]'` |
| `citations` | `message_id=2`, `citation_id=1`, `meeting_id='M13'`, `title='Deployment Planning'`, `date='2025-12-30'`, `speaker='Sarah Chen'`, `role='Project Manager'`, `timestamp='12:30'`, `segment_id='seg-...'`, `excerpt='...'` |
| `query_logs` | `request_id='a1b2c3d4e5f6'`, `question='What is the final deployment deadline?'`, `retrieval_ms=...`, `response_ms=...`, `status='answered'`, `citation_count=1`, `guardrail=0` |
| `sync_logs` | `mode='MOCK_MCP'`, `status='success'`, `fetched=16`, `indexed=0` (on a re-sync with no changes) or `16` (first sync), `failed=0`, `detail='removed=0'` |
| `index_metadata` | `meta_id=1`, `provider='local'`, `model='local-hash-384'`, `dim=384`, `version='1'` |

---

## 5. Integrity & ownership rules

1. **Dedup and change detection:** `meetings.content_hash` stores `meeting_change_hash(m, segments)` = `content_hash` (SHA-256 first 16 hex chars) over the pipe-joined fields `title`, `date`, `project`, comma-joined `participants`, `source_url`, `summary`, `segments_to_text(segments)` — so metadata-only edits are detected. `upsert_meeting` returns `False` (no write) when the incoming `content_hash` equals the stored one; when changed it `INSERT OR REPLACE`s the meeting, deletes that meeting's child rows from `transcript_segments`, `decisions`, `action_items`, `risks`, and re-inserts segments + structured rows (with `indexing_status='pending'`).
2. **Index freshness hash (separate from `content_hash`):** `rag.meeting_index_hash(m)` = `content_hash` of a canonical JSON payload over segment `(speaker, timestamp, text)` triples, linked structured record labels (`_structured_records` — decisions + action items), `title`, `date`, `participants`, `project`. Stored on every Chroma chunk as `index_hash`; `ensure_indexed` rebuilds when it differs or a meeting has no chunks. `summary` is intentionally not part of this hash (it is not embedded in chunk text).
3. **Full-snapshot reconciliation (synthetic-only deletion):** in `MOCK_MCP` / `LOCAL_JSON` sync, meetings present in DB but absent from the fetched snapshot are deleted from DB and vector store **only if** `source_mode` is one of `'mock'`, `'mock_mcp'`, `'local_json'` (from `mcp_client.py` line 301). Non-synthetic rows (`real`, `real_kept`, `kept`) are never deleted by reconciliation. `REAL_KEPT` does not run reconciliation.
4. **Structured backfill guard (global-empty only):** `Database.backfill_structured_from_segments()` runs `heuristic_insights` over stored `transcript_segments` only when **both** `SELECT COUNT(*) FROM decisions` and `SELECT COUNT(*) FROM action_items` are `0` across the whole database (pre-v2 DB upgrade). It never fills gaps for an individual meeting on a populated DB (a meeting with `decisions=[]` intentionally has no decisions), never overwrites existing rows, never contacts the network, and copies `speaker`/`timestamp`/`segment_id` verbatim from the segment. Called by `ensure_indexed(..., db=db)` and the manual Rebuild button when `PUBLIC_DEMO=false`.
5. **Heuristic enrichment at sync:** `mcp_client.sync_meetings` calls `insights.enrich_meeting(m)` per fetched meeting; heuristics run only when the fetched meeting has none of `decisions` / `action_items` / `risks`. Source-provided structured rows are never overwritten or supplemented by heuristics.
6. **Children cascade:** deleting a `meetings` row cascades to `transcript_segments`, `decisions`, `action_items`, `risks` (`ON DELETE CASCADE`, `PRAGMA foreign_keys = ON`). Deleting a `conversations` row cascades to `messages` → `citations`.
7. **Session-scoped conversation ownership (demo isolation, NOT authentication):**
   - `conversations.session_id` is set to `st.session_state.session_id` (`uuid.uuid4().hex`, 32 hex chars) created once per browser session in `app.py`.
   - `create_conversation(title="New conversation", session_id="")` inserts `title[:80]`, default title stays `"New conversation"` — the app never auto-renames conversations.
   - `list_conversations(session_id)` filters `WHERE session_id=?` (sidebar shows up to 10). `owns_conversation(conv_id, session_id)` checks exact pair.
   - `get_messages(conv_id, session_id)` joins `messages` to `conversations` on `session_id`; a foreign conversation returns `[]`.
   - `add_message(conv_id, role, content, citations=None, session_id=None)` raises `PermissionError("Conversation does not belong to this session")` **before writing** when `session_id` is provided and the conversation is not owned by it. `app.py` always passes the current `session_id`.
   - `app.py` on boot/rerun also checks `owns_conversation(st.session_state.conversation_id, session_id)` and replaces any missing/foreign ID with a fresh owned conversation (clearing `messages`).
   - **Limits:** this is browser-session isolation for a synthetic demo, not user authentication; anyone with direct DB file access or the ability to guess/forge another `session_id` is not stopped by this mechanism.
8. **Message + citation persistence:** `add_message` writes the `messages.citations` JSON string **and** inserts one row per citation into `citations` (columns: `citation_id`, `meeting_id`, `title`, `date`, `speaker`, `role`, `timestamp`, `segment_id`, `excerpt`, `source_url` — plain snapshot fields, no FKs to `meetings`/`transcript_segments`). `conversations.updated_at` is bumped on each message.
9. **Sync log semantics (`indexed` vs chunks):** `sync_logs.indexed` receives `len(changed)` — the number of **new or changed meetings** whose vectors were rebuilt — via `db.log_sync(self.mode, "success", len(valid), len(changed), failed, f"removed={removed}")`. It is **not** the chunk count. The returned dict from `sync_meetings` separately carries `new_or_changed` and `indexed_chunks` (chunks written this sync). Sidebar `Last sync:` and Monitoring sync captions render `sync_logs.indexed` (meetings); the Meetings page success toast shows `indexed {stats['indexed_chunks']} chunks`.
10. **Query log semantics:** `log_query` stores `question[:500]`, `request_id` from `answer_question` (12 hex chars), `guardrail` as `1`/`0`, and `status` from the answer (`answered` for `gemini`/`extractive`, `abstain` for abstentions, `guardrail` for the user guardrail pre-check). Transcripts and API keys are never written to logs. The UI catch-all exception path writes no `query_logs` row.
11. **Index metadata single row:** `index_metadata` is constrained to one row (`meta_id INTEGER PRIMARY KEY CHECK (meta_id=1)`), written via `INSERT OR REPLACE INTO index_metadata VALUES (1, provider, model, dim, version, now)` by `set_index_meta` (through `VectorStore.save_signature(sig)`). `VectorStore._load_signature()` reads it at startup to show/compare the index embedding signature. Note `VectorStore.save_signature` writes through `Database(CONFIG["database_path"])` (the active configured DB path).
12. **Insights cache:** `UNIQUE(content_hash, insight_type)` supports `INSERT OR REPLACE` in `save_insight`; `get_insight(chash, "summary")` is checked by the Insights "Generate summary" button before calling Gemini. Offline record summaries are generated on the fly and are not persisted to `insights` by that button.
13. **Evaluation history:** every `evaluate.py` run appends one row to `evaluation_runs` (`dataset_version`, `provider`, `summary` JSON, `results` JSON) — so past runs remain auditable in SQLite while the latest offline snapshot JSON is stored in `data/evaluation_results.json`.
14. **What is NOT stored in SQLite:** Chroma embeddings (in `data/chroma/`), API keys, `.env` values, the source `sample_meetings.json` itself, or evaluation question rubrics.
