# MeetMind AI — High-Level Design (HLD)

## 1. Overview

MeetMind AI answers natural-language questions over meeting transcripts using MCP for ingestion and RAG (ChromaDB + Gemini) for grounded, cited answers. Single-process Streamlit app; native Python backend functions — no web framework, no agent framework.

## 2. Functional requirements

| ID | Requirement |
|---|---|
| FR1 | Fetch meetings via MCP (mock verified; real Kept via runtime tool discovery) |
| FR2 | Normalise, deduplicate (content hash) and persist meetings in SQLite |
| FR3 | Chunk transcripts (400 words / 60 overlap), embed with Gemini (or labelled local fallback), store in ChromaDB with metadata |
| FR4 | Answer questions with citations; abstain when evidence is insufficient |
| FR5 | Filters: meeting, date range, participant, project |
| FR6 | Cross-meeting/temporal reasoning, follow-ups, one retrieval retry |
| FR7 | Meetings sync/rebuild; Insights (decisions, actions, risks, conflicts, summaries); Evaluation metrics |
| FR8 | Persistent conversations; Markdown/CSV downloads |

## 3. Non-functional requirements

- **Grounding:** no invented facts, names, dates or citation IDs; citation validation in Python.
- **Graceful degradation:** app runs without `GOOGLE_API_KEY` (local embeddings + extractive answers, explicitly labelled).
- **Simplicity:** ≤6 runtime dependencies; functions over classes/frameworks.
- **Privacy:** keys in env only; no transcript logging; parameterised SQL.
- **Performance:** local-mode eval avg ≈3 ms/query; Gemini latency bounded by API + one retry max.

## 4. Component diagram

```mermaid
flowchart LR
    U[User] --> UI[Streamlit UI<br/>app.py + pages/]
    UI --> BE[Python backend<br/>rag.py / llm.py]
    BE --> CH[(ChromaDB<br/>data/chroma/)]
    BE --> DB[(SQLite<br/>data/meetmind.db)]
    BE -->|google-genai| G[Google Gemini]
    ING[mcp_client.py] -->|MCP SDK| MK[Mock MCP server<br/>mock_mcp_server.py]
    ING -.->|runtime discovery| KEPT[Kept MCP server<br/>unverified]
    MK --> SJ[(sample_meetings.json<br/>16 synthetic meetings)]
    ING --> DB
    ING --> CH
```

## 5. Data flow

```mermaid
flowchart TD
    A[Kept / Mock MCP] --> B[Normalise meeting]
    B --> C[Hash + dedupe in SQLite]
    C --> D[Chunk 400w / 60 overlap]
    D --> E[Gemini embeddings<br/>or local fallback]
    E --> F[ChromaDB chunks + metadata]
    Q[User question] --> R[Retrieve + filter + rerank]
    F --> R
    R --> S{Evidence sufficient?}
    S -- no --> T[Reformulate + retry once]
    T --> S2{Still insufficient?}
    S2 -- yes --> AB[Abstain]
    S -- yes --> GEN[Gemini / extractive answer<br/>with pre-assigned IDs]
    S2 -- no --> GEN
    GEN --> V{Validate citations}
    V -- ok --> OUT[Answer + source panels]
    V -- bad --> AB
```

## 6. Technology choices

| Concern | Choice | Why |
|---|---|---|
| UI | Streamlit | One-command run, native chat/charts/downloads |
| LLM/embeddings | Google Gemini via `google-genai` | Required stack; configurable model IDs |
| Vectors | ChromaDB (persistent) | Local, embedding-agnostic (explicit vectors passed in) |
| Relational | SQLite via `sqlite3` | Zero-install persistence |
| Integration | Official MCP Python SDK | Standard protocol; mock server + discovery-based real mode |
| Tests | Pytest (+ Streamlit AppTest) | Deterministic doubles; no paid calls |

Alternatives explicitly rejected per brief: LangChain/LangGraph, FastAPI/Flask, PostgreSQL/MongoDB, Redis/Celery, local ML models.
