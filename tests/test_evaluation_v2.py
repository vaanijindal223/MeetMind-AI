import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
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

def test_run_evaluation_dev_split_end_to_end(tmp_path):
    """Full evaluator path on the dev split with a throwaway DB (offline-safe)."""
    from database import Database
    db = Database(str(tmp_path / "eval.db"))
    out = ev.run_evaluation("dev", db=db)
    s = out["summary"]
    assert s["total"] == 29 and s["passed"] + s["failed"] == 29
    assert s["retrieval_hit_rate"] is not None and s["citation_validity"] in (0.0, 1.0)
    assert out["results"] and "answer" in out["results"][0]
    assert db.list_evaluation_runs(1), "run must be persisted to evaluation_runs"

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
    # Simulate a provider/model switch: stored signature no longer matches probe.
    saved = rag_mod._probe_sig
    rag_mod._probe_sig = {"provider": "gemini", "model": "other-model", "dim": 768, "version": "1"}
    try:
        assert rag_mod.index_compatible(store) is False
    finally:
        rag_mod._probe_sig = saved
