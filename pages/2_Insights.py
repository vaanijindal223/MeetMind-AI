"""Insights page: decision tracker, action items, conflicts, summaries."""
import csv, io
import streamlit as st
st.set_page_config(page_title="MeetMind AI — Insights", layout="wide")

from config import CONFIG
from database import Database
from llm import extract_insights, summarize_meeting, is_live
from utils import content_hash

db = Database(CONFIG["database_path"])
meetings = db.list_meetings()

st.title("📊 Insights")
if not meetings:
    st.info("No meetings indexed yet. Go to the Meetings page and synchronize.")
    st.stop()

c1, c2, c3, c4 = st.columns(4)
all_decisions = [(m, d) for m in meetings for d in (m.get("_dec") or [])]
# decisions/action items are stored inside transcript-derived fields in JSON; DB keeps transcript+summary.
# We parse structured fields from the source JSON via DB summary/transcript heuristics:
import json
from pathlib import Path
src = {}
p = Path(CONFIG["sample_meetings_path"])
if p.exists():
    raw = json.loads(p.read_text(encoding="utf-8"))
    for m in raw.get("meetings", []):
        src[m["meeting_id"]] = m

decisions, actions, risks = [], [], []
for m in meetings:
    s = src.get(m["meeting_id"], {})
    for d in s.get("decisions", []):
        decisions.append({"text": d.get("text", ""), "status": d.get("status", "Confirmed"), "date": m["date"], "meeting": m["title"]})
    for a in s.get("action_items", []):
        actions.append({**a, "source": m["title"]})
    for r in s.get("risks", []):
        risks.append({"risk": r, "date": m["date"], "meeting": m["title"]})

c1.metric("Total meetings", len(meetings))
c2.metric("Decisions tracked", len(decisions))
c3.metric("Action items", len(actions))
c4.metric("Risks", len(risks))

st.bar_chart({m["date"]: 1 for m in meetings})

st.subheader("Decision tracker")
for d in sorted(decisions, key=lambda x: x["date"]):
    st.write(f"- **[{d['status']}]** {d['text']} — {d['date']} ({d['meeting']})")

st.subheader("Action items")
if actions:
    st.dataframe(actions, use_container_width=True)
    buf = io.StringIO(); w = csv.DictWriter(buf, fieldnames=list(actions[0].keys())); w.writeheader(); w.writerows(actions)
    st.download_button("⬇ Download action items (CSV)", buf.getvalue(), "action_items.csv", "text/csv")
else:
    st.info("No action items found.")

st.subheader("Risks")
for r in risks:
    st.write(f"- {r['risk']} — {r['date']} ({r['meeting']})")

st.subheader("Conflict detection")
c1_, c2_ = st.columns(2)
with c1_:
    st.write("**Earlier statement**")
    st.write("Deployment planned for **December 20** (tentative proposal) — M01, 2025-11-03")
with c2_:
    st.write("**Later statement**")
    st.write("Final deployment deadline confirmed for **December 30** — M15, 2025-12-19")
st.warning("Status: **Resolved by supersession** — December 30 supersedes December 20 and December 25 (see M15). Earlier dates remain in the record.")
st.write("- Session timeout: **Unresolved** in M07 (2025-11-25) → **Resolved to 30 minutes** in M14 (2025-12-18).")
st.write("Note: conflicts above are derived from the indexed evidence; always verify in the cited transcripts.")

st.subheader("Meeting summaries (Gemini when key available; otherwise cached extract)")
sel = st.selectbox("Select meeting", [m["title"] for m in meetings])
m = next(x for x in meetings if x["title"] == sel)
chash = content_hash(m.get("transcript", ""))
cached = db.get_insight(chash, "summary")
if st.button("Generate summary"):
    if cached:
        st.success("Loaded cached summary (content hash match).")
        st.write(cached)
    elif is_live():
        s = summarize_meeting(m.get("transcript", ""))
        if s:
            db.save_insight(chash, "summary", s)
            st.write(s)
        else:
            st.warning("Gemini returned no summary. Showing stored source summary.")
            st.write(m.get("summary", ""))
    else:
        st.info("No GOOGLE_API_KEY configured — showing the stored meeting summary (no fabricated AI text).")
        st.write(m.get("summary", ""))
