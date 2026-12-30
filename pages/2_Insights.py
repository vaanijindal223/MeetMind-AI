"""Insights page — 100% dynamic from SQLite records of the ACTIVE dataset.
No sample JSON reads, no hardcoded meetings/people/dates/conflicts."""
import csv, io, json, uuid
import streamlit as st
st.set_page_config(page_title="MeetMind AI — Insights", layout="wide")

from config import CONFIG, get_config
from database import Database
from insights import build_decision_tracker, build_action_items, build_risks, detect_conflicts, meeting_metrics, summarize_meeting
from llm import summarize_meeting as llm_summarize, is_live
from utils import content_hash, check_rate_limit

CONFIG.update(get_config())
if "session_id" not in st.session_state:
    st.session_state.session_id = uuid.uuid4().hex
db = Database(CONFIG["database_path"])
metrics = meeting_metrics(db)

st.title("Insights")
if metrics["total_meetings"] == 0:
    st.info("No meetings indexed yet. Go to the Meetings page and synchronize.")
    st.stop()

c1, c2, c3, c4, c5 = st.columns(5)
c1.metric("Total meetings", metrics["total_meetings"])
c2.metric("Indexed", metrics["indexed_meetings"])
c3.metric("Decisions", metrics["decisions"])
c4.metric("Action items", metrics["action_items"])
c5.metric("Risks", metrics["risks"])

st.subheader("Meeting activity")
st.bar_chart(metrics["meetings_by_month"] or {"none": 0})

st.subheader("Decision tracker")
decisions = build_decision_tracker(db)
if decisions:
    st.dataframe(
        [{"Decision": d["text"], "Status": d["status"], "Date": d["date"],
          "Meeting": d["meeting_title"], "Speaker": d.get("speaker", ""),
          "Timestamp": d.get("timestamp") or "Timestamp unavailable"} for d in decisions],
        use_container_width=True)
    for d in decisions:
        if d.get("previous_related"):
            with st.expander(f"History behind: {d['text'][:70]}..."):
                for p in d["previous_related"]:
                    st.write(f"- **[{p['status']}]** {p['text']} — {p['date']} ({p['meeting_title']})")
else:
    st.info("No decisions recorded for the active dataset yet.")

st.subheader("Action items")
actions = build_action_items(db)
if actions:
    rows = [{"Task": a["task"], "Assigned to": a.get("assignee") or "Unknown",
             "Deadline": a.get("deadline") or "Unknown", "Status": a.get("status") or "Unknown",
             "Source meeting": a["meeting_title"],
             "Evidence": a.get("timestamp") or "Timestamp unavailable"} for a in actions]
    st.dataframe(rows, use_container_width=True)
    buf = io.StringIO(); w = csv.DictWriter(buf, fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)
    st.download_button("Download action items (CSV)", buf.getvalue(), "action_items.csv", "text/csv")
else:
    st.info("No action items recorded for the active dataset yet.")

st.subheader("Risks")
risks = build_risks(db)
if risks:
    st.dataframe(
        [{"Risk": r["text"], "Severity": r.get("severity") or "Not recorded",
          "Owner": r.get("owner") or "Not recorded", "Status": r.get("status") or "Open",
          "Date": r.get("meeting_date", ""), "Meeting": r["meeting_title"]} for r in risks],
        use_container_width=True)
else:
    st.info("No risks recorded for the active dataset yet.")

st.subheader("Conflict and decision history (auto-detected)")
conflicts = detect_conflicts(db)
if conflicts:
    for c in conflicts:
        e, l = c["earlier"], c["later"]
        with st.expander(f"{e['date']} → {l['date']}: {c['topic_overlap'][:3]} — {c['resolution']}"):
            st.write(f"**Earlier [{e['status']}]** ({e['meeting_title']}, {e['date']}"
                     + (f", {e['speaker']}" if e.get("speaker") else "")
                     + f", {e.get('timestamp') or 'Timestamp unavailable'}): {e['text']}")
            st.write(f"**Later [{l['status']}]** ({l['meeting_title']}, {l['date']}"
                     + (f", {l['speaker']}" if l.get("speaker") else "")
                     + f", {l.get('timestamp') or 'Timestamp unavailable'}): {l['text']}")
            st.write(f"**Resolution:** {c['resolution']}")
else:
    st.info("No topic-linked decision pairs detected in the active dataset.")

st.subheader("Meeting summaries")
from config import is_public_demo as _is_pub
meetings = db.list_meetings(synthetic_only=_is_pub())
if not meetings:
    st.info("No meetings available to summarize.")
    st.stop()
meeting_opts = {f"{m.get('date', '')} · {m['title']} ({m['meeting_id']})": m for m in meetings}
sel = st.selectbox("Select meeting", list(meeting_opts.keys()))
m = meeting_opts[sel]
if st.button("Generate summary"):
    chash = content_hash(m.get("transcript", "") + m.get("content_hash", "")
                         + json.dumps([m.get("decisions"), m.get("action_items"), m.get("risks")], sort_keys=True))
    cached = db.get_insight(chash, "summary")
    if cached:
        st.caption("Cached summary (content-hash match).")
        st.write(str(cached))
    elif is_live():
        allowed, retry_after = check_rate_limit("summary", st.session_state.session_id)
        if not allowed:
            st.warning("Rate limit reached — too many Gemini summaries in a short period. "
                       f"Please try again in {retry_after} s.")
        else:
            s = llm_summarize(m.get("transcript", ""))
            if s:
                db.save_insight(chash, "summary", s); st.write(s)
            else:
                st.caption("Gemini summary unavailable — showing stored summary instead (labelled offline fallback).")
                st.write(summarize_meeting(m, db)["discussion_points"])
    else:
        s = summarize_meeting(m, db)
        st.caption("Offline summary from stored records — no fabricated AI text.")
        st.write("**Main discussion points:**", s["discussion_points"])
        st.write("**Decisions:**", [d.get("text") for d in s["decisions"]] or "None recorded")
        st.write("**Action items:**", [a.get("task") for a in s["action_items"]] or "None recorded")
        st.write("**Risks:**", [r.get("text") for r in s["risks"]] or "None recorded")
        st.write("**Open questions:**", [d.get("text") for d in s["open_questions"]] or "None recorded")
