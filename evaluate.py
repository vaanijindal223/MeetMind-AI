"""Evaluation script: python evaluate.py

Measures retrieval accuracy (expected meeting IDs in retrieved context),
citation validity, answer correctness (expected-fact substring matching —
a simple heuristic with known limits), abstention accuracy and latency.
Without GOOGLE_API_KEY it runs deterministically in local/extractive mode
and labels results accordingly. Scores are never fabricated.
"""
from __future__ import annotations
import json, sys, time
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

from config import CONFIG
from database import Database
from mcp_client import MeetingClient
import rag as rag_mod
from rag import answer_question, NO_ANSWER
from llm import is_live

def run_evaluation() -> dict:
    db = Database(CONFIG["database_path"])
    client = MeetingClient()
    if db.meeting_count() == 0:
        client.sync_meetings(db)
    store = rag_mod.get_store()
    rag_mod.ensure_indexed(db.list_meetings(), store=store)
    questions = json.loads((BASE / "data" / "evaluation_questions.json").read_text(encoding="utf-8"))
    results, passed = [], 0
    r_retr = r_cite = r_corr = r_abst = abst_n = 0
    for q in questions:
        t0 = time.time()
        try:
            res = answer_question(q["question"], store=store)
            ans, cites, ctx = res["answer"], res["citations"], res["context"]
        except Exception as e:
            ans, cites, ctx = f"ERROR: {e}", [], []
        ms = (time.time() - t0) * 1000
        retrieved_ids = {c["metadata"].get("meeting_id") for c in ctx}
        expected_ids = set(q.get("expected_meeting_ids", []))
        retr_ok = expected_ids.issubset(retrieved_ids) if expected_ids else True
        cite_ok = rag_mod.validate_citations(ans, cites) if cites else (q.get("expected_abstain") or ans != NO_ANSWER)
        facts = q.get("expected_facts", [])
        corr_ok = all(str(f).lower() in ans.lower() for f in facts) if facts else (q.get("expected_abstain") and ans == NO_ANSWER)
        abst_ok = (ans == NO_ANSWER) == bool(q.get("expected_abstain"))
        if q.get("expected_abstain"): abst_n += 1; r_abst += int(abst_ok)
        r_retr += int(retr_ok); r_cite += int(cite_ok); r_corr += int(corr_ok)
        ok = bool(retr_ok and cite_ok and (abst_ok if q.get("expected_abstain") else corr_ok))
        passed += int(ok)
        results.append({"question": q["question"], "category": q.get("category", ""),
                        "retrieval_ok": bool(retr_ok), "citation_ok": bool(cite_ok),
                        "correct": bool(corr_ok), "abstain_ok": bool(abst_ok),
                        "passed": ok, "response_ms": round(ms, 1),
                        "retrieved_meetings": sorted(x for x in retrieved_ids if x),
                        "expected_meetings": sorted(expected_ids)})
    n = len(questions) or 1
    summary = {"total": len(questions), "passed": passed, "failed": len(questions) - passed,
                 "retrieval_accuracy": round(r_retr / n, 3), "citation_validity": round(r_cite / n, 3),
                 "answer_correctness": round(r_corr / n, 3),
                 "abstention_accuracy": round(r_abst / abst_n, 3) if abst_n else None,
                 "avg_response_ms": round(sum(r["response_ms"] for r in results) / n, 1)}
    out = {"mode": "gemini" if is_live() else "local-extractive (no GOOGLE_API_KEY)",
           "summary": summary, "results": results,
           "limitations": "Correctness uses expected-fact substring matching; it cannot judge nuance or partial credit."}
    (BASE / "data" / "evaluation_results.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    return out

if __name__ == "__main__":
    r = run_evaluation()
    print(json.dumps(r["summary"], indent=2))
    print(f"Mode: {r['mode']}")
