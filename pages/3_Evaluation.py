"""Evaluation page — v2 deterministic metrics from the latest actual run."""
import json
from pathlib import Path
import streamlit as st
st.set_page_config(page_title="MeetMind AI — Evaluation", layout="wide")

from config import CONFIG, BASE_DIR, get_config, is_public_demo

CONFIG.update(get_config())
st.title("Evaluation")
RESULTS = BASE_DIR / "data" / "evaluation_results.json"
public_demo = is_public_demo()
split = st.selectbox("Dataset split", ["all", "dev", "heldout"])
if public_demo:
    st.info("Public demo mode: interactive evaluation runs are disabled (quota/cost protection). "
            "Showing the committed offline evaluation snapshot below.")

if st.button("Run evaluation", disabled=public_demo):
    st.warning("Live runs call Gemini when GOOGLE_API_KEY is configured and may consume quota. "
               "In public demo mode the run button is disabled; use `python evaluate.py` locally.")
    import evaluate as ev
    with st.spinner("Running evaluation..."):
        ev.run_evaluation(split, db=None, out_path=RESULTS)
    st.success("Evaluation complete.")
    st.rerun()

if RESULTS.exists():
    data = json.loads(RESULTS.read_text(encoding="utf-8"))
    s = data.get("summary", {})
    st.caption(f"Dataset v{data.get('dataset_version')} · App v{data.get('app_version')} · "
               f"Effective provider: {data.get('provider')} · "
               f"Embedding: {data.get('embedding_provider', 'local')}/{data.get('embedding_model')} · "
               f"Generation: {data.get('generation_model')} · Generated: {data.get('generated_at')}")
    def pct(v): return "—" if v is None else f"{v:.0%}"
    c = st.columns(6)
    c[0].metric("Questions", s.get("total"))
    c[1].metric("Passed", f"{s.get('passed')} / {s.get('total')}")
    c[2].metric("Retrieval hit", pct(s.get("retrieval_hit_rate")))
    c[3].metric("Recall@K", pct(s.get("recall_at_k")))
    c[4].metric("Correctness", pct(s.get("answer_correctness")))
    c[5].metric("Citation validity", pct(s.get("citation_validity")))
    c2 = st.columns(6)
    c2[0].metric("Timestamp acc.", pct(s.get("timestamp_accuracy")))
    c2[1].metric("Speaker acc.", pct(s.get("speaker_accuracy")))
    c2[2].metric("Abstention acc.", pct(s.get("abstention_accuracy")))
    c2[3].metric("Incorrect refusal", pct(s.get("incorrect_refusal_rate")))
    c2[4].metric("Avg response", f"{s.get('avg_response_ms', 0):.0f} ms")
    c2[5].metric("p95 response", f"{s.get('p95_response_ms', 0):.0f} ms")
    def nd(num_key, den_key):
        if s.get(den_key) is None:
            return "n/a"
        n = s.get(num_key)
        if n is None and s.get(den_key):
            v = s.get({"citations_valid_count": "citation_validity", "correct_count": "answer_correctness",
                       "timestamp_correct": "timestamp_accuracy", "speaker_correct": "speaker_accuracy",
                       "abstention_correct": "abstention_accuracy"}.get(num_key, ""), 0) or 0
            n = round(v * s[den_key])
        return f"{n if n is not None else 0}/{s[den_key]}"
    st.caption(
        "Numerator/denominator (eligible cases): "
        f"passed {s.get('passed')}/{s.get('total')} · "
        f"retrieval hit {s.get('retrieval_hits', round((s.get('retrieval_hit_rate') or 0) * (s.get('retrieval_eligible') or 0)))}/{s.get('retrieval_eligible')} · "
        f"citation validity {nd('citations_valid_count', 'citation_eligible')} · "
        f"correctness {nd('correct_count', 'correctness_eligible')} · "
        f"abstention {nd('abstention_correct', 'abstention_eligible')} · "
        f"speaker {nd('speaker_correct', 'speaker_eligible')} · "
        f"timestamp {nd('timestamp_correct', 'timestamp_eligible')}")
    orig = s.get("original_subset") or {}
    if orig:
        st.caption(f"Original 24-question baseline subset: {orig.get('passed')}/{orig.get('total')} passed "
                   f"(correctness {orig.get('correct_count', 0)}/{orig.get('correctness_eligible', 0)}, "
                   f"retrieval {orig.get('retrieval_hits', 0)}/{orig.get('retrieval_eligible', 0)}).")
    gm = s.get("generation_modes")
    if gm:
        st.caption(f"Generation modes observed in saved run: {gm.get('gemini', 0)} verified Gemini · "
                   f"{gm.get('extractive', 0)} extractive/fallback (labelled extractive, never counted as Gemini) · "
                   f"{gm.get('abstain', 0)} abstain · {gm.get('guardrail', 0)} guardrail.")
    st.caption("Split selector chooses what a new run would execute; metrics above are from the saved run "
               f"for split '{data.get('split', 'all')}'.")
    st.caption(str(data.get("limitations", "")))
    rows = [{"Question": r["question"], "Category": r.get("category", ""), "Split": r.get("split", ""),
             "Mode": r.get("mode", ""), "Retrieval hit": r.get("retrieval_hit"), "Correct": r.get("correct"),
             "Citations valid": r.get("citation_valid"), "Passed": r.get("passed"),
             "Failure": r.get("failure_reason", ""), "ms": r.get("response_ms")} for r in data.get("results", [])]
    if rows:
        st.dataframe(rows, use_container_width=True)
else:
    st.info("No evaluation has been run yet. Click Run evaluation — results are computed from actual retrieval, never fabricated. "
            "Run `python evaluate.py` locally for the full v2 dataset.")
