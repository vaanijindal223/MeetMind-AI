# AI Usage and Mistakes — honest engineering log

This project was built with AI assistance (an LLM coding agent) plus human
direction. Below are **genuine mistakes found in this codebase**, how each was
detected, and how it was corrected. Nothing is embellished; lessons are the
point of this document for the capstone's "explain AI-generated mistakes" requirement.

## Mistakes found and fixed

### 1. Wrong vector-space configuration silently corrupted ranking (most serious)
- **Mistake:** ChromaDB collection was created with the default **L2** distance
  while the code assumed cosine similarity (`score = 1 - distance`). Scores went
  strongly negative; dividing by the (negative) maximum in hybrid ranking
  *inverted* the order — the least similar chunks ranked first.
- **Detected:** Audit evaluation: retrieval hit on originals dropped to 0.50
  with the new hybrid ranker, then a one-question debug showed top hit M04
  (score −0.92) instead of M15.
- **Fix:** Recreate the collection with `{"hnsw:space": "cosine"}` (versioned
  metadata `meetmind_version`), proper similarity `1 - distance`, and min-max
  normalisation. Result: M15 ranks #1 (hybrid 1.000), retrieval hit 0.959.
- **Lesson:** A similarity *score* is meaningless without checking the space it
  was computed in. Unit tests passing ≠ ranking correct — always inspect a
  concrete ranked list.

### 2. Citation validation accepted uncited factual answers
- **Mistake:** `validate_citations` returned True when an answer contained no
  citations, and `generate_answer` then attached *all* retrieved sources —
  fabricating support that the answer never claimed.
- **Detected:** Independent audit (citation validity 83% despite this leniency).
- **Fix:** Strict validation — factual answers must cite real pre-assigned IDs;
  failure triggers one constrained Gemini retry, then verified extractive
  fallback or abstention. Validity is now 1.000 on answered cases.

### 3. Timestamps always empty; speakers sometimes wrong
- **Mistake:** Citations were built from raw chunk text with a regex guess;
  the `timestamp` field was hardcoded to `""` (audit: 0/35 populated).
- **Fix:** Structured transcript segments (speaker, role, start/end timestamps)
  are parsed at ingestion, stored in SQLite + chunk metadata, and citations are
  built from the best-matching segment. Missing timestamps display
  "Timestamp unavailable" — never fabricated. Timestamp accuracy on eligible
  eval cases: 1.000.

### 4. Chunk overflow (400/460/280 words)
- **Mistake:** Word-overlap tail was added in whole units, so a chunk could
  exceed the configured maximum.
- **Fix:** Overlap tail is truncated to fit the next unit; hard-split long
  segments. Regression-tested: every chunk ≤ 400 words.

### 5. Mock mode bypassed MCP entirely
- **Mistake:** The app read `sample_meetings.json` directly while *claiming*
  MCP integration; the real-mode code also used a non-existent `headers`
  kwarg on `streamable_http_client` and unpacked 3 streams from 2-stream
  transports (would crash against any real server).
- **Detected:** Independent audit + inspecting installed SDK 2.4.1 signatures.
- **Fix:** Three explicit modes. MOCK_MCP now does real stdio MCP
  (discover → schema-validated tool selection → list/detail/transcript calls);
  HTTP auth goes through `create_mcp_http_client(headers=...)`; SDK 2.x quirks
  (`input_schema` snake_case, `structured_content={"result": ...}` envelope)
  handled and covered by integration tests that spawn the real server.

### 6. Evaluator gave free credit
- **Mistake:** Questions without expected meetings automatically "passed"
  retrieval; uncited answers could pass citation validity; substring matching
  rejected correct paraphrases. Scores were therefore not comparable.
- **Fix:** Eligible-only metrics, alternative phrase groups, 58-case versioned
  dataset with dev/held-out splits, per-case failure reasons.

### 7. Hardcoded Insights dashboard
- **Mistake:** The Insights page read the sample JSON directly and hardcoded
  two conflict examples — it would show Atlas content for *any* dataset.
- **Fix:** `insights.py` builds everything from SQLite tables of the active
  dataset; conflicts are auto-detected from decision pairs; a foreign-dataset
  test (Harbor/Kenji/Maya) proves no Atlas residue.

### 8. Global conversation visibility (privacy)
- **Mistake:** Every visitor saw every conversation from the shared DB.
- **Fix:** Session-scoped conversation lists (`session_id`) with an explicit
  caveat that this is demo isolation, not authentication.

### 9. Retired model name (live incident)
- **Mistake:** Default generation model `gemini-2.5-flash` was retired by
  Google for new users; live calls returned 404 and the app silently fell back
  to extractive mode ("Mode: extractive" in the UI).
- **Detected:** User-shared cloud logs; embeddings were 200 OK, generation 404.
- **Fix:** Default changed to `gemini-3.5-flash-lite` (the model named in
  Google's own error). Verified live "Mode: gemini" afterwards.
- **Lesson:** Model names are external dependencies — make them configurable
  (they were) and read failure logs instead of guessing.

### 10. Minor issues fixed in passing
- Migration ordering bug (index created before its column existed) caught by AppTest.
- p95 off-by-one (nearest-rank) caught by a new unit test.
- Stale-index reuse after code changes → content-hash + format checks in `ensure_indexed`.
- Follow-up resolver glued history onto *every* short question; now only
  pronoun/fragment follow-ups, with a topic-switch test.

## What AI assistance did well / where humans must stay in charge

AI assistance was effective at boilerplate, test scaffolding, and boilerplate
refactors. Every load-bearing claim in this project was verified by execution:
test runs, a reproduced baseline evaluation (13/24), live cloud logs, and
concrete ranked-result inspection. The two most serious bugs (vector space,
evaluator leniency) both *passed the existing unit tests* — human review and
metric skepticism, not test-green-ness, found them.
