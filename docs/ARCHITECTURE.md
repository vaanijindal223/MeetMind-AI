# MeetMind AI — Architecture (v2, post senior review)

## System overview

```mermaid
flowchart LR
    U[User] --> UI[Streamlit UI<br/>app + 6 pages]
    UI --> RAG[rag.py<br/>retrieval + generation]
    UI --> INS[insights.py<br/>dynamic insights]
    UI --> MCP[mcp_client.py]
    MCP -->|stdio MCP| MOCK[mock_mcp_server.py<br/>synthetic data]
    MCP -.->|SSE/HTTP MCP| KEPT[Kept MCP server<br/>pending verification]
    MCP -.->|file| JSON[(sample_meetings.json<br/>LOCAL_JSON fallback)]
    RAG --> CH[(ChromaDB<br/>cosine vectors + segments)]
    RAG --> G[Google Gemini<br/>embeddings + generation]
    RAG -.->|offline fallback| LOC[Local hash embeddings<br/>+ extractive answers]
    MCP --> DB[(SQLite<br/>meetings, segments, chats,
               decisions, actions, risks,
               sync/query/eval logs, index meta)]
    UI --> DB
    INS --> DB
    MON[Monitoring page] --> DB
```

## Ingestion workflow

```mermaid
flowchart TD
    A[Select mode: MOCK_MCP / REAL_KEPT / LOCAL_JSON] --> B[Connect + initialize MCP session]
    B --> C[list_tools -> inspect names, descriptions, input schemas]
    C --> D[Select validated tools: list / detail / transcript by schema]
    D --> E[Fetch meeting list + pagination when supported]
    E --> F[Fetch detail + transcript per meeting]
    F --> G[Normalize: structured segments with speaker, role, timestamps]
    G --> H{Valid? id, title, transcript}
    H -- no --> I[Count failed, skip]
    H -- yes --> J[Hash change detection incl metadata -> SQLite pending]
    J --> K[Chunk speaker turns, max-size enforced]
    K --> L[Embed batch: Gemini or local fallback]
    L --> M[Replace per-meeting vectors, save embedding signature]
    M --> N[Mark indexed / failed, write sync log]
```

## Layering rules

- The UI never reads `data/sample_meetings.json` directly (except the explicit
  LOCAL_JSON mode inside `mcp_client.py`) and never contains dataset facts.
- `insights.py` reads only SQLite tables.
- `rag.py` never invents timestamps/speakers: segment metadata flows from
  ingestion → chunk metadata (`segments_json`) → citations.
- Secrets are read only in `config.py` (env / Streamlit Secrets) and never displayed.
