"""Evaluation v2 — corrected, versioned, eligible-only metrics.

Usage:
  python evaluate.py                # all v2 cases (original 24 preserved + new)
  python evaluate.py --split dev    # development split only
  python evaluate.py --split heldout

Fixes vs v1 (senior review):
- No automatic retrieval credit for cases without expected meetings (ineligible excluded).
- Citation validity requires >=1 real citation on answered factual cases (v1 gave credit for none).
- Correctness supports alternative phrasings (expected_facts_any groups).
- Retrieval, citation, timestamp/speaker accuracy are separate metrics, each
  computed only on eligible samples. LLM judging is NOT used (deterministic only).
Results (with actual answers, citations, timings, provider models) are saved to
data/evaluation_results.json when every generated answer is offline extractive
(provider="local-extractive") or to data/evaluation_results_live.json when any
answer is verified Gemini (provider="gemini" or "mixed-gemini+extractive-fallback"),
so live runs never overwrite the committed offline snapshot unless --out is passed.
All runs are also appended to the DB evaluation_runs table.
"""
from __future__ import annotations
import argparse, json, sys, time
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

from config import CONFIG
from llm import is_live
import rag as rag_mod
from rag import answer_question, NO_ANSWER, _content_words

APP_VERSION = "2.0.0"
DATASET_VERSION = "2.0"

def _pct95(values):
    if not values: return 0.0
    s = sorted(values)
    rank = -(-95 * len(s) // 100)  # nearest-rank: ceil(0.95 * n)
    return round(s[max(0, rank - 1)], 1)

def _correct(case, ans: str) -> bool:
    groups = case.get("expected_facts_any") or []
    if groups:
        return any(all(str(p).lower() in ans.lower() for p in g) for g in groups)
    facts = case.get("expected_facts") or []
    if facts:
        return all(str(f).lower() in ans.lower() for f in facts)
    return False

def run_evaluation(split: str = "all", db=None, out_path: str | Path | None = None) -> dict:
    from database import Database
    from mcp_client import MeetingClient
    db = db or Database(CONFIG["database_path"])
    if db.meeting_count() == 0:
        MeetingClient().sync_meetings(db)
    store = rag_mod.get_store()
    rag_mod.ensure_indexed(db.list_meetings(), store=store, db=db)
    all_cases = json.loads((BASE / "data" / "evaluation_questions_v2.json").read_text(encoding="utf-8"))
    cases = [c for c in all_cases if split == "all" or c.get("split") == split]
    results = []
    for q in cases:
        t0 = time.time()
        error = ""
        try:
            res = answer_question(q["question"], history=q.get("history") or [], store=store)
            ans, cites, ctx, mode = res["answer"], res["citations"], res["context"], res["mode"]
        except Exception as e:
            ans, cites, ctx, mode, error = "", [], [], "error", str(e)[:200]
        ms = (time.time() - t0) * 1000
        exp_ids = set(q.get("expected_meeting_ids", []))
        retr_ids = [c["metadata"].get("meeting_id") for c in ctx]
        retr_set = set(retr_ids)
        cited_ids = {c.get("meeting_id") for c in cites}
        is_abstain_case = bool(q.get("expected_abstain"))
        answered = mode in ("gemini", "extractive")
        retr_hit = bool(exp_ids & retr_set) if exp_ids else None
        recall = (len(exp_ids & retr_set) / len(exp_ids)) if exp_ids else None
        mrr = 0.0
        for rank, mid in enumerate(retr_ids, 1):
            if mid in exp_ids:
                mrr = 1.0 / rank; break
        cite_valid = None
        if answered:
            # Pass ground-truth retrieved context so validation cross-checks
            # meeting_ids and rebuilds moments from real chunks (same as prod).
            cite_valid = bool(cites) and rag_mod.validate_citations(ans, cites, context=ctx)
        cit_prec = (len(cited_ids & exp_ids) / len(cited_ids)) if (answered and exp_ids and cited_ids) else None
        cit_cov = (len(cited_ids & exp_ids) / len(exp_ids)) if (answered and exp_ids) else None
        exp_ts = set(q.get("expected_timestamps") or [])
        ts_acc = None
        if exp_ts and cites:
            ts_acc = any(c.get("timestamp") in exp_ts for c in cites)
        exp_spk = [s.lower() for s in (q.get("expected_speakers") or [])]
        spk_acc = None
        if exp_spk and cites:
            spk_acc = any(any(e in (c.get("speaker") or "").lower() for e in exp_spk) for c in cites)
        fact_words = _content_words(" ".join(q.get("expected_facts") or []))
        ev_support = None
        if answered and cites:
            ev_support = any(len(fact_words & _content_words(c.get("excerpt", ""))) >= 1 for c in cites) if fact_words else None
        correct = None if (is_abstain_case or mode in ("abstain", "guardrail", "error")) else _correct(q, ans)
        abst_ok = (mode in ("abstain", "guardrail")) if is_abstain_case else None
        refusal = (mode in ("abstain", "guardrail")) if not is_abstain_case else None
        passed = True
        if exp_ids and retr_hit is not None: passed = passed and bool(retr_hit)
        if answered and cite_valid is not None: passed = passed and cite_valid
        if not is_abstain_case and mode == "error": passed = False
        if is_abstain_case:
            passed = passed and bool(abst_ok)
        elif not answered:
            passed = False  # strict: false refusal on an answerable case fails the case
        elif correct is not None:
            passed = passed and bool(correct)
        results.append({
            "question": q["question"], "category": q.get("category", ""), "split": q.get("split", ""),
            "original": bool(q.get("original")), "mode": mode, "answer": ans[:600],
            "expected_facts": q.get("expected_facts", []), "expected_meetings": sorted(exp_ids),
            "retrieved_meetings": sorted({x for x in retr_set if x}),
            "retrieval_hit": retr_hit, "recall_at_k": recall, "mrr": round(mrr, 3),
            "citation_valid": cite_valid, "citation_precision": cit_prec, "citation_coverage": cit_cov,
            "timestamp_accuracy": ts_acc, "speaker_accuracy": spk_acc, "evidence_support": ev_support,
            "correct": correct, "abstain_ok": abst_ok, "incorrect_refusal": refusal,
            "citations": [{"id": c.get("id"), "meeting_id": c.get("meeting_id"), "speaker": c.get("speaker", ""),
                           "timestamp": c.get("timestamp", "")} for c in cites],
            "passed": bool(passed), "failure_reason": (error or _failure_reason(q, retr_hit, cite_valid, correct, abst_ok, mode)),
            "response_ms": round(ms, 1),
        })
    def agg(rows):
        def rate(key):
            vals = [r for r in rows if r.get(key) is not None]
            return (round(sum(1 for r in vals if r[key]) / len(vals), 3) if vals else None, len(vals))
        def mean(key):
            vals = [r[key] for r in rows if r.get(key) is not None]
            return round(sum(vals) / len(vals), 3) if vals else None
        times = [r["response_ms"] for r in rows]
        rh, rh_n = rate("retrieval_hit"); cv, cv_n = rate("citation_valid")
        cor, cor_n = rate("correct"); ab, ab_n = rate("abstain_ok")
        tsr, ts_n = rate("timestamp_accuracy"); skr, sk_n = rate("speaker_accuracy")
        def num(key):
            return sum(1 for r in rows if r.get(key) is True)
        return {
            "total": len(rows), "passed": sum(1 for r in rows if r["passed"]),
            "failed": sum(1 for r in rows if not r["passed"]),
            "retrieval_hit_rate": rh, "retrieval_eligible": rh_n, "retrieval_hits": num("retrieval_hit"),
            "recall_at_k": mean("recall_at_k"), "mrr": mean("mrr"),
            "citation_validity": cv, "citation_eligible": cv_n, "citations_valid_count": num("citation_valid"),
            "citation_precision": mean("citation_precision"), "citation_coverage": mean("citation_coverage"),
            "timestamp_accuracy": tsr, "timestamp_eligible": ts_n, "timestamp_correct": num("timestamp_accuracy"),
            "speaker_accuracy": skr, "speaker_eligible": sk_n, "speaker_correct": num("speaker_accuracy"),
            "evidence_support_rate": rate("evidence_support")[0],
            "answer_correctness": cor, "correctness_eligible": cor_n, "correct_count": num("correct"),
            "abstention_accuracy": ab, "abstention_eligible": ab_n, "abstention_correct": num("abstain_ok"),
            "incorrect_refusal_rate": rate("incorrect_refusal")[0],
            "avg_response_ms": round(sum(times) / len(times), 1) if times else 0.0,
            "p95_response_ms": _pct95(times),
            "error_rate": round(sum(1 for r in rows if r["mode"] == "error") / len(rows), 3) if rows else 0.0,
        }
    summary = agg(results)
    summary["by_split"] = {"dev": agg([r for r in results if r["split"] == "dev"]),
                           "heldout": agg([r for r in results if r["split"] == "heldout"])}
    summary["original_subset"] = agg([r for r in results if r["original"]])
    live = is_live()
    mode_counts = {m: sum(1 for r in results if r["mode"] == m)
                   for m in ("gemini", "extractive", "abstain", "guardrail", "error")}
    n_gem, n_ext = mode_counts["gemini"], mode_counts["extractive"]
    # Never label an extractive fallback answer (or a run of pure fallbacks) as Gemini.
    if n_gem == 0:
        provider = "local-extractive"
        gen_model_label = "none (local extractive)"
    elif n_ext == 0:
        provider = "gemini"
        gen_model_label = CONFIG["gemini_model"]
    else:
        provider = "mixed-gemini+extractive-fallback"
        gen_model_label = f"{CONFIG['gemini_model']} (+ extractive fallback)"
    sig = store.signature or {}
    emb_provider = sig.get("provider", "local")
    emb_model = sig.get("model") or ("local-hash-384" if emb_provider == "local" else CONFIG["embedding_model"])
    summary["generation_modes"] = mode_counts
    summary["gemini_verified_answers"] = n_gem
    summary["fallback_extractive_answers"] = n_ext
    try:
        from llm import LLM_STATS
        summary["llm_stats"] = dict(LLM_STATS)  # call/retry/fallback counters; never contains keys
    except Exception:
        summary["llm_stats"] = {}
    out = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "dataset_version": DATASET_VERSION, "app_version": APP_VERSION,
        "provider": provider,
        "gemini_client_configured": bool(live),
        "embedding_provider": emb_provider, "embedding_model": emb_model,
        "configured_embedding_model": CONFIG["embedding_model"],
        "generation_model": gen_model_label, "configured_generation_model": CONFIG["gemini_model"],
        "split": split,
        "summary": summary, "results": results,
        "limitations": "Deterministic metrics only (no LLM judge). Correctness uses human-reviewed expected-fact phrase groups with alternatives; it cannot award partial credit for nuance.",
    }
    # Live/partially-live runs never overwrite the committed offline snapshot
    # unless the caller explicitly passes out_path.
    if out_path is None:
        out_path = BASE / "data" / ("evaluation_results.json" if provider == "local-extractive"
                                    else "evaluation_results_live.json")
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    out["saved_to"] = str(out_path)
    try: db.save_evaluation_run(DATASET_VERSION, provider, summary, results)
    except Exception: pass
    return out

def _failure_reason(q, retr_hit, cite_valid, correct, abst_ok, mode):
    if mode == "error": return "runtime error"
    if q.get("expected_abstain") and not abst_ok: return "should abstain/guardrail but answered"
    if not q.get("expected_abstain") and mode in ("abstain", "guardrail"):
        return "incorrect refusal on answerable question"
    if retr_hit is False: return "retrieval missed expected meeting(s)"
    if cite_valid is False: return "citation validation failed"
    if correct is False: return "answer did not contain expected facts"
    return "" if retr_hit is not False else "retrieval miss"

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="all", choices=["all", "dev", "heldout"])
    ap.add_argument("--out", default=None, help="Output JSON path (default: data/evaluation_results.json for offline runs, "
                                                "data/evaluation_results_live.json for any run with verified Gemini answers)")
    args = ap.parse_args()
    r = run_evaluation(args.split, out_path=args.out)
    print(json.dumps(r["summary"], indent=2))
    print("Effective provider:", r["provider"], "| Embedding provider:", r["embedding_provider"], "| Saved to:", r["saved_to"])
