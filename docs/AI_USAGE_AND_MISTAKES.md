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
  normalisation. Result: M15 ranks #1 (hybrid 1.000). After that fix retrieval
  hit was 0.959 in the earlier v2 milestone; after this cycle's generic fixes
  the final offline evaluation (58 cases) reaches **retrieval hit 49/49 = 1.000**.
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

### 11. Gemini error handling masked root causes and retried the wrong errors
- **Mistake:** the `.text` access was not isolated, so blocked/empty-candidate exceptions were swallowed into a generic error; and every exception went through the same retry loop, sleeping/retrying on non-retryable failures (bad request, auth error, 404) as if they were rate limits. `last_error` did not say what failed.
- **Detected:** code review while writing the Gemini contract tests; mocking a non-429 exception showed the call repeating unnecessarily, and a blocked `.text` failure produced a vague error category.
- **Fix:** `llm.generate_text` now retries **only** HTTP 429 (max 3 attempts, 0.5 s then 1.0 s backoff) and returns `None` immediately for any non-429 exception; `.text` access is wrapped so a raising property records `resp_text:<ExceptionType>` and empty text records `empty_or_invalid_response`, both returning `None` at once. Only exception type names are stored — never keys or prompts. Contract tests `test_04`–`test_07` lock this behaviour.
- **Lesson:** "retry on error" is wrong unless you classify errors first; otherwise you burn quota and hide the real cause.

### 12. Raw JSON leaked to the user when the `answer` field was missing
- **Mistake:** `_parse_gemini_json` fell back to returning the raw model text whenever parsing failed or the JSON had no usable `"answer"`. A response like `{"citations":[1]}` or a truncated JSON object could therefore be displayed verbatim as the answer.
- **Detected:** unit review of the parse fallback when adding the answer-field check.
- **Fix:** a `looks_json` flag (text starts with `{`, or matches a fenced-JSON opener) now forces `("", [])` for any JSON-shaped response that lacks a string `"answer"`. `generate_answer` then breaks out and uses the labelled extractive fallback. Covered by `test_09_parse_gemini_json_requires_answer_field`.
- **Lesson:** a parser's "best effort" fallback can become a UI leak; validate the shape you asked for.

### 13. The v2 evaluator gave a free pass to false refusals and mislabelled fallback runs as Gemini
- **Mistake (two related flaws):** (a) an answerable case that abstained was not failed by `passed`, so "false refusals" (positions 18 and 46 at session start) could coexist with a passing run; (b) the summary's `provider` was derived from whether a Gemini client was *configured*, so a run in which every single answer fell back to extractive was still reported as `"gemini"`.
- **Detected:** baseline trace of the 13 failing positions showed two of them were refusals that the old rule did not penalise; inspecting the summary beside per-case modes showed the provider label contradiction.
- **Fix:** a false refusal on an answerable case now fails `passed`; `provider` is derived from observed generation-mode counts (`local-extractive` when zero Gemini answers, `gemini` when all answered, `mixed-gemini+extractive-fallback` otherwise); `generation_modes` and `llm_stats` are embedded in the summary. `fallback_extractive_answers` vs `gemini_verified_answers` are reported separately.
- **Lesson:** the evaluator is part of the product. An optimistic label is a false claim even when the raw numbers are real.

### 14. Local 384-dim fallback vectors could be mixed into a Gemini-dimension Chroma collection
- **Mistake:** when Gemini embeddings failed (quota/network), `embed_texts` fell back to local 384-dim vectors per batch. If a collection built with Gemini embeddings (768/3072-dim) already existed, `index_meetings` could upsert different-dimension vectors into it or query it with a mismatched vector, corrupting or crashing search.
- **Detected:** contract-test design for embedding failure on a pre-populated store + inspecting the `embed_texts` loop.
- **Fix:** three layers: (1) `embed_texts` falls back the **whole batch** to local on any failure or partial/short/empty vector (never mixes providers in one batch); (2) `index_meetings` embeds all chunks **first**, and only after success checks `space_changed` (stored dim mismatch or previous signature provider/model/dim change) and resets/recreates the collection before upserting — a failed embed leaves the old index untouched; (3) `retrieve_context` and `VectorStore.search` refuse a query whose dimension differs from the stored signature (return `[]` → abstain) and compare memory-store vectors only when dims match.
- **Lesson:** vector stores are schema-bound. Treat embedding dimension as a hard invariant, not an implementation detail.

### 15. `PUBLIC_DEMO` had three real escape hatches
- **Mistake:** (a) full-snapshot reconciliation deleted any DB meeting missing from the fetched list, so a demo instance pointed at the mock source could delete real-imported rows; (b) the structured backfill ran per meeting, so it could fabricate decisions/action items for a meeting that intentionally had none; (c) `Database.add_message` wrote to any conversation id without checking the caller's `session_id`, so a crafted session could append to another session's conversation.
- **Detected:** security-focused audit of every write path that touches user-visible state.
- **Fix:** (a) reconciliation deletes only rows whose `source_mode` is `mock`/`mock_mcp`/`local_json` and never runs for `REAL_KEPT`; (b) `backfill_structured_from_segments` runs only when **both** the global `decisions` and `action_items` tables are empty (pre-v2 upgrade case), never per meeting; (c) `add_message(..., session_id=...)` raises `PermissionError("Conversation does not belong to this session")` before writing, `get_messages` joins on `session_id`, and `app.py` resets a foreign/missing conversation id on rerun. `tests/test_public_demo_security.py` (7 tests at the time; now 11 including 4 live-action rate-limit tests) and the session-isolation tests lock all of this.
- **Lesson:** "the button is disabled" is not a security boundary. Enforce the rule at the data layer too.

### 16. Insights selectbox collision and a p95 off-by-one check
- **Mistake:** the Insights "Meeting summaries" selectbox and expanders were labelled with `date · title`; two meetings sharing both produced duplicate option keys and the wrong meeting could be selected. Separately, the Monitoring p95 used an index formula that was not verified against a hand-computed sample.
- **Fix:** meeting option labels include the unique id — `f"{date} · {title} ({meeting_id})"`; Monitoring `pct()` uses nearest-rank `ceil(p/100 * n) - 1` clamped to the list, verified with 20 synthetic logs to return `"19 ms"` in `tests/test_ui_interactions.py`.
- **Lesson:** display labels are keys in Streamlit widgets. Make them unique with the real primary key.

### 17. My own tests were wrong twice (test-authoring mistakes)
- **Mistake:** (a) a dummy client built with `SimpleNamespace(models=None)` made `llm` probe the embedding signature fail/return an odd value, which made the app rebuild the index repeatedly and made timing-dependent assertions flaky; (b) the "no cross-session leak" chat test asserted on the whole rendered page, which included the *user's own echoed prompt* when the test typed the other session's secret text — a false positive.
- **Detected:** the first showed up as repeated index rebuild log lines and slow tests; the second when reading the assertion closely instead of trusting the red/green signal.
- **Fix:** tests now patch `get_client` and `_probe_sig` explicitly with a complete fake, and the leak test asserts only on assistant message text and citation entries (excluding the user echo) while checking both the DB rows and the UI.
- **Lesson:** a failing test can be the test's fault; a passing test can be too. Assert on the narrowest observable that actually proves the claim.

### 18. Test-runner and browser-driver misdiagnoses on Windows (process, not product)
- **Mistake / confusion:** (a) a test run launched via `Start-Process -PassThru` showed a null `ExitCode` and looked hung; (b) adding `faulthandler.dump_traceback_later(repeat=True)` produced an access violation (`0xc0000005` in `python311.dll`) while walking `pluggy` frames — a diagnostic tool crashing, not the app; (c) earlier AppTest runs hung inside `LocalScriptRunner.join()` because of unbounded pipe handles and shared DB state between tests; (d) the browser driver could read stale Streamlit DOM before the script reran; (e) `streamlit.exe` shims were blocked by the sandbox's Application Control policy.
- **Fix:** run tests synchronously in the foreground (`& python -m pytest tests -o addopts= *> $log`), launch Streamlit via `python -m streamlit run app.py`, isolate AppTest state in a temp DB via the `seeded_ui_env` fixture, and make the browser driver wait until `data-test-script-state` is `notRunning` **and** zero `[data-stale="true"]` elements remain for 3 consecutive polls.
- **Deferred minor UX items (documented, not hidden):** browser tab titles for sub-pages are not renamed, conflict-pair detection uses simple shared-topic words (some weak pairs possible), and Streamlit emits `use_container_width` deprecation warnings.
- **Lesson:** when a "hang" or crash reproduces only through your harness, suspect the harness first and isolate variables before changing product code.

### 19. Deployed live smoke exposed a raw JSON summary envelope and an unprotected quota path (found after push)
- **Mistake / gap:** (a) `llm.summarize_meeting` reused the chat `SYSTEM_PROMPT` (which demands a JSON reply: `Return JSON: {"answer": ...}`) and the deployed Insights **Generate summary** therefore rendered Gemini's raw JSON envelope as the summary text; (b) the public demo's `Generate summary` button and chat input could each call live Gemini without any per-session or app-wide rate limit, so a visitor could spend the shared API quota in a tight loop; (c) on the deployed app the suggested chat questions returned labelled `Mode: extractive` after strict citation validation, which is honest but had not been demonstrated live before deployment.
- **Detected:** real-browser smoke on https://meetmind-ai-app.streamlit.app/ after the maintainer applied Secrets and rebooted; the summary visibly began with `{"answer": ...}`, and the absence of any limiter was confirmed by reading `app.py` / `pages/2_Insights.py` before adding one.
- **Fix:** (a) a dedicated plain-text `SUMMARY_PROMPT` (`llm.py`) that explicitly says "NOT JSON" and requests the five sections, sent with `json_mode=False`; `tests/test_gemini_contract.py::test_03_generation_json_mode_and_model_config` asserts `"NOT JSON"` is present and `"Return JSON"` is absent; (b) `utils.check_rate_limit` — a thread-safe in-process sliding-window limiter applied only when `is_live()`: chat 12/min per session + 30/min app-wide, summary 3/min per session + 12/min app-wide, denied requests consume no quota and do not persist or log; 4 regression tests (2 unit, 2 AppTest) in `tests/test_public_demo_security.py`; (c) reports state exactly what the smoke observed: live embeddings and live summary worked, tested chat prompts fell back to labelled `extractive`/`abstain`, no validated live `Mode: gemini` chat answer was observed, and the full live 58-case evaluation was not run.
- **Lesson:** green mocked contract tests prove the code path is wired, not that a live third-party response will render well — a model asked for JSON when the UI wants prose will return JSON. Also, once a public demo has a real API key, quota protection is a product requirement, not an optional hardening; state scope limits (single process, not distributed) rather than overclaiming.
- **Caveats kept in the docs:** the limiter is per Streamlit process only (resets on reboot; not shared across replicas); offline extractive mode is unaffected. **Follow-up (2026-12-31):** the post-redeploy browser re-check was completed on commit `298d835` — uncached M02 rendered plain-text sections (`Discussion points`, `Decisions`, `Action items`, `Risks`, `Open questions`) with no raw JSON envelope. See entry 20.

### 20. Structured JSON citations were parsed and then discarded, so live Gemini answers fell back
- **Mistake / gap:** `rag.generate_answer` called `_parse_gemini_json(raw)` to get `(answer, citations)` but used only `answer`, throwing away the structured `citations` list. The prompt asked for JSON `{"answer": ..., "citations": [...]}`, so a live model could legitimately put cited IDs in that list without inline `[n]` markers. Grouped inline markers like `[1, 2]` were also not recognized. `validate_citations` (correctly strict) then rejected otherwise grounded answers, and the app retried once with the same mismatch before falling back to labelled `Mode: extractive`. Separately, the summary cache key did not include a prompt version, so an old raw-JSON summary could remain cached after the `SUMMARY_PROMPT` fix.
- **Detected:** focused fallback debugging: the deployed key and Gemini embedding/summary calls worked, so the issue was not credential/model availability; code inspection found the dropped `citations` list, and the pre-fix deployed smoke showed extractive on prompts that later returned `Mode: gemini` after the fix.
- **Fix (`298d835`):** normalize grouped markers, bind valid structured JSON citation IDs as explicit inline markers on uncited sentences, then still require the unchanged strict `validate_citations` to accept every claim; out-of-range IDs are ignored; clarify prompt/retry wording; add safe reason-code logs (no key/question/answer/transcript) and prompt-version the summary cache (`summary-prompt-v2`). Regression tests cover structured-only citations, grouped markers, fabricated-claim rejection, out-of-range rejection, log privacy, and cache-key versioning.
- **Result:** post-fix deployed smoke produced validated `Mode: gemini` answers with supporting citation expanders for the deadline question (citations 1–4), Rahul task question (1,2,4,7), and a follow-up (1–7); the timeline prompt still returned `Mode: extractive` and remains an honest blocker. Deployed post-fix summary on uncached M02 rendered plain text; the versioned cache ignored old cached JSON. Full live 58-case evaluation still not run (no local key/quota authorization).
- **Lesson:** when a model is asked for both a structured citation list and inline markers, the parser must consume both before validation. Never "fix" fallback by weakening the citation gate — bind valid citations first, then let the independent strict check reject fabricated claims. Also include prompt/schema versions in cache keys whenever output format changes.

## What AI assistance did well / where humans must stay in charge

AI assistance was effective at boilerplate, test scaffolding, and systematic
refactors, and at running the long verification loops. Every load-bearing
claim in this project was verified by execution: test runs, a reproduced
historical v1 baseline evaluation (13/24), a reproduced session-start v2
baseline (47/58, including 2 false refusals), live cloud logs from the earlier
v1 era, and concrete ranked-result inspection — ending at the final offline
result **58/58 (original-24 24/24)** with zero rubric edits. The most serious
bugs (vector space, evaluator leniency and provider mislabelling, PUBLIC_DEMO
escape hatches, mixed-dimension embeddings) all either *passed the existing
unit tests* or looked green in summary numbers — human-style skepticism and
concrete inspection, not test-green-ness, found them. The pre-fix live smoke
likewise showed that a deployed summary can leak a raw JSON envelope even when
mocked contract tests pass, and that a live key needs quota protection. The
focused follow-up found that live Gemini answers could be rejected because parsed
JSON `citations` were discarded before strict validation; binding valid citations
and normalizing grouped markers fixed the testable code gap without weakening the
gate. The full current evidence, deployment verification, and the honest score (8.5/10)
are in `docs/CTO_AUDIT.md` (addenda),
`docs/DEPLOYMENT_VERIFICATION_REPORT.md`, `docs/FINAL_SUBMISSION_CHECKLIST.md`,
and `docs/FINAL_BUILD_REPORT.md`.
