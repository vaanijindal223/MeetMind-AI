import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from database import Database
from utils import normalize_meeting

RAW = {"meeting_id": "D1", "title": "Sync", "date": "2025-11-01", "participants": ["A"],
       "project": "P", "summary": "s", "transcript": "A: hello"}

def test_init_and_persistence(tmp_path):
    db = Database(str(tmp_path / "t.db"))
    m = normalize_meeting(RAW)
    assert db.upsert_meeting(m) is True
    assert db.meeting_count() == 1
    got = db.get_meeting("D1")
    assert got["title"] == "Sync" and got["participants"] == ["A"]

def test_duplicate_prevention(tmp_path):
    db = Database(str(tmp_path / "t.db"))
    m = normalize_meeting(RAW)
    assert db.upsert_meeting(m) is True
    assert db.upsert_meeting(m) is False  # same hash -> duplicate skipped
    assert db.meeting_count() == 1

def test_conversation_persistence(tmp_path):
    db = Database(str(tmp_path / "t.db"))
    cid = db.create_conversation("Test chat")
    db.add_message(cid, "user", "hello?")
    db.add_message(cid, "assistant", "hi [1]", [{"id": 1}])
    msgs = db.get_messages(cid)
    assert len(msgs) == 2 and msgs[0]["content"] == "hello?"
    assert db.list_conversations()

def test_insight_cache(tmp_path):
    db = Database(str(tmp_path / "t.db"))
    db.save_insight("abc", "summary", "cached text")
    assert db.get_insight("abc", "summary") == "cached text"
    assert db.get_insight("nope", "summary") is None
