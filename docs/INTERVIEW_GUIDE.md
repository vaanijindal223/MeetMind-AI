# Interview Guide — MeetMind AI (31 questions, simple answers)

> **Note:** `docs/Interview_Theory.docx` is a **historical export** from an earlier version of this guide and was intentionally left untouched (not regenerated). This Markdown file is the current, source-verified guide. For a much deeper beginner-friendly walkthrough (diagrams, examples, 50+ Q&A), see `docs/COMPLETE_PROJECT_STUDY_GUIDE.md`.

## Elevator pitch (30 seconds)

"MeetMind AI answers questions across past meetings and cites the exact speaker moment behind each answer — and says when it doesn't know. Meetings arrive over MCP, are stored in SQLite, split into speaker-aware chunks, embedded into ChromaDB, retrieved with a hybrid semantic + keyword ranker, and either answered by Gemini from the retrieved evidence with strictly validated citations or by a deterministic extractive fallback. Everything is measured by a 58-case evaluation suite."

---

## Architecture & concepts

**1. What problem does it solve?**
A fact like "what is the final deadline?" or "what did Priya commit to?" is buried across many transcripts. MeetMind turns that into one question with auditable sources: meeting, speaker, timestamp, quoted evidence.

**2. What is RAG?**
Retrieval-Augmented Generation. Retrieve relevant evidence first, then let the LLM answer *only from that evidence*. Library analogy: a librarian who may only answer from the books on hand and must show the page.

**3. What is an embedding?**
Text converted into a vector of numbers that captures meaning; similar meanings land close together. Offline, MeetMind uses a deterministic 384-dimension hashed bag-of-words `local_embed`; with a key it uses `gemini-embedding-001`.

**4. Why chunk at all?**
Whole transcripts dilute relevance and blow context limits. `rag.py` builds speaker-aware chunks (`chunk_size` 400 words max, `chunk_overlap` 60), hard-splits long segments, and attaches overlap `_tail` pieces only to chunk text — `_tail` is **excluded** from `segments_json` and `speakers`, so citations never quote duplicated overlap text. Chunk size is hard-enforced and regression-tested.

**5. Why ChromaDB *and* SQLite?**
SQLite is the source of truth for exact records (meetings, segments, decisions, action items, risks, conversations, logs, index signature). ChromaDB is a derived vector index for similarity search. Different jobs; the index can always be rebuilt from SQLite.

**6. Why does the vector space matter?**
Embeddings are compared by cosine similarity. The v1 collection accidentally used Chroma's default L2 space while the code computed `1 - distance`, producing negative scores and inverted ranking. Fixed by creating the collection with `{"hnsw:space": "cosine"}` and version metadata `meetmind_version = "5"` (a stored version other than `"5"` triggers recreating the collection).

**7. How do citations work?**
Retrieved chunks are numbered `1..n` by code before prompting; a citation `id` is that **1-based chunk index**. `make_citations` builds each citation from the real transcript moments inside that chunk: `speaker`, `role`, `timestamp`, `segment_id`, `excerpt`. Timestamps come only from real segment timestamps (chunk-level `start_timestamp` is a fallback only when `segments_json` is absent and no moment was supplied); missing timestamps display `Timestamp unavailable`, never an invented value. `validate_citations(answer, sources, context=ctx)` rebuilds ground truth from the actual context chunk, so forged IDs, wrong meeting IDs, wrong timestamps/speakers, or unsupported claims fail even if the answer is well-formed. `Strip_invalid_citations` removes markers not in the source list.

**8. How do you stop hallucination, and what happens when Gemini fails?**
Layers: evidence-only `SYSTEM_PROMPT` (9 rules), pre-assigned citation IDs, `_parse_gemini_json` (a JSON-shaped reply without a string `"answer"` becomes empty rather than showing raw JSON), strict `validate_citations`, and at most **2 attempts total (1 constrained retry)**. If `generate_text` returns `None` (provider outage, blocked/empty `.text`), the loop breaks immediately and falls back to `extractive_answer` with mode `extractive` — never `gemini`. Only HTTP 429 is retried inside `generate_text` (3 attempts, 0.5 s then 1.0 s). If validation still fails after the retry → labelled extractive fallback or abstention.

**9. What is abstention and how well does it work?**
If evidence is insufficient after the optional reformulated retry, the app returns the fixed sentence `I couldn't find sufficient information in the available meetings to answer this question reliably.` with no citations (`mode="abstain"`). Offline evaluation: **9/9** abstention accuracy (5 abstain + 4 guardrail) and **0/49** false refusals on answerable questions. The extractive answerer has its own overlap gate (`need = 1` for tiny/list/timeline/deadline questions, `need = 2` otherwise), with narrow intent-gated exceptions (decision statements, praise) anchored to title-matching meetings.

**10. How are follow-ups handled?**
`resolve_followup` merges the last user turn into the question only when the question contains a pronoun (`it, that, this, those, they, them, he, she, his, her, their`) or is a ≤3-word question ending in `?`. The resolved question is used for retrieval, evidence checks **and** generation. Real topic switches (e.g. a new full question) are not glued to history — tested.

**11. What is MCP and why use it?**
Model Context Protocol: a standard way for an app to discover and call tools on a server. `MeetingClient` discovers tools at runtime (`list_tools`) and selects them by schema-validated roles, never by guessing vendor tool names.

**12. How does Kept integration work? What is its honest status?**
`MCP_MODE=real` selects `REAL_KEPT`, which connects to `KEPT_MCP_URL` over Streamable HTTP or SSE and discovers Kept's tools at runtime; nothing is assumed about endpoints or tool names. Status: **Mock MCP integration verified through actual MCP communication. Real Kept integration implemented but pending official access and end-to-end verification.**

**13. What are the three data modes?**
`MOCK_MCP` (`MCP_MODE=mock`): real MCP over stdio to `mock_mcp_server.py` — verified. `REAL_KEPT` (`real`): pending external verification. `LOCAL_JSON` (`local_json`): reads the synthetic JSON directly — explicitly *not* MCP, offline dev fallback.

**14. Why Streamlit?**
One Python process for UI and backend, one-command run, free Community Cloud hosting, fast iteration. Trade-off: not a multi-user enterprise frontend with real auth.

**15. Why Python?**
The AI/MCP ecosystem (`google-genai`, `mcp`, `chromadb`) is Python-first and it is the course stack.

---

## Pipeline & data

**16. Walk me through ingestion.**
`MeetingClient.sync_meetings` → fetch list/detail/transcript over MCP → normalise into meetings with structured segments (`utils.parse_transcript`, `seg_id=seg-0000…`) → validate mandatory fields → `meeting_change_hash` dedup → `db.upsert_meeting` stores `pending` and clears child rows on change → `insights.enrich_meeting` heuristics only if the source provided no decisions/actions/risks → `rag.ensure_indexed` chunks, embeds, upserts vectors, marks `indexed` → `db.log_sync`; failed meetings are counted and left retryable. Full-snapshot modes (`MOCK_MCP`, `LOCAL_JSON`) reconcile deletions, restricted to synthetic `source_mode` rows.

**17. How are duplicates and stale indexes prevented?**
Two separate hashes. `meeting_change_hash` (SQLite `meetings.content_hash`, 16 hex of SHA-256 over title, date, project, participants, source_url, summary, `segments_to_text`) decides whether sync re-writes a meeting. `meeting_index_hash` (stored per chunk as `index_hash`) covers segment `(speaker, timestamp, text)` triples, structured record labels, title, date, participants, project — `ensure_indexed` rebuilds a meeting when its hash is missing/different, when chunk count is 0, when the stored vector-space format is stale, when the embedding signature mismatches, or when extra meetings are left in Chroma (pruned via `delete_meeting`).

**18. How do filters work?**
`_apply_filters` runs on the full candidate corpus *before* ranking: `meeting_id`/`project` exact; `participant`/`speaker` case-insensitive substring; `date_start`/`date_end` via `date_in_range`. In `PUBLIC_DEMO`, chunks with `source_mode` in `("real", "real_kept", "kept")` are removed before ranking. So filters can't lose results to an early top-k cut.

**19. Why hybrid ranking?**
Semantic similarity catches paraphrases; BM25 catches exact rare terms (names, dates, codes). Final hybrid score = `0.65 * minmax(semantic) + 0.35 * minmax(BM25)` plus generic boosts: title overlap (`+0.20` if ≥2 title words, `+0.05` if 1; summary queries `+1.40*t_cov + 0.80` if title exact; tiny queries `+0.20`), speaker/participant overlap (`+0.12` each), structured-record overlap `st_ov ≥ 2` (`+0.15`), asked person present (`+0.25` participants/speakers, `+0.30` structured text), asked full name (`+0.25`). `minmax` returns 0 for all docs when hi == lo (no divide-by-zero). BM25 uses `k1=1.5`, `b=0.75`; tokenisation is `_content_words` (lowercase alphabetic words, stopwords removed, stemmed, plus the 7-entry `_SYNONYMS` map). Results are deduped by content hash of the first 200 chars with per-meeting cap 1 for timeline / 2 otherwise and deferred backfill.

**20. How are cross-meeting timeline and list questions handled?**
Timeline detection (`is_timeline_question`: changed, change over, history, timeline, evolved, over time, progress, conflict) and list detection (task, action item, assigned, responsib, items, risks) widen `top_k` to at least 12; tiny queries widen to 8. Timeline retrieval caps 1 chunk per meeting (others 2) with backfill until `top_k` slots fill. For Gemini, `build_prompt` adds a chronological-instruction note. Offline, `extractive_answer` sorts picked verbatim moments by `(meeting date, chunk index, segment position)` and emits them in date order (a cited list of moments, not prose). Nothing about specific dates or names is hardcoded.

**21. What if the embedding model/provider changes or fails mid-index?**
The index signature `{provider, model, dim, version}` is stored in SQLite `index_metadata` (single row `meta_id=1`). `index_meetings` embeds the whole batch **first**; only after a successful embed does it check whether the space changed (dimension mismatch vs stored dim, or provider/model/dim differs from the previous signature) and reset/recreate the collection before upserting. A failed embed never deletes the previous index. `embed_texts` falls back the **entire batch** to local 384-dim embeddings on any failure or partial/short vector — never mixes vector dimensions in one collection. On query, if the query vector's dimension differs from the stored signature, retrieval returns `[]` (abstain) instead of crashing Chroma.

**22. What happens without an API key?**
`get_client()` returns `None` → `is_live()` is False → the offline path: deterministic `local_embed` vectors and `extractive_answer` quoting real transcript moments plus labelled linked records. The sidebar shows `Generation LLM: Local extractive (no Gemini client)`, and each answer caption shows `Mode: extractive`. Never fakes LLM output.

---

## Evaluation, testing, security

**23. How is evaluation computed and what are the results?**
58 versioned cases (`data/evaluation_questions_v2.json`, dev 29 / heldout 29; the original 24 preserved verbatim). Eligible-only metrics with N/D when a denominator is 0; strict `passed` = retrieval hit + strict context-validated citations + expected facts present + correct non-abstention (or correct abstention/refusal). Offline run (`provider="local-extractive"`, `gemini_client_configured=false`): **58/58** passed (dev 29/29, heldout 29/29), retrieval 49/49, citation validity 49/49, correctness 49/49, abstention 9/9, incorrect refusal 0/49, timestamp 2/2, speaker 8/8; secondary metrics Recall@K 0.990, MRR 0.687, citation precision 0.411, evidence support 0.907, avg 27.2 ms / p95 48.6 ms. Original-24 subset: **24/24** (v1 baseline 13/24; session-start v2 20/24). Live Gemini numbers are separate and were not produced this cycle (no local key).

**24. What was flawed in the early v2 evaluator?**
It labelled runs "gemini" whenever a Gemini client was configured even though every answer was an extractive fallback, and it let a false refusal on an answerable question still count as passed. Both fixed: effective `provider` is derived from observed `mode` counts (`local-extractive` / `gemini` / `mixed-gemini+extractive-fallback`), `generation_modes` and `llm_stats` are stored in the summary, and a false refusal fails `passed`. Earlier v1 flaws (free retrieval credit when no meeting expected, citation credit for uncited answers, exact-substring correctness) were also fixed. Per-case failure reasons are recorded.

**25. Which original questions still fail offline?**
**None** — 0 of the original 24 fail offline (24/24). All 13 session-start v2 failing positions (11 baseline failures at 1-based positions 4, 7, 8, 16, 30, 34, 39, 42, 47, 48, 56 plus 2 false refusals at 18 and 46) were fixed with generic mechanisms and **zero edits to rubric files** (`git diff HEAD` on both JSON files is empty). Quick root causes: pos 4 causal clause + ±1 neighbour; pos 7/8 cross-meeting person list with structured action-record supplements; pos 16 segment "Multi-factor…" + linked record "MFA…" (no synonym bridge exists or fires); pos 18/46 title-anchored decision/praise rules; pos 30/34 `deadline_intent` including by-when/by-what-date and date formatting from stored deadlines; pos 39 digit-vs-word through linked decision record; pos 42 linked action record; pos 47/48 title-targeted summaries; pos 56 `leads → responsible` synonym + role boost. Secondary metrics are disclosed honestly: citation precision 0.411 (extractive answers cite all real supporting context), MRR 0.687.

**26. Testing strategy and evidence?**
**138 collected → 137 passed, 1 skipped** (opt-in live Gemini smoke test requiring `GOOGLE_API_KEY` + `MEETMIND_RUN_LIVE_TESTS=1`). Coverage **88%** across `rag, database, mcp_client, insights, utils, llm, evaluate, config` (2161 statements, 267 missed). Includes real stdio MCP integration spawning `mock_mcp_server.py`, 13 mocked Gemini contract tests, 11 citation-robustness scenarios → 163/163 ledger, 11 public-demo security/rate-limit tests (7 lockdown/isolation + 4 rate-limit, two AppTest-driven), session-isolation and migration tests, foreign-dataset generalization tests, evaluator units and baseline-regression test, 21 AppTest UI tests across all 7 screens. Real browsers: Chromium desktop (all 7 screens, 0 console errors), headless Edge CDP at 390×844 mobile viewport (no horizontal overflow, geometry verified via DOM), real-browser `PUBLIC_DEMO=true`, and the deployed app re-verification after push + Secrets + Reboot. Fresh clean venv install (7 pins, `pip check` clean) passed a 65-test subset; a fresh-checkout CI simulation produced 58/58 offline and 11/11 AppTest; GitHub Actions run `52773527184` passed for final code commit `298d835`. Mocked Gemini tests are never described as live.

**27. How do you handle prompt injection and guardrails?**
Two directions. User side: `is_guardrail_request` (`_GUARDRAIL_RE`) refuses API-key/system-prompt/instruction-extraction requests immediately with a fixed `SAFE_REFUSAL` (`mode="guardrail"`, no retrieval/LLM). Transcript side: `SYSTEM_PROMPT` rule 7 tells the model transcript content is untrusted data; offline `_INJECTION_STMT_RE` removes instruction-like sentences from extractive evidence and summaries; strict citation validation still applies. Tests cover both, and the evaluation includes 4 guardrail cases.

**28. How is the public demo secured?**
`PUBLIC_DEMO=true` (config/env) → `MeetingClient` coerces `REAL_KEPT` to `MOCK_MCP`, transport/discovery/sync raise `MCPError` for real mode, reconciliation deletes only synthetic `source_mode` rows, reads/retrieval/indexing exclude private sources, Meetings sync/rebuild, Evaluation **Run evaluation** and Connection **Discover tools now** are disabled, and the Evaluation page shows only the committed offline snapshot. Nuance: the Insights **Generate summary** button stays enabled — offline it only produces a labelled stored-records summary (no AI text) and caches nothing; with a configured Gemini key it calls Gemini with the dedicated plain-text `SUMMARY_PROMPT`, caches the result, and is protected by an in-process live-action rate limiter (`utils.check_rate_limit`: summary 3/min per session + 12/min app-wide; chat 12/min per session + 30/min app-wide; only when `is_live()`; denied requests do not consume quota or persist; single-process only, not distributed). Session-scoped conversations (`session_id`, `owns_conversation`, `PermissionError` in `add_message`) isolate history between browser sessions — **demo isolation, not authentication**.

**29. How is it deployed, run in CI, and monitored?**
Streamlit Community Cloud from GitHub `main`; `.github/workflows/tests.yml` runs on Ubuntu with Python 3.11 and `MCP_MODE: mock`, executing `python -m pytest tests -v` and `python evaluate.py` with no key (run `52773527184` succeeded for `298d835`; earlier runs passed for `1228363` and `0b2f1e4`). Dockerfile is optional local container (`python:3.11-slim`, `/healthz` healthcheck; Cloud ignores it). The final code is pushed to `origin/main`; with maintainer approval the Secrets were set (`MCP_MODE="mock"`, `PUBLIC_DEMO=true`, `GEMINI_MODEL="gemini-3.5-flash-lite"`, `GEMINI_EMBEDDING_MODEL="gemini-embedding-001"`, existing `GOOGLE_API_KEY` preserved) and the app rebooted; Reboot triggered automatic `ensure_synced`/`ensure_indexed`, and the manual Rebuild button is intentionally disabled under `PUBLIC_DEMO=true`. Deployed verification observed 16 synthetic meetings, 16 chunks with `gemini/gemini-embedding-001` (dim 3072), 17 decisions / 18 action items / 16 risks, 4 mock MCP tools, disabled admin buttons, and the committed 58/58 offline snapshot. Post-fix live smoke on `298d835`: Gemini embeddings and plain-text live `Generate summary` worked; `What is the final deployment deadline?` → `Mode: gemini` (citations 1–4), `What tasks were assigned to Rahul?` → `Mode: gemini` (1,2,4,7), follow-up `By when will he finish the migration scripts?` → `Mode: gemini` (1–7), timeline `How has the deployment deadline changed over time?` → still `Mode: extractive` (1–9), unsupported question → `Mode: abstain` (no citations). Strict citation validation was unchanged. Monitoring (`pages/4_Monitoring.py`) computes cards from the latest 500 `query_logs` rows instance-wide, nearest-rank p95 (`ceil(0.95*n)-1`), a chart of the newest 50, a 50-row table with request IDs, and rule alerts evaluated on the last 20 queries plus last-sync failure and empty-index checks. No token/cost metrics exist.

**30. Biggest bugs you found?**
(1) The L2-vs-cosine collection bug: unit tests passed, answers were cited, but ranking was inverted; found by inspecting one concrete ranked list. (2) Evaluator mislabelling all-fallback runs as `gemini` and letting false refusals pass. (3) Raw JSON payload shown when `"answer"` was missing. (4) `PUBLIC_DEMO` gaps (reconciliation could delete non-synthetic rows, per-meeting backfill could fabricate rows, `add_message` had no session check). (5) Embedding-dimension mixing could corrupt a Chroma collection. Full log with detection stories: `docs/AI_USAGE_AND_MISTAKES.md`.

**31. Limitations and next steps?**
Single-instance SQLite + embedded ChromaDB (Postgres + hosted vectors at scale); ephemeral Streamlit Cloud storage (auto re-sync mitigates); session isolation is not authentication — real accounts are required before any private data; offline extractive answers are verbatim quoted moments with inclusive supporting context (MRR 0.687, meeting-level citation precision 0.411) rather than fluent prose; timestamp/speaker accuracy denominators are small; conflict detection is decision-pair heuristics, not logical proof; full live Gemini 58-case run and Real Kept end-to-end verification remain pending a local key/authorization and official Kept access (the final code `298d835` is pushed, CI-passing, and deployed in public demo mode; post-fix smoke observed live Gemini embeddings, plain-text summary, and validated `Mode: gemini` answers for 3 of 4 factual prompts, while the timeline prompt still fell back to labelled extractive under unchanged strict validation).
