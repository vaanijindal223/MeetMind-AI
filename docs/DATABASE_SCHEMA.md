# Database Schema (SQLite, `data/meetmind.db`)

Per-operation connections (no shared mutable connection), foreign keys ON,
parameterised queries, additive idempotent migrations (v1 databases upgrade in
place; verified by test).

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
        text participants "JSON array"
        text project
        text transcript
        text summary
        text content_hash "metadata-aware"
        text indexing_status "pending|processing|indexed|failed"
        text source_mode
        text source_url
        text created_at
        text updated_at
    }
    transcript_segments {
        text meeting_id FK
        text segment_id PK "with meeting_id"
        int idx
        text speaker
        text role
        text timestamp
        text end_timestamp
        text text
    }
    decisions {
        int decision_id PK
        text meeting_id FK
        text text
        text status
        text speaker
        text timestamp
        text segment_id
        text date
    }
    action_items {
        int item_id PK
        text meeting_id FK
        text task
        text assignee
        text deadline
        text status
        text speaker
        text timestamp
        text segment_id
    }
    risks {
        int risk_id PK
        text meeting_id FK
        text text
        text severity
        text owner
        text status
        text speaker
        text timestamp
        text segment_id
    }
    conversations {
        int conversation_id PK
        text title
        text session_id "public-demo isolation"
        text created_at
        text updated_at
    }
    messages {
        int message_id PK
        int conversation_id FK
        text role
        text content
        text citations "JSON snapshot"
        text created_at
    }
    citations {
        int message_id FK
        int citation_id
        text meeting_id
        text speaker
        text timestamp
        text segment_id
        text excerpt
        text source_url
    }
    query_logs {
        int query_id PK
        text request_id
        text question "truncated, never transcripts"
        real retrieval_ms
        real response_ms
        text status "answered|abstain|guardrail|error"
        int citation_count
        int guardrail
    }
    sync_logs {
        int sync_id PK
        text mode
        text status
        int fetched
        int indexed
        int failed
        text detail
    }
    index_metadata {
        int meta_id PK "always 1"
        text provider
        text model
        int dim
        text version
    }
    evaluation_runs {
        int run_id PK
        text dataset_version
        text provider
        text summary "JSON"
        text results "JSON"
    }
    insights {
        int insight_id PK
        text content_hash
        text insight_type
        text data "JSON cache"
    }
```

## Integrity rules

- `content_hash` covers title, date, project, participants, source_url,
  summary and transcript — title/participant-only edits are detected as changes.
- Structured children are replaced atomically with their parent on change;
  deletes cascade via foreign keys.
- Indexing states transition `pending → processing → indexed`; embedding/index
  failure sets `failed`, preserves the meeting row, and (in `rag.py`) preserves
  the previous vectors because embedding happens before replacement.
- Reconciliation: full-snapshot modes (MOCK_MCP, LOCAL_JSON) delete meetings
  absent from the source together with their vectors.
- Conversations are listed per `session_id` in the UI. **A session id is not
  authentication** — private data still requires real accounts (see MONITORING.md).
