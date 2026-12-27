"""SQLite persistence via built-in sqlite3. Parameterized queries only."""
from __future__ import annotations
import json, sqlite3
from pathlib import Path
from datetime import datetime, timezone

def _now():
    return datetime.now(timezone.utc).isoformat()

class Database:
    def __init__(self, path: str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.init_schema()

    def init_schema(self):
        c = self.conn
        c.executescript("""
        CREATE TABLE IF NOT EXISTS meetings (
            meeting_id TEXT PRIMARY KEY, title TEXT, date TEXT, participants TEXT,
            project TEXT, transcript TEXT, summary TEXT, content_hash TEXT,
            indexing_status TEXT DEFAULT 'pending', source_mode TEXT,
            created_at TEXT, updated_at TEXT);
        CREATE TABLE IF NOT EXISTS conversations (
            conversation_id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT,
            created_at TEXT, updated_at TEXT);
        CREATE TABLE IF NOT EXISTS messages (
            message_id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id INTEGER REFERENCES conversations(conversation_id),
            role TEXT, content TEXT, citations TEXT, created_at TEXT);
        CREATE TABLE IF NOT EXISTS query_logs (
            query_id INTEGER PRIMARY KEY AUTOINCREMENT, question TEXT,
            retrieval_ms REAL, response_ms REAL, status TEXT,
            citation_count INTEGER, created_at TEXT);
        CREATE TABLE IF NOT EXISTS insights (
            insight_id INTEGER PRIMARY KEY AUTOINCREMENT, content_hash TEXT,
            insight_type TEXT, data TEXT, created_at TEXT,
            UNIQUE(content_hash, insight_type));
        """)
        c.commit()

    # --- meetings ---
    def upsert_meeting(self, m: dict) -> bool:
        """Returns True if new/changed, False if duplicate (same hash)."""
        cur = self.conn.execute("SELECT content_hash FROM meetings WHERE meeting_id=?", (m["meeting_id"],))
        row = cur.fetchone()
        if row and row["content_hash"] == m.get("content_hash"):
            return False
        now = _now()
        self.conn.execute("""INSERT OR REPLACE INTO meetings
            (meeting_id,title,date,participants,project,transcript,summary,content_hash,indexing_status,source_mode,created_at,updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (m["meeting_id"], m["title"], m["date"], json.dumps(m.get("participants", [])),
             m.get("project", ""), m.get("transcript", ""), m.get("summary", ""),
             m.get("content_hash", ""), "indexed", m.get("source_mode", "mock"), now, now))
        self.conn.commit()
        return True

    def list_meetings(self):
        rows = self.conn.execute("SELECT * FROM meetings ORDER BY date, meeting_id").fetchall()
        return [self._row_to_meeting(r) for r in rows]

    def get_meeting(self, mid):
        r = self.conn.execute("SELECT * FROM meetings WHERE meeting_id=?", (mid,)).fetchone()
        return self._row_to_meeting(r) if r else None

    def meeting_count(self):
        return self.conn.execute("SELECT COUNT(*) FROM meetings").fetchone()[0]

    def _row_to_meeting(self, r):
        d = dict(r)
        try: d["participants"] = json.loads(d["participants"] or "[]")
        except Exception: d["participants"] = []
        return d

    # --- conversations ---
    def create_conversation(self, title="New conversation"):
        cur = self.conn.execute("INSERT INTO conversations(title,created_at,updated_at) VALUES(?,?,?)",
                                (title[:80], _now(), _now()))
        self.conn.commit()
        return cur.lastrowid

    def list_conversations(self):
        return [dict(r) for r in self.conn.execute("SELECT * FROM conversations ORDER BY updated_at DESC").fetchall()]

    def add_message(self, conv_id, role, content, citations=None):
        self.conn.execute("INSERT INTO messages(conversation_id,role,content,citations,created_at) VALUES(?,?,?,?,?)",
                          (conv_id, role, content, json.dumps(citations or []), _now()))
        self.conn.execute("UPDATE conversations SET updated_at=? WHERE conversation_id=?", (_now(), conv_id))
        self.conn.commit()

    def get_messages(self, conv_id):
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM messages WHERE conversation_id=? ORDER BY message_id", (conv_id,)).fetchall()]

    def log_query(self, question, retrieval_ms, response_ms, status, citation_count):
        self.conn.execute("INSERT INTO query_logs(question,retrieval_ms,response_ms,status,citation_count,created_at) VALUES(?,?,?,?,?,?)",
                          ((question or "")[:500], retrieval_ms, response_ms, status, citation_count, _now()))
        self.conn.commit()

    # --- insights cache ---
    def get_insight(self, chash, itype):
        r = self.conn.execute("SELECT data FROM insights WHERE content_hash=? AND insight_type=?", (chash, itype)).fetchone()
        return json.loads(r[0]) if r else None

    def save_insight(self, chash, itype, data):
        self.conn.execute("INSERT OR REPLACE INTO insights(content_hash,insight_type,data,created_at) VALUES(?,?,?,?)",
                          (chash, itype, json.dumps(data), _now()))
        self.conn.commit()

    def close(self):
        self.conn.close()
