# MeetMind AI — High-Level Design (HLD)

## 1. Overview

MeetMind AI answers natural-language questions over meeting transcripts using MCP for ingestion and RAG (ChromaDB cosine vectors + Google Gemini, with clearly-labelled local fallbacks) for grounded, cited answers. It is a **single-process Streamlit app** using native Python backend modules — no web framework, no agent framework, no ORM.

**Seven screens total:** AI Chat (`app.py`, entry point) plus six multipage files in `pages/` — `0_Overview.py`, `1_Meetings.py`, `2_Insights.py`, `3_Evaluation.py`, `4_Monitoring.py`, `5_Connection.py`. When diagrams or prose say "`app.py` + 6 pages", that is **7 screens**.

## 2. Functional requirements

| ID | Requirement | Implementation status |
|---|---|---|
| FR1 | Fetch meetings via MCP (mock verified over real stdio MCP; real Kept via runtime discovery + schema validation) | MOCK_MCP ✅ verified; REAL_KEPT implemented, ⚠️ pending external verification |
| FR2 | Normalise, deduplicate (metadata-aware `meeting_change_hash` over title, date, project, participants, source_url, summary, transcript segments) and persist meetings + segments + structured records in SQLite | ✅ Verified |
| FR3 | Segment-aware chunking (≤400 words hard bound, 60-word overlap tail, `_tail` excluded from `segments_json`/`speakers`), Gemini embeddings (or labelled 384-dim local hash fallback), cosine ChromaDB (`meetmind_version="5"`) with metadata + embedding signature | ✅ Verified |
| FR4 | Answer questions with strict moment citations cross-checked against retrieved context; abstain when evidence is insufficient; never label extractive fallback as Gemini | ✅ Verified offline (58/58), by 13 mocked Gemini contract tests, and post-fix live cloud smoke on `298d835` (embeddings + plain-text summary live; validated `Mode: gemini` for deadline, Rahul-tasks, and follow-up prompts; timeline still `Mode: extractive`; unsupported `Mode: abstain`); full live 58-case run not executed (no local key) |
| FR5 | Metadata filters: meeting, date range, participant, project — applied to corpus **before** ranking/limiting | ✅ Verified |
| FR6 | Cross-meeting/timeline reasoning (`top_k` widened to ≥12), pronoun/fragment follow-up resolution, up to `max_retries` (1) reformulated retrieval retry with re-verification, 1 constrained Gemini citation retry | ✅ Verified |
| FR7 | Meetings sync/rebuild (manual buttons disabled in `PUBLIC_DEMO`); Overview, Insights (decisions, actions + CSV, risks, auto conflict pairs, summaries), Evaluation (committed snapshot in `PUBLIC_DEMO`), Monitoring, Connection screens | ✅ Verified |
| FR8 | Persistent conversations scoped to browser session (`session_id`) with DB-level ownership checks; Markdown download in chat and CSV download in Insights | ✅ Verified (session isolation ≠ authentication) |

## 3. Non-functional requirements

| NFR | Target / design | Measured final result |
|---|---|---|
| Groundedness | Citations only from retrieved evidence; strict validation; abstain on unsupported claims | Offline citation validity **49/49 (100%)**; citation robustness ledger **163/163 (100%)** |
| Honesty of metrics | Deterministic evaluator; eligible-only denominators; effective provider derived from actual per-answer `mode`; offline vs live files separated | Offline `provider="local-extractive"`, 0 Gemini answers recorded as `local-extractive`; live runs route to gitignored `evaluation_results_live.json` |
| Performance (offline) | Interactive response (<1 s typical on 16-meeting corpus) | Offline **avg 27.2 ms**, **p95 48.6 ms** (58 cases, local extractive — **not** the v1 2.9 ms free-fallback figure and not live-Gemini latency) |
| Reliability | Bounded rate-limit retries (3 attempts, 0.5s/1.0s backoff) for 429 only; whole-batch embedding fallback; embed-before-index-replacement; in-memory vector store fallback; in-process live-action rate limiting (chat 12/min session + 30/min app; summary 3/min session + 12/min app; single process only) | Verified by `test_gemini_contract.py`, embedding failure tests, and rate-limit unit/AppTest tests |
| Security / privacy | API keys via env/Secrets only; `PUBLIC_DEMO` synthetic-only lockdowns; parameterised SQL; guardrail pre-check; transcript injection filtering; live-action rate limiting | `tests/test_public_demo_security.py` (11 tests: 7 lockdown/isolation + 4 rate-limit) + real-browser `PUBLIC_DEMO=true` (local and deployed) verified |
| Portability | Python 3.11, 7 pinned dependencies, runs on Windows/Linux (Docker + Streamlit Cloud) | Clean install in fresh venv verified (7/7 pins match, `pip check` clean, 65-test subset 65/65) |

## 4. High-level architecture

Solid arrows = verified execution paths in this cycle. Dashed arrows = conditional/unverified external paths or offline fallbacks.

```mermaid
flowchart TB
    U["User (browser)"] --> UI["Streamlit UI: 7 screens (app.py AI Chat + pages/0-5)"]
    UI --> SESS["Session-owned conversations (session_id is demo isolation, NOT auth)"]
    UI --> RAG["rag.py: guardrail pre-check, follow-up resolution, filters-first hybrid retrieval, cited generation"]
    UI --> INS["insights.py: DB-only decisions/actions/risks/conflict pairs + summaries"]
    UI --> MON["Monitoring & Evaluation screens read SQLite logs + committed snapshot"]
    UI --> MCP["mcp_client.py: MeetingClient (MOCK_MCP / REAL_KEPT / LOCAL_JSON)"]
    MCP -->|"stdio MCP (verified)"| MOCK["mock_mcp_server.py (16 synthetic meetings)"]
    MCP -.->|"SSE / Streamable HTTP (unverified)"| KEPT["External Kept MCP server (pending official access)"]
    MCP -.->|"direct JSON read (not MCP)"| JSON["data/sample_meetings.json (LOCAL_JSON fallback)"]
    RAG --> CH[("ChromaDB cosine collection meetmind_version=5 (+ in-memory fallback)")]
    RAG --> DB[("SQLite: meetings, segments, structured rows, chats, logs, index_metadata")]
    MCP --> DB
    INS --> DB
    MON --> DB
    RAG -->|"GOOGLE_API_KEY configured (post-fix live smoke: embeddings + plain-text summary; Mode: gemini for 3/4 factual prompts, timeline extractive)"| GEM["Google Gemini (gemini-3.5-flash-lite + gemini-embedding-001)"]
    RAG -.->|"no key or provider failure (labelled local-extractive / extractive)"| LOC["Local 384-dim hash embeddings + extractive synthesis"]
    UI --> SEC{"PUBLIC_DEMO=true?"}
    SEC -->|"yes"| LOCK["Synthetic-only reads, REAL_KEPT blocked, sync/rebuild/eval/discover buttons disabled"]
```

## 5. Key design decisions

1. **Native Python over frameworks:** keeps ingestion, retrieval, validation, and DB logic inspectable and unit-testable without hidden chains.
2. **SQLite + ChromaDB split:** SQLite is the source of truth for records, segments, structured items, chat history, and logs; ChromaDB is a derived index that can be rebuilt from SQLite (`ensure_indexed` + `meeting_index_hash`).
3. **Two-level content hashing:**
   - `content_hash` (`meeting_change_hash`, `utils.py`): SHA-256 truncated to 16 hex chars over `"|"`-joined `title|date|project|participants_csv|source_url|summary|segments_to_text` — detects metadata-only edits for sync dedup.
   - `meeting_index_hash` (`rag.py`): SHA-256[:16] over segment `(speaker, timestamp, text)` tuples, structured record labels, title, date, participants, project — stored in chunk metadata so `ensure_indexed` rebuilds only when indexed content changed.
   - `stable_chunk_id(mid, idx, text)` = `{mid}::chunk-{idx:04d}::{hash8}` — deterministic vector IDs (upsert is idempotent; per-meeting `delete_meeting` before upsert prevents stale chunks).
4. **Embedding space safety:** `index_metadata` (`meta_id=1`) stores `{provider, model, dim, version}`. Chroma collection metadata stores `{"hnsw:space": "cosine", "meetmind_version": "5"}` (`__init__` deletes/recreates if stored `meetmind_version != "5"`). `index_meetings` embeds **all** chunk texts first; if `space_changed` (stored dim differs, or `prev_sig` provider/model/dim differs), it calls `store.reset_collection()` and `save_signature(sig)` **only after** embedding succeeded, then per-meeting delete/upsert. Query vector dimension mismatch against `store.signature["dim"]` returns `[]` instead of searching incompatible vectors. `llm.embed_texts` falls back the **entire batch** to local hash embeddings on any failure/short/empty vector so one Gemini batch never mixes 384-dim local vectors with Gemini-dim vectors.
5. **Generation vs embedding provider labels:** `store.signature["provider"]` describes **index embeddings** (`local` vs `gemini`); per-answer `mode` describes **generation** (`gemini`, `extractive`, `abstain`, `guardrail`, `error`). The UI and `evaluate.py` show effective per-answer generation mode and never equate an embedding provider or configured key with a Gemini answer.
6. **`PUBLIC_DEMO` boundary:** public demo must only ever expose the synthetic dataset and must not allow visitors to trigger MCP writes/syncs, manual rebuilds, bulk quota-consuming evaluations, tool discovery against external servers, or non-synthetic source modes. DB reconciliation is restricted to synthetic `source_mode` values so enabling mock sync cannot wipe non-synthetic rows.
7. **Session-owned persistence without auth claims:** each browser session gets a random `session_id` (`st.session_state.session_id`). Conversations are listed by `session_id`, verified by `db.owns_conversation` before opening/appending (`add_message(..., session_id=...)` raises `PermissionError` on foreign sessions; `get_messages` filters by `session_id` join), and `app.py` resets a non-owned `st.session_state.conversation_id` to a fresh owned conversation. Default conversation title stays `"New conversation"`. This protects against casual cross-visitor leakage but is **not** authentication.

## 6. Deployment topology

- **Local dev:** one Streamlit process on `localhost:8501`, persistent `data/meetmind.db` + `data/chroma/`, `.env` for configuration, `MCP_MODE=mock`, `PUBLIC_DEMO=false`.
- **Public demo (applied and verified 2026-12-30; post-fix smoke 2026-12-31 on `298d835`):** Streamlit Community Cloud from GitHub `main`, Secrets `MCP_MODE = "mock"`, `PUBLIC_DEMO = true`, existing `GOOGLE_API_KEY` **preserved**, models `gemini-3.5-flash-lite` / `gemini-embedding-001`. After Save → Reboot app: ephemeral filesystem is wiped, `ensure_synced` on boot spawns local `mock_mcp_server.py` over stdio (16 synthetic meetings) and indexes 16 chunks with whatever embedding provider is available (`gemini` if embed succeeds, otherwise `local` — labelled in sidebar as `Index embeddings: ...`). Observed after reboot and post-fix wake/reload: 16 meetings / 16 chunks, `Index embeddings: gemini/gemini-embedding-001` (dim 3072), 17 decisions / 18 action items / 16 risks, 4 mock MCP tools, admin buttons disabled, committed 58/58 snapshot; post-fix live smoke produced validated `Mode: gemini` answers for 3 of 4 factual prompts, `Mode: abstain` for the unsupported prompt, timeline still `Mode: extractive`, and plain-text summary on uncached M02. Live-action rate limiting runs in-process in this single Cloud process only (not distributed). See `docs/DEPLOYMENT_VERIFICATION_REPORT.md`.
- **Docker (optional local/container run):** `python:3.11-slim`, `pip install -r requirements.txt`, `EXPOSE 8501`, healthcheck via `urllib.request` against `http://localhost:8501/healthz`, `CMD ["streamlit", "run", "app.py", "--server.port=8501", "--server.address=0.0.0.0", "--server.headless=true"]`. Streamlit Community Cloud ignores `Dockerfile`.

## 7. Final verification status summary (2026-12-31)

- Offline deterministic evaluation: **58/58 passed** overall (dev **29/29**, heldout **29/29**), original-24 subset **24/24** (v1 baseline **13/24**; session-start v2 **20/24** subset, **47/58** overall). All eligible N/D rates: retrieval **49/49**, citation validity **49/49**, correctness **49/49**, abstention **9/9**, timestamp **2/2**, speaker **8/8**, incorrect refusal **0/49**; timestamp/speaker on original 24 are **`null`** (0 eligible).
- Tests: **138 collected → 137 passed, 1 skipped** (opt-in live Gemini smoke); focused Gemini contract tests 13 passed + 1 skipped. Coverage **88%** statements on 8 modules (2161 statements, 267 missed). Citation robustness **163/163**.
- Gemini live status: **full live 58-case evaluation not run** (no local `GOOGLE_API_KEY`); 13 contract tests pass **with mocks**. Post-fix deployed smoke on `298d835` verified Gemini embeddings (`gemini-embedding-001`, dim 3072), plain-text live `Generate summary` on uncached M02, and validated `Mode: gemini` chat answers for deadline (citations 1–4), Rahul tasks (1,2,4,7), and follow-up (1–7); timeline prompt still returned `Mode: extractive`, unsupported question `Mode: abstain`. Official docs confirm `gemini-3.5-flash-lite` (stable/GA, structured output/JSON) and `gemini-embedding-001` (stable embeddings). v1-era cloud live check is historical only. See `docs/DEPLOYMENT_VERIFICATION_REPORT.md`.
- Git / CI / deployment: pushed to `origin/main` with maintainer approval; GitHub Actions run `52773527184` passed for `298d835`; maintainer applied Secrets and rebooted; deployed app re-verified in public demo mode. Structured JSON citation binding, grouped marker normalization, safe diagnostics, and prompt-versioned summary cache are in `298d835`; strict `validate_citations` was unchanged. See `docs/FINAL_BUILD_REPORT.md`, `docs/DEPLOYMENT_VERIFICATION_REPORT.md`, and `docs/EVALUATION_REPORT.md`.
