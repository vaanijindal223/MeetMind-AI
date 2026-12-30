# Interview Guide — MeetMind AI (30 questions, simple answers)

> Companion: `docs/Interview_Theory.docx` (same content, Word format).

## Elevator pitch (30 seconds)
"MeetMind AI answers questions across past meetings and cites the exact speaker moment each answer came from — and says when it doesn't know. Meetings arrive via MCP, are stored in SQLite, chunked, embedded into ChromaDB, and Gemini answers only from retrieved evidence with validated citations."

## Architecture & concepts

**1. What problem does it solve?** Finding one fact ("final deadline?") across hundreds of transcripts currently means manual search. MeetMind turns that into a question with auditable sources.

**2. What is RAG?** Retrieval-Augmented Generation: retrieve relevant evidence first, then let the LLM answer *from that evidence only*. Library analogy: a librarian who may only answer from books, and must show the page.

**3. What is an embedding?** Text converted to numbers capturing meaning. Similar meanings → nearby numbers, so "deadline" matches "due date" even though words differ.

**4. Why chunk at all?** Whole transcripts dilute relevance and hit context limits. ~400-word speaker-turn chunks with 60-word overlap balance precision/context; max size is hard-enforced (v1 bug produced 460-word chunks — fixed and regression-tested).

**5. Why ChromaDB *and* SQLite?** SQLite = exact records (meetings, chats, logs). ChromaDB = similarity search over vectors. Different jobs; neither replaces the other.

**6. Why cosine space matters?** Embeddings are compared by angle (cosine). Our v1 collection accidentally used L2 default → negative scores → inverted ranking. Fixed with versioned cosine collection; M15 now ranks #1 for the deadline question.

**7. How do citations work?** IDs [1..n] are assigned by code *before* prompting. Citations are built from the exact transcript segment (speaker, role, timestamp, text). Missing timestamp → "Timestamp unavailable", never invented.

**8. How do you stop hallucination?** Evidence-only prompt + pre-assigned citation IDs + post-generation strict validation (factual answer with zero citations is rejected) + one constrained retry + extractive fallback + abstention.

**9. What is abstention?** If evidence is insufficient after one reformulated retry, the app says exactly: "I couldn't find sufficient information..." instead of guessing. Measured abstention accuracy: 1.000 on eligible cases.

**10. How are follow-ups handled?** Only genuine follow-ups (pronouns/fragments like "Who approved it?") are resolved against the last user turn. Topic switches ("What is the audit retention?") are *not* glued to history — tested both ways.

**11. What is MCP and why use it?** Model Context Protocol — a standard way for apps to discover and call tools on servers. Our client discovers tools at runtime (`list_tools`) and validates by input schema; it never hardcodes a vendor's tool names.

**12. How does Kept integration work?** Configured by `MCP_MODE=real` + `KEPT_MCP_URL/TRANSPORT/TOKEN` from Kept's official docs. Honest status: implemented, pending external verification — we never invented endpoints. Mock mode (verified) speaks real MCP over stdio to our synthetic server through the *same* code path.

**13. What are the three data modes?** MOCK_MCP (verified, stdio to mock server), REAL_KEPT (pending verification), LOCAL_JSON (explicit offline file fallback, labelled not-MCP).

**14. Why Streamlit?** One Python process for UI + backend, one-command run (`streamlit run app.py`), deployable free on Streamlit Cloud. Trade-off: not a multi-user enterprise frontend.

**15. Why Python?** The whole AI/MCP ecosystem (google-genai, mcp SDK, chromadb) is Python-first; also the language of the course stack.

## Pipeline & data

**16. Walk me through ingestion.** Fetch via MCP → normalise (structured segments) → validate mandatory fields → hash-based dedup (metadata-aware) → SQLite `pending` → chunk → Gemini embeddings → replace vectors → mark `indexed`, log sync.

**17. How are duplicates prevented?** Content hash over title+date+project+participants+URL+summary+transcript. Second sync imports 0 (tested). Title-only edits are detected as changes.

**18. How do filters work?** Meeting/project/participant/speaker/date-range filters are applied to the full corpus *before* ranking/limiting — results can't be lost by an early global top-k cut.

**19. Why hybrid ranking?** Semantic search catches paraphrases; BM25 catches exact rare terms (names, dates, codes). Combined 65/35 min-max normalised, plus title/speaker boosts and a per-meeting diversity cap.

**20. Cross-meeting example?** "How has the deadline changed?" → timeline intent detection widens retrieval to 1 chunk/meeting across top-8, prompt requires chronological proposed→revised→confirmed with reasons. No dates/IDs hardcoded — generic logic.

**21. What if embeddings change model?** Index stores a signature {provider, model, dim}. Mismatch → rebuild; query vectors of wrong dim are refused rather than silently searched.

**22. What happens without an API key?** Labelled offline mode: deterministic local embeddings + extractive answers quoted from chunks. Never fake LLM output. The UI banner says so.

## Evaluation, testing, security

**23. How is evaluation computed?** 58 versioned cases (originals preserved + new, dev/held-out split). Eligible-only metrics: retrieval hit 0.959, Recall@K 0.922, MRR 0.652, citation validity/timestamp/speaker 1.000, correctness 0.756, abstention 1.000 (offline run). Original-24 subset: 20/24 vs 13/24 baseline.

**24. Why did v1 evaluation mislead?** Free retrieval credit when no meetings were expected, citation credit for uncited answers, exact-substring correctness. All fixed; failure *reasons* are now recorded per case.

**25. Which original questions still fail offline?** Q04/Q16 (rubric expects exact phrases "client approval"/"MFA" that correct extractive answers paraphrase) and Q07/Q08 (all-of-three-facts across meetings in one extractive answer). Retrieval passes on all four; live Gemini mode was verified separately. Honest, documented.

**26. Testing strategy?** 70 tests: parsing, chunk bounds, strict citations, hybrid retrieval, dynamic insights on a *foreign* dataset, DB migration + session isolation, real stdio MCP integration, embedding-compatibility guard, evaluator units + full dev-split run, AppTest for all 7 pages. Core coverage 82%. No paid calls in CI.

**27. Prompt injection?** Meeting text is untrusted: evidence-only system prompt, pre-retrieval guardrail refusal for credential/system-prompt requests (never returns unrelated content), plus tests and eval cases for both user-side and transcript-side injection.

**28. Privacy in public deployment?** Synthetic data only; session-scoped history (explicitly *not* authentication); sync/rebuild/eval-run disabled under `PUBLIC_DEMO=true`; questions truncated in logs; keys only in env/Secrets.

## Deployment, monitoring, trade-offs

**29. How is it deployed/monitored?** Streamlit Community Cloud from GitHub `main`; CI on GitHub Actions runs tests + evaluator. Monitoring page computes totals, abstention/error rates, avg/p95 latency, guardrail events and sync failures from SQLite logs, with rule-based alerts. No fabricated token/cost numbers.

**30. Biggest bug you found?** The L2-vs-cosine collection bug: tests passed, answers were cited, yet ranking was inverted. Found by reproducing the audit's low retrieval score and inspecting one concrete ranked list. Fixed by versioned cosine recreation. (Full log: `docs/AI_USAGE_AND_MISTAKES.md`.)

**31. Limitations & next steps?** Single-user SQLite/Chroma (needs Postgres + hosted vectors at scale); ephemeral cloud storage (auto re-sync mitigates); conflict detection is evidence-pair heuristics, not proof; real Kept pending credentials; per-user auth required before any private data.
