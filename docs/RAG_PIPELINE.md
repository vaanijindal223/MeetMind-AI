# RAG Pipeline (v2)

```mermaid
flowchart TD
    Q[User question] --> F[Follow-up resolution<br/>pronoun/fragment only]
    F --> R[Hybrid retrieval<br/>semantic + BM25 + title/speaker boosts]
    R --> FLT[Metadata filters applied<br/>before limiting]
    FLT --> EV{Evidence sufficient?<br/>coverage + hits + top score}
    EV -- no --> RT[Reformulate + retry once]
    RT --> EV2{Re-verify evidence}
    EV2 -- no --> AB[Abstain]
    EV -- yes --> G[Gemini generation<br/>evidence-only, JSON cited ids]
    EV2 -- yes --> G
    G --> V{Strict citation validation}
    V -- fail --> G2[One constrained Gemini retry]
    G2 -- fail --> EX[Verified extractive fallback]
    EX --> V2{Sentence evidence gate}
    V2 -- pass --> OUT[Answer + moment citations]
    V2 -- fail --> AB
```

## Chunking

- Input is structured **segments** (speaker turns with timestamps), not raw text.
- Long segments are hard-split; the word-overlap tail is truncated to fit, so
  **no chunk ever exceeds `CHUNK_SIZE` words** (v1 produced 400/460/280 on a
  900-word input — regression-tested now: all ≤ 400).
- Each chunk stores `segments_json`: segment_id, speaker, role, timestamps, text.

## Embeddings & compatibility

- Gemini (`gemini-embedding-001`) primary; deterministic local hash embeddings offline.
- Every index write stores a signature `{provider, model, dim, version}` in
  SQLite `index_metadata`. `index_compatible()` compares it with a probed
  current signature; `ensure_indexed()` rebuilds on empty/incompatible/stale
  (content-hash) indexes. Query-time dimension mismatch returns no results and
  logs a warning instead of silently searching an incompatible space.
- Chroma collection uses **cosine** space (v1 defaulted to L2; collection is
  versioned `meetmind_version=3` and recreated when the stored version differs).

## Retrieval

- Candidate pool = whole filtered corpus (filters first, then ranking).
- Semantic cosine (Chroma) min-max normalised (0.65) + lightweight BM25 (0.35),
  plus boosts: ≥2 title-word overlap (+0.20), speaker/participant match (+0.12).
- Diversity: max 2 chunks/meeting (1/meeting on timeline questions, top_k ≥ 8),
  then backfill. Duplicates removed by content hash.
- Timeline-intent questions (changed/history/timeline/over time) get
  chronological instructions in the prompt — generic intent detection, no
  hardcoded dates/ids/names anywhere in retrieval or generation logic.

## Evidence sufficiency

Metrics: lexical coverage of question content-words, chunk hits, top semantic
score, distinct meetings. Sufficient when coverage/hits pass thresholds
(documented in `evidence_metrics`). Always **re-verified after the single
retry**. Offline, pre-generation abstention happens only at ~zero evidence;
otherwise the extractive sentence gate (≥2 shared content words/sentence,
list-intent ≥1 with cross-chunk diversity + causal/context sentences) decides.

## Citations (moment-level)

Evidence IDs are assigned by our code *before* prompting. A citation is built
from the best-overlapping **segment** inside the chunk:

```text
Meeting: Final Deployment Meeting (M15) · 2025-12-19
Speaker: Sarah Chen (Project Manager) · Timestamp: 12:30
Evidence: "The final deployment deadline is confirmed for December 30."
```

Missing timestamps render as **"Timestamp unavailable"** — never fabricated.
Strict validation rejects: invented IDs, factual answers with zero citations,
and invalid references; failure triggers one constrained Gemini retry, then
the extractive fallback or abstention. Citations persist in `messages.citations`
(JSON) + the normalised `citations` table, restore on conversation reopen, and
are included in Markdown downloads.

## Guardrails

Credential/system-prompt reveal requests are refused before retrieval
(`SAFE_REFUSAL`, mode `guardrail`, never returns unrelated content).
Transcript-embedded instructions are treated as untrusted data:
evidence-only prompting + targeted tests/eval cases.
