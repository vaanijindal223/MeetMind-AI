import sqlite3, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from database import Database
from utils import normalize_meeting

RAW = {"meeting_id": "D1", "title": "Sync", "date": "2026-01-01", "participants": ["A B"],
       "project": "P", "summary": "s", "transcript": "[09:00] A B (Lead): hello team",
       "decisions": [{"text": "Ship it", "status": "Confirmed", "speaker": "A B", "timestamp": "09:00"}],
       "action_items": [{"task": "Write docs", "assignee": "A B", "deadline": "2026-01-10", "status": "Open"}],
       "risks": ["Docs may slip"]}

def test_segments_and_structured_stored(tmp_path):
    db = Database(str(tmp_path / "t.db"))
    db.upsert_meeting(normalize_meeting(RAW))
    m = db.get_meeting("D1")
    assert m["segments"][0]["speaker"] == "A B" and m["segments"][0]["timestamp"] == "09:00"
    assert m["decisions"][0]["text"] == "Ship it" and m["decisions"][0]["status"] == "Confirmed"
    assert db.list_action_items()[0]["assignee"] == "A B"
    assert db.list_risks()[0]["text"] == "Docs may slip"

def test_indexing_states_and_meta(tmp_path):
    db = Database(str(tmp_path / "t.db"))
    db.upsert_meeting(normalize_meeting(RAW))
    db.set_indexing_status("D1", "processing"); assert db.get_meeting("D1")["indexing_status"] == "processing"
    db.set_indexing_status("D1", "indexed"); assert db.get_meeting("D1")["indexing_status"] == "indexed"
    db.set_index_meta("local", "local-hash-384", 384)
    meta = db.get_index_meta()
    assert meta["provider"] == "local" and meta["dim"] == 384

def test_session_isolation(tmp_path):
    db = Database(str(tmp_path / "t.db"))
    c1 = db.create_conversation("Alice chat", session_id="sess-A")
    c2 = db.create_conversation("Bob chat", session_id="sess-B")
    assert [c["conversation_id"] for c in db.list_conversations("sess-A")] == [c1]
    assert [c["conversation_id"] for c in db.list_conversations("sess-B")] == [c2]

def test_citations_table_and_sync_log(tmp_path):
    db = Database(str(tmp_path / "t.db"))
    cid = db.create_conversation("c", session_id="s1")
    db.add_message(cid, "assistant", "Dec 30 [1]", [{"id": 1, "meeting_id": "M15", "title": "Final",
                                                    "date": "2025-12-19", "speaker": "Sarah Chen",
                                                    "timestamp": "12:30", "excerpt": "deadline confirmed"}])
    db.log_sync("MOCK_MCP", "success", fetched=16, indexed=16, failed=0)
    last = db.last_sync()
    assert last["fetched"] == 16 and last["mode"] == "MOCK_MCP"
    with sqlite3.connect(str(tmp_path / "t.db")) as conn:
        n = conn.execute("SELECT COUNT(*) FROM citations").fetchone()[0]
        spk = conn.execute("SELECT speaker FROM citations").fetchone()[0]
    assert n == 1 and spk == "Sarah Chen"

def test_migration_from_v1_schema(tmp_path):
    p = tmp_path / "old.db"
    conn = sqlite3.connect(str(p))
    conn.executescript("""
    CREATE TABLE meetings (meeting_id TEXT PRIMARY KEY, title TEXT, date TEXT, participants TEXT,
        project TEXT, transcript TEXT, summary TEXT, content_hash TEXT,
        indexing_status TEXT DEFAULT 'pending', source_mode TEXT, created_at TEXT, updated_at TEXT);
    CREATE TABLE conversations (conversation_id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, created_at TEXT, updated_at TEXT);
    CREATE TABLE messages (message_id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id INTEGER, role TEXT, content TEXT, citations TEXT, created_at TEXT);
    CREATE TABLE query_logs (query_id INTEGER PRIMARY KEY AUTOINCREMENT, question TEXT, retrieval_ms REAL, response_ms REAL, status TEXT, citation_count INTEGER, created_at TEXT);
    CREATE TABLE insights (insight_id INTEGER PRIMARY KEY AUTOINCREMENT, content_hash TEXT, insight_type TEXT, data TEXT, created_at TEXT, UNIQUE(content_hash, insight_type));
    INSERT INTO meetings VALUES ('OLD1','Old Meet','2025-01-01','[]','P','A: hi','s','abc','indexed','mock','2025-01-01','2025-01-01');
    """)
    conn.commit(); conn.close()
    db = Database(str(p))  # must migrate without losing the old meeting
    assert db.meeting_count() == 1 and db.get_meeting("OLD1")["title"] == "Old Meet"
    cid = db.create_conversation("post-migration", session_id="s9")
    assert db.list_conversations("s9")[0]["conversation_id"] == cid

def test_delete_meeting_cascades(tmp_path):
    db = Database(str(tmp_path / "t.db"))
    db.upsert_meeting(normalize_meeting(RAW))
    db.delete_meeting("D1")
    assert db.meeting_count() == 0 and db.list_decisions() == []
