import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from database import Database
from insights import build_decision_tracker, build_action_items, build_risks, detect_conflicts, heuristic_insights, enrich_meeting, summary_cache_key
from utils import normalize_meeting, content_hash

# A COMPLETELY different dataset (no Atlas names/dates) proves nothing is hardcoded.
FOREIGN = [
    {"meeting_id": "Z1", "title": "Harbor App Planning", "date": "2026-02-01",
     "participants": ["Maya Rao"], "project": "Harbor", "summary": "Planning.",
     "transcript": "[10:00] Maya Rao (Lead): We propose launching the harbor app on March 5.\n[10:05] Maya Rao (Lead): Kenji Ito will build the ferry timetable module by February 20.",
     "decisions": [{"text": "Launch proposed for March 5", "status": "Proposed"}],
     "action_items": [{"task": "Build ferry timetable module", "assignee": "Kenji Ito", "deadline": "2026-02-20", "status": "Open"}],
     "risks": [{"text": "Ferry data may be incomplete"}]},
    {"meeting_id": "Z2", "title": "Harbor Launch Review", "date": "2026-02-20",
     "participants": ["Maya Rao", "Kenji Ito"], "project": "Harbor", "summary": "Review.",
     "transcript": "[11:00] Maya Rao (Lead): Launch revised to March 12, superseding March 5, because ferry data arrived late.",
     "decisions": [{"text": "Launch revised to March 12, superseding March 5", "status": "Revised"}],
     "action_items": [], "risks": []},
]

def _db(tmp_path):
    db = Database(str(tmp_path / "ins.db"))
    for m in FOREIGN:
        mm = normalize_meeting(m)
        db.upsert_meeting(enrich_meeting(mm))
    return db

def test_tracker_reads_only_active_dataset(tmp_path):
    db = _db(tmp_path)
    dec = build_decision_tracker(db)
    assert len(dec) == 2 and dec[0]["meeting_title"] == "Harbor App Planning"
    blob = " ".join(d["text"] for d in dec)
    assert "Atlas" not in blob and "December" not in blob and "Rahul" not in blob

def test_actions_and_risks_from_db(tmp_path):
    db = _db(tmp_path)
    acts = build_action_items(db)
    assert acts and acts[0]["assignee"] == "Kenji Ito" and acts[0]["deadline"] == "2026-02-20"
    risks = build_risks(db)
    assert risks and "Ferry" in risks[0]["text"]

def test_conflict_detected_with_resolution(tmp_path):
    db = _db(tmp_path)
    conf = detect_conflicts(db)
    assert conf, "expected at least one conflict pair"
    assert conf[0]["resolution"].startswith("Resolved")

def test_heuristic_extraction_offline():
    segs = [{"segment_id": "seg-0", "speaker": "Maya Rao", "role": "Lead", "timestamp": "10:00",
             "end_timestamp": "", "text": "We decided to use offline maps because ferries lose signal."},
            {"segment_id": "seg-1", "speaker": "Kenji Ito", "role": "Dev", "timestamp": "10:05",
             "end_timestamp": "", "text": "Kenji Ito will build the offline map cache. The schedule risk may delay launch."}]
    h = heuristic_insights(segs)
    assert h["decisions"] and h["decisions"][0]["status"] == "Confirmed"
    assert h["decisions"][0]["speaker"] == "Maya Rao" and h["decisions"][0]["timestamp"] == "10:00"
    assert h["action_items"], "expected a heuristic action row"

def test_summary_cache_key_is_prompt_versioned(monkeypatch):
    import insights
    m = {"transcript": "t", "content_hash": "h", "decisions": [], "action_items": [], "risks": []}
    k1 = summary_cache_key(m)
    old_unversioned = content_hash("t" + "h" + "[[], [], []]")
    assert k1 != old_unversioned, "old unversioned cached summaries must not be reused"
    assert k1 == summary_cache_key(dict(m))
    monkeypatch.setattr(insights, "SUMMARY_CACHE_VERSION", "summary-prompt-v3")
    assert summary_cache_key(m) != k1
