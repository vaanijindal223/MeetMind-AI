import json, re, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import pytest
import evaluate as ev

BASE = Path(__file__).resolve().parent.parent

def test_correctness_alternatives():
    case = {"expected_facts": [], "expected_facts_any": [["client approval", "release train"], ["December"]]}
    assert ev._correct(case, "moved because of client approval and release train slots")
    assert ev._correct(case, "final date is December 30")
    assert not ev._correct(case, "no relevant facts here")

def test_correctness_all_facts_required():
    case = {"expected_facts": ["December 30", "client"], "expected_facts_any": []}
    assert ev._correct(case, "December 30 approved by the client")
    assert not ev._correct(case, "December 30")

def test_p95():
    assert ev._pct95([]) == 0.0
    assert ev._pct95([10] * 20) == 10
    assert ev._pct95(list(range(1, 101))) == 95

def test_dataset_v2_shape_and_originals_preserved():
    v1 = json.loads((BASE / "data" / "evaluation_questions.json").read_text(encoding="utf-8"))
    v2 = json.loads((BASE / "data" / "evaluation_questions_v2.json").read_text(encoding="utf-8"))
    assert len(v2) >= 50
    orig_in_v2 = [c for c in v2 if c.get("original")]
    assert len(orig_in_v2) == len(v1) == 24
    v1_qs = {q["question"] for q in v1}
    assert {c["question"] for c in orig_in_v2} == v1_qs  # immutable baseline preserved verbatim
    assert {c["split"] for c in v2} == {"dev", "heldout"}
    cats = {c["category"] for c in v2}
    for needed in ("follow-up", "guardrail", "ambiguous", "summary", "timestamp-speaker"):
        assert needed in cats, cats
    assert any(c["category"] == "guardrail" and c["expected_abstain"] for c in v2)

    # Step 2: every rubric-bearing field of the original 24 must be verbatim identical to v1.
    v1_by_q = {q["question"]: q for q in v1}
    rubric_fields = ("expected_facts", "expected_facts_any", "expected_meeting_ids",
                     "expected_timestamps", "expected_speakers", "expected_abstain", "history", "category")
    for c in orig_in_v2:
        ref = v1_by_q[c["question"]]
        for f in rubric_fields:
            expected = ref.get(f, [])
            assert c.get(f, []) == expected, f"Rubric altered on {c['question']} field {f}: {c.get(f)} != {ref.get(f)}"

def test_rubric_files_unmodified_against_git_head():
    import subprocess
    for rel in ("data/evaluation_questions_v2.json", "data/evaluation_questions.json"):
        head = subprocess.run(["git", "show", f"HEAD:{rel}"], cwd=str(BASE), capture_output=True, text=True)
        if head.returncode == 0:
            cur = (BASE / rel).read_text(encoding="utf-8")
            norm = lambda s: [json.dumps(x, sort_keys=True) for x in json.loads(s)]
            assert norm(cur) == norm(head.stdout), f"{rel} differs from HEAD rubric"

def test_no_hardcoded_answers_names_dates_or_meeting_ids_in_rag():
    src = (BASE / "rag.py").read_text(encoding="utf-8")
    meetings = json.loads((BASE / "data" / "sample_meetings.json").read_text(encoding="utf-8"))["meetings"]
    for m in meetings:
        assert not re.search(r"[\"']" + re.escape(m["meeting_id"]) + r"[\"']", src), f"Hardcoded ID {m['meeting_id']}"
        for p in m.get("participants") or []:
            assert p not in src, f"Hardcoded person name {p} in rag.py"
    for dt in ("December 30", "December 20", "December 25"):
        assert dt not in src

def test_run_evaluation_dev_split_end_to_end(tmp_path, monkeypatch):
    """Full evaluator path on the dev split with a throwaway DB and out_path
    (offline-safe: committed snapshot and default index DB are never touched)."""
    import rag as rag_mod
    from database import Database
    from mcp_client import MeetingClient
    from utils import normalize_meeting
    from config import CONFIG
    monkeypatch.setitem(CONFIG, "database_path", str(tmp_path / "index_meta.db"))
    saved_store, saved_sig = rag_mod._store, rag_mod._probe_sig
    try:
        store = rag_mod.VectorStore(str(tmp_path / "chroma"))
        rag_mod._store = store
        db = Database(str(tmp_path / "eval.db"))
        MeetingClient(mode="mock").sync_meetings(db)
        out = ev.run_evaluation("dev", db=db, out_path=tmp_path / "dev_results.json")
        s = out["summary"]
        assert s["total"] == 29 and s["passed"] + s["failed"] == 29
        assert s["passed"] == 29, [r["question"] for r in out["results"] if not r["passed"]]
        assert s["retrieval_hit_rate"] == 1.0 and s["citation_validity"] == 1.0
        assert out["provider"] == "local-extractive" and out["embedding_provider"] == "local"
        assert Path(out["saved_to"]).exists()
        assert db.list_evaluation_runs(1), "run must be persisted to evaluation_runs"
    finally:
        rag_mod._store, rag_mod._probe_sig = saved_store, saved_sig

def test_embedding_compatibility_guard(tmp_path):
    import rag as rag_mod
    from rag import VectorStore, index_meetings
    from utils import normalize_meeting
    store = VectorStore(str(tmp_path / "compat"))
    m = normalize_meeting({"meeting_id": "C1", "title": "T", "date": "2026-01-01",
                           "participants": [], "project": "P", "summary": "",
                           "transcript": "A B: the final deadline is confirmed for June 1."})
    index_meetings([m], store=store)
    assert rag_mod.index_compatible(store) is True
    saved = rag_mod._probe_sig
    rag_mod._probe_sig = {"provider": "gemini", "model": "other-model", "dim": 768, "version": "1"}
    try:
        assert rag_mod.index_compatible(store) is False
    finally:
        rag_mod._probe_sig = saved

# ---------------- Regression tests: baseline failures + false refusals ----------------
# 11 original baseline failures: [4, 7, 8, 16, 30, 34, 39, 42, 47, 48, 56]
# + 2 false refusals (18, 46) exposed by auditing incorrect_refusal_rate (strict pass rule).
BASELINE_FAILED_1BASED = [4, 7, 8, 16, 18, 30, 34, 39, 42, 46, 47, 48, 56]

@pytest.fixture(scope="module")
def bench_store(tmp_path_factory):
    import rag as rag_mod
    from mcp_client import MeetingClient
    from database import Database
    d = tmp_path_factory.mktemp("bench")
    db = Database(str(d / "b.db"))
    from mcp_client import MeetingClient as MC
    # Load via mock client normalisation without network; offline embeddings guaranteed by key absence in tests
    ms = MC(mode="local_json").list_meetings()
    ms = [dict(m, source_mode="mock_mcp") for m in ms]
    db_meetings = ms
    for m in ms:
        db.upsert_meeting(m)
    store = rag_mod.VectorStore(str(d / "chroma"))
    rag_mod.index_meetings(db.list_meetings(), store=store)
    return store

@pytest.mark.parametrize("pos", BASELINE_FAILED_1BASED)
def test_baseline_11_failures_now_pass(pos, bench_store):
    from rag import answer_question, validate_citations
    cases = json.loads((BASE / "data" / "evaluation_questions_v2.json").read_text(encoding="utf-8"))
    case = cases[pos - 1]
    r = answer_question(case["question"], history=case.get("history") or [], store=bench_store)
    assert r["mode"] in ("extractive", "gemini"), f"{pos} {case['question']} abstained"
    assert ev._correct(case, r["answer"]), f"{pos} missing facts: {r['answer'][:300]}"
    if case.get("expected_meeting_ids"):
        assert set(case["expected_meeting_ids"]) & {c["metadata"]["meeting_id"] for c in r["context"]}
    assert validate_citations(r["answer"], r["citations"], context=r["context"]), f"{pos} citation validation failed"


def test_false_refusal_fails_case_and_fallback_never_labelled_gemini(tmp_path, monkeypatch):
    """Strict evaluator contract: abstaining on an answerable question fails `passed`,
    and a run of pure extractive answers is never labelled provider='gemini'."""
    import rag as rag_mod
    from rag import NO_ANSWER
    from database import Database
    from config import CONFIG
    monkeypatch.setitem(CONFIG, "database_path", str(tmp_path / "meta.db"))
    saved_store = rag_mod._store
    store = rag_mod.VectorStore(str(tmp_path / "chroma"))
    monkeypatch.setattr(rag_mod, "_store", store)
    monkeypatch.setattr(rag_mod, "_probe_sig", None)
    db = Database(str(tmp_path / "e.db"))
    try:
        # Always abstain: only the 9 expected-abstain cases may pass.
        monkeypatch.setattr(ev, "answer_question", lambda q, history=None, store=None: {
            "answer": NO_ANSWER, "citations": [], "context": [], "mode": "abstain"})
        out = ev.run_evaluation("all", db=db, out_path=tmp_path / "abstain_all.json")
        s = out["summary"]
        assert s["incorrect_refusal_rate"] == 1.0
        assert s["abstention_accuracy"] == 1.0
        assert s["passed"] == 9 and s["total"] == 58

        # Gemini client 'configured' (is_live True) but all answers are extractive fallback:
        monkeypatch.setattr(ev, "is_live", lambda: True)
        monkeypatch.setattr(ev, "answer_question", lambda q, history=None, store=None: {
            "answer": "irrelevant", "citations": [], "context": [], "mode": "extractive"})
        import shutil
        (tmp_path / "data").mkdir(exist_ok=True)
        shutil.copy(BASE / "data" / "evaluation_questions_v2.json", tmp_path / "data" / "evaluation_questions_v2.json")
        monkeypatch.setattr(ev, "BASE", tmp_path)  # redirect default output dir to tmp
        out2 = ev.run_evaluation("all", db=db)  # out_path omitted
        assert out2["provider"] == "local-extractive"
        assert out2["generation_model"].startswith("none")
        # Effective provider is pure local-extractive, so offline filename is accurate.
        assert Path(out2["saved_to"]) == tmp_path / "data" / "evaluation_results.json"
        assert json.loads(Path(out2["saved_to"]).read_text(encoding="utf-8"))["provider"] == "local-extractive"

        # When verified Gemini answers exist, default output switches away from offline snapshot.
        monkeypatch.setattr(ev, "answer_question", lambda q, history=None, store=None: {
            "answer": rag_mod.NO_ANSWER, "citations": [], "context": [], "mode": "abstain"})
        # Simulate a run with >=1 verified gemini answer by patching mode counts via a mixed answer_question:
        real_aq = rag_mod.answer_question
        calls = {"n": 0}
        def mixed_aq(q, history=None, store=None):
            calls["n"] += 1
            r = real_aq(q, history=history, store=store)
            if calls["n"] == 1:
                r = dict(r, mode="gemini")  # evaluator counts modes reported by pipeline; unit-tests file routing only
            return r
        monkeypatch.setattr(ev, "answer_question", mixed_aq)
        out3 = ev.run_evaluation("all", db=db)
        assert out3["summary"]["gemini_verified_answers"] >= 1
        assert out3["provider"] in ("gemini", "mixed-gemini+extractive-fallback")
        assert Path(out3["saved_to"]).name == "evaluation_results_live.json"
    finally:
        rag_mod._store = saved_store

# ---------------- Fresh fictional dataset generalization (Step 3/4) ----------------
FRESH_RAW = [
    {"meeting_id": "Z00", "title": "Early Launch Plan", "date": "2026-01-12",
     "participants": ["Viktor Lind", "Nadia Okafor"], "project": "Halcyon", "summary": "Early launch proposal.",
     "transcript": "[11:00] Viktor Lind (PM): We propose pilot launch on March 20 subject to vendor readiness."},
    {"meeting_id": "Z01", "title": "Vendor Onboarding", "date": "2026-02-03",
     "participants": ["Nadia Okafor", "Viktor Lind"], "project": "Halcyon", "summary": "Vendor portal onboarding kickoff.",
     "transcript": ("[09:00] Viktor Lind (PM): The vendor onboarding budget is 60 thousand euros.\n"
                    "[09:05] Nadia Okafor (Architect): Two-factor authentication is required for vendor portal admins.\n"
                    "[09:10] Viktor Lind (PM): Onboarding training starts March 2."),
     "decisions": [{"text": "2FA is mandatory for vendor portal administrators", "status": "Confirmed"}],
     "action_items": [{"task": "Draft vendor onboarding checklist", "assignee": "Nadia Okafor",
                       "deadline": "2026-02-20", "status": "Open"}]},
    {"meeting_id": "Z02", "title": "Platform Status", "date": "2026-02-10",
     "participants": ["Nadia Okafor", "Viktor Lind", "Meera Krishnan"], "project": "Halcyon",
     "summary": "Platform defect and engineering status.",
     "transcript": ("[10:00] Meera Krishnan (QA Lead): The vendor onboarding page has 14 open UI defects.\n"
                    "[10:05] Nadia Okafor (Architect): I will refactor token validation and update the audit schema by Friday."),
     "action_items": [{"task": "Refactor token validation", "assignee": "Nadia Okafor", "deadline": "2026-02-24", "status": "Open"},
                      {"task": "Update audit schema", "assignee": "Nadia Okafor", "deadline": "2026-02-26", "status": "Open"}]},
    {"meeting_id": "Z04", "title": "Launch Readiness", "date": "2026-02-17",
     "participants": ["Viktor Lind", "Meera Krishnan"], "project": "Halcyon", "summary": "Launch readiness review.",
     "transcript": ("[14:00] Viktor Lind (PM): Pilot launch is scheduled for April 10.\n"
                    "[14:05] Meera Krishnan (QA Lead): The launch slipped because payment certification failed.\n"
                    "[14:10] Viktor Lind (PM): Client approval is confirmed.\n"
                    "[14:15] Viktor Lind (PM): Pilot launch moved from March 20 to April 10."),
     "action_items": [{"task": "Rehearse rollback runbook", "assignee": "Meera Krishnan", "deadline": "2026-03-30", "status": "Open"}]},
]

@pytest.fixture(scope="module")
def fresh_store(tmp_path_factory):
    import rag as rag_mod
    from utils import normalize_meeting
    store = rag_mod.VectorStore(str(tmp_path_factory.mktemp("fresh") / "chroma"))
    ms = [normalize_meeting(m, "mock") for m in FRESH_RAW]
    rag_mod.index_meetings(ms, store=store)
    return store

def test_fresh_reason_and_adjacent_approval(fresh_store):
    from rag import answer_question, validate_citations
    r = answer_question("Why did the pilot launch date change?", store=fresh_store)
    assert r["mode"] != "abstain" and "certification failed" in r["answer"]
    assert validate_citations(r["answer"], r["citations"])

def test_fresh_multiple_tasks_one_person_and_cross_meeting(fresh_store):
    from rag import answer_question
    r = answer_question("What tasks are assigned to Nadia Okafor?", store=fresh_store)
    assert "Draft vendor onboarding checklist" in r["answer"]
    assert "Refactor token validation" in r["answer"] and "Update audit schema" in r["answer"]
    r2 = answer_question("What tasks are assigned to Meera Krishnan?", store=fresh_store)
    assert "Rehearse rollback runbook" in r2["answer"], "action living only in structured records must be included"

def test_fresh_security_acronym_bridge_and_deadline(fresh_store):
    from rag import answer_question
    r = answer_question("What is mandatory for vendor portal admin login security?", store=fresh_store)
    assert "Two-factor" in r["answer"] and "2FA" in r["answer"]
    r2 = answer_question("When is the deadline for Nadia Okafor's checklist?", store=fresh_store)
    assert "February 20" in r2["answer"] or "20" in r2["answer"]

def test_fresh_multiple_facts_and_chronological(fresh_store):
    from rag import answer_question
    r = answer_question("What is the vendor onboarding budget and when does onboarding training start?", store=fresh_store)
    assert "60 thousand" in r["answer"] and "March 2" in r["answer"]
    rt = answer_question("How has the pilot launch date changed over time?", store=fresh_store)
    assert "March 20" in rt["answer"] and "April 10" in rt["answer"]
    assert rt["answer"].find("propose pilot launch") < rt["answer"].find("Pilot launch is scheduled")

def test_fresh_summary_title_disambiguation(fresh_store):
    from rag import answer_question, validate_citations
    r = answer_question("Summarize the vendor onboarding meeting.", store=fresh_store)
    mids = {c["meeting_id"] for c in r["citations"]}
    assert mids == {"Z01"}, f"summary targeted wrong meeting(s): {mids}"
    assert "Two-factor" in r["answer"] and "14 open UI defects" not in r["answer"]
    assert validate_citations(r["answer"], r["citations"])
    r2 = answer_question("Summarize the platform status meeting.", store=fresh_store)
    assert {c["meeting_id"] for c in r2["citations"]} == {"Z02"}

def test_fresh_explicit_and_implicit_followup(fresh_store):
    from rag import answer_question
    hist = [{"role": "user", "content": "What is the vendor onboarding budget?"},
            {"role": "assistant", "content": "The vendor onboarding budget is 60 thousand euros."}]
    r = answer_question("Who mentioned it?", history=hist, store=fresh_store)
    assert r["mode"] != "abstain" and "Viktor Lind" in r["answer"]
    # topic switch must NOT glue old history
    r2 = answer_question("When does onboarding training start?", history=hist, store=fresh_store)
    assert "March 2" in r2["answer"]
