"""Evaluation page: run RAG eval, show actual results (never fabricated)."""
import json
from pathlib import Path
import streamlit as st
st.set_page_config(page_title="MeetMind AI — Evaluation", layout="wide")

from config import CONFIG, BASE_DIR

st.title("🧪 Evaluation")
RESULTS = BASE_DIR / "data" / "evaluation_results.json"

if st.button("▶ Run evaluation"):
    st.warning("Live evaluation calls Gemini when GOOGLE_API_KEY is set and may consume quota. Without a key it runs in local extractive mode.")
    import evaluate as ev
    with st.spinner("Running evaluation…"):
        summary = ev.run_evaluation()
    st.success("Evaluation complete.")
    st.rerun()

if RESULTS.exists():
    data = json.loads(RESULTS.read_text(encoding="utf-8"))
    s = data.get("summary", {})
    c = st.columns(5)
    c[0].metric("Questions", s.get("total"))
    c[1].metric("Retrieval accuracy", f"{s.get('retrieval_accuracy',0):.0%}")
    c[2].metric("Citation validity", f"{s.get('citation_validity',0):.0%}")
    c[3].metric("Answer correctness", f"{s.get('answer_correctness',0):.0%}")
    c[4].metric("Abstention accuracy", f"{s.get('abstention_accuracy',0):.0%}")
    st.caption(f"Mode: {data.get('mode')} · Avg response: {s.get('avg_response_ms',0):.0f} ms · Passed {s.get('passed')} / Failed {s.get('failed')}")
    st.dataframe(data.get("results", []), use_container_width=True)
else:
    st.info("No evaluation has been run yet. Click **Run evaluation** — results will be computed from actual retrieval, not fabricated.")
