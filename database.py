"""SQLite persistence via built-in sqlite3.

Design notes (reviewer changes):
- A NEW connection is opened per operation (no shared mutable connection across
  Streamlit sessions/threads).
- Schema migrations are additive and idempotent: existing databases keep working.
- Structured transcript segments + decisions/action items/risks are stored in
  their own tables so Insights never needs to re-read the source JSON file.
- Conversations carry a `session_id` (set by the UI per browser session) so one
  user/session never sees another's history in public demo mode.
- Indexing states: pending -> processing -> indexed | failed. A meeting is only
  marked `indexed` after successful vector storage.
"""
from __future__ import annotations
import json, sqlite3
from contextlib import contextmanager
from pathlib import Path
from datetime import datetime, timezone

def _now():
    return datetime.now(timezone.utc).isoformat()

SCHEMA = """
CREATE TABLE IF NOT EXISTS meetings (
    meeting_id TEXT PRIMARY KEY, title TEXT, date TEXT, participants TEXT,
    project TEXT, transcript TEXT, summary TEXT, content_hash TEXT,
    indexing_status TEXT DEFAULT 'pending', source_mode TEXT, source_url TEXT DEFAULT '',
    created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS transcript_segments (
    meeting_id TEXT REFERENCES meetings(meeting_id) ON DELETE CASCADE,
    segment_id TEXT, idx INTEGER, speaker TEXT DEFAULT '', role TEXT DEFAULT '',
    timestamp TEXT DEFAULT '', end_timestamp TEXT DEFAULT '', text TEXT,
    PRIMARY KEY (meeting_id, segment_id));
CREATE TABLE IF NOT EXISTS decisions (
    decision_id INTEGER PRIMARY KEY AUTOINCREMENT,
    meeting_id TEXT REFERENCES meetings(meeting_id) ON DELETE CASCADE,
    text TEXT, status TEXT DEFAULT 'Confirmed', speaker TEXT DEFAULT '',
    timestamp TEXT DEFAULT '', segment_id TEXT DEFAULT '', date TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS action_items (
    item_id INTEGER PRIMARY KEY AUTOINCREMENT,
    meeting_id TEXT REFERENCES meetings(meeting_id) ON DELETE CASCADE,
    task TEXT, assignee TEXT DEFAULT '', deadline TEXT DEFAULT '',
    status TEXT DEFAULT 'Unknown', speaker TEXT DEFAULT '',
    timestamp TEXT DEFAULT '', segment_id TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS risks (
    risk_id INTEGER PRIMARY KEY AUTOINCREMENT,
    meeting_id TEXT REFERENCES meetings(meeting_id) ON DELETE CASCADE,
    text TEXT, severity TEXT DEFAULT '', owner TEXT DEFAULT '',
    status TEXT DEFAULT 'Open', speaker TEXT DEFAULT '',
    timestamp TEXT DEFAULT '', segment_id TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS conversations (
    conversation_id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT,
    session_id TEXT DEFAULT '', created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS messages (
    message_id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER REFERENCES conversations(conversation_id) ON DELETE CASCADE,
    role TEXT, content TEXT, citations TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS citations (
    citation_row_id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id INTEGER REFERENCES messages(message_id) ON DELETE CASCADE,
    citation_id INTEGER, meeting_id TEXT, title TEXT, date TEXT,
    speaker TEXT DEFAULT '', role TEXT DEFAULT '', timestamp TEXT DEFAULT '',
    segment_id TEXT DEFAULT '', excerpt TEXT DEFAULT '', source_url TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS query_logs (
    query_id INTEGER PRIMARY KEY AUTOINCREMENT, request_id TEXT DEFAULT '',
    question TEXT, retrieval_ms REAL, response_ms REAL, status TEXT,
    citation_count INTEGER, guardrail INTEGER DEFAULT 0, created_at TEXT);
CREATE TABLE IF NOT EXISTS sync_logs (
    sync_id INTEGER PRIMARY KEY AUTOINCREMENT, mode TEXT, status TEXT,
    fetched INTEGER DEFAULT 0, indexed INTEGER DEFAULT 0, failed INTEGER DEFAULT 0,
    detail TEXT DEFAULT '', created_at TEXT);
CREATE TABLE IF NOT EXISTS index_metadata (
    meta_id INTEGER PRIMARY KEY CHECK (meta_id=1), provider TEXT, model TEXT,
    dim INTEGER, version TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS evaluation_runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT,
    dataset_version TEXT, provider TEXT, summary TEXT, results TEXT);
CREATE TABLE IF NOT EXISTS insights (
    insight_id INTEGER PRIMARY KEY AUTOINCREMENT, content_hash TEXT,
    insight_type TEXT, data TEXT, created_at TEXT,
    UNIQUE(content_hash, insight_type));
CREATE INDEX IF NOT EXISTS idx_segments_meeting ON transcript_segments(meeting_id);
CREATE INDEX IF NOT EXISTS idx_decisions_meeting ON decisions(meeting_id);
CREATE INDEX IF NOT EXISTS idx_actions_meeting ON action_items(meeting_id);
"""

class Database:
    def __init__(self, path: str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(str(self.path), timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _init_schema(self):
        with self._conn() as c:
            c.executescript(SCHEMA)
            # --- additive migrations for older DBs ---
            def cols(table):
                return {r[1] for r in c.execute(f"PRAGMA table_info({table})").fetchall()}
            if "source_url" not in cols("meetings"):
                c.execute("ALTER TABLE meetings ADD COLUMN source_url TEXT DEFAULT ''")
            if "session_id" not in cols("conversations"):
                c.execute("ALTER TABLE conversations ADD COLUMN session_id TEXT DEFAULT ''")
            if "request_id" not in cols("query_logs"):
                c.execute("ALTER TABLE query_logs ADD COLUMN request_id TEXT DEFAULT ''")
            if "guardrail" not in cols("query_logs"):
                c.execute("ALTER TABLE query_logs ADD COLUMN guardrail INTEGER DEFAULT 0")
            c.execute("CREATE INDEX IF NOT EXISTS idx_conversations_session ON conversations(session_id)")

    # ---------- meetings ----------
    def upsert_meeting(self, m: dict, _status="pending") -> bool:
        """Insert/update meeting + segments + structured rows. True if new/changed."""
        with self._conn() as c:
            cur = c.execute("SELECT content_hash FROM meetings WHERE meeting_id=?", (m["meeting_id"],))
            row = cur.fetchone()
            if row and row["content_hash"] == m.get("content_hash"):
                return False
            now = _now()
            c.execute("""INSERT OR REPLACE INTO meetings
                (meeting_id,title,date,participants,project,transcript,summary,content_hash,indexing_status,source_mode,source_url,created_at,updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (m["meeting_id"], m["title"], m["date"], json.dumps(m.get("participants", [])),
                 m.get("project", ""), m.get("transcript", ""), m.get("summary", ""),
                 m.get("content_hash", ""), _status, m.get("source_mode", "mock"),
                 m.get("source_url", ""), now, now))
            if row:  # replace structured children on change
                for t in ("transcript_segments", "decisions", "action_items", "risks"):
                    c.execute(f"DELETE FROM {t} WHERE meeting_id=?", (m["meeting_id"],))
            for i, s in enumerate(m.get("segments") or []):
                c.execute("INSERT OR IGNORE INTO transcript_segments VALUES (?,?,?,?,?,?,?,?)",
                          (m["meeting_id"], s.get("segment_id", f"seg-{i:04d}"), i,
                           s.get("speaker", ""), s.get("role", ""), s.get("timestamp", ""),
                           s.get("end_timestamp", ""), s.get("text", "")))
            for d in m.get("decisions") or []:
                if isinstance(d, dict):
                    c.execute("INSERT INTO decisions(meeting_id,text,status,speaker,timestamp,segment_id,date) VALUES (?,?,?,?,?,?,?)",
                              (m["meeting_id"], str(d.get("text", "")), str(d.get("status", "Confirmed")),
                               str(d.get("speaker", "")), str(d.get("timestamp", "")), str(d.get("segment_id", "")), m["date"]))
                elif str(d).strip():
                    c.execute("INSERT INTO decisions(meeting_id,text,status,date) VALUES (?,?,?,?)",
                              (m["meeting_id"], str(d), "Confirmed", m["date"]))
            for a in m.get("action_items") or []:
                if isinstance(a, dict):
                    c.execute("INSERT INTO action_items(meeting_id,task,assignee,deadline,status,speaker,timestamp,segment_id) VALUES (?,?,?,?,?,?,?,?)",
                              (m["meeting_id"], str(a.get("task", "")), str(a.get("assignee", "")),
                               str(a.get("deadline", "")), str(a.get("status", "Unknown")),
                               str(a.get("speaker", "")), str(a.get("timestamp", "")), str(a.get("segment_id", ""))))
                elif str(a).strip():
                    c.execute("INSERT INTO action_items(meeting_id,task,status) VALUES (?,?,?)", (m["meeting_id"], str(a), "Unknown"))
            for r in m.get("risks") or []:
                if isinstance(r, dict):
                    c.execute("INSERT INTO risks(meeting_id,text,severity,owner,status,speaker,timestamp,segment_id) VALUES (?,?,?,?,?,?,?,?)",
                              (m["meeting_id"], str(r.get("text", r.get("risk", ""))), str(r.get("severity", "")),
                               str(r.get("owner", "")), str(r.get("status", "Open")), str(r.get("speaker", "")),
                               str(r.get("timestamp", "")), str(r.get("segment_id", ""))))
                elif str(r).strip():
                    c.execute("INSERT INTO risks(meeting_id,text,status) VALUES (?,?,?)", (m["meeting_id"], str(r), "Open"))
        return True

    def delete_meeting(self, meeting_id: str):
        with self._conn() as c:
            c.execute("DELETE FROM meetings WHERE meeting_id=?", (meeting_id,))  # children cascade

    def set_indexing_status(self, meeting_id: str, status: str):
        with self._conn() as c:
            c.execute("UPDATE meetings SET indexing_status=?, updated_at=? WHERE meeting_id=?", (status, _now(), meeting_id))

    def _meeting_from_row(self, c, r):
        d = dict(r)
        try: d["participants"] = json.loads(d["participants"] or "[]")
        except Exception: d["participants"] = []
        d["segments"] = [dict(s) for s in c.execute(
            "SELECT segment_id,speaker,role,timestamp,end_timestamp,text FROM transcript_segments WHERE meeting_id=? ORDER BY idx",
            (d["meeting_id"],)).fetchall()]
        d["decisions"] = [dict(x) for x in c.execute("SELECT text,status,speaker,timestamp,segment_id FROM decisions WHERE meeting_id=?", (d["meeting_id"],)).fetchall()]
        d["action_items"] = [dict(x) for x in c.execute("SELECT task,assignee,deadline,status,speaker,timestamp,segment_id FROM action_items WHERE meeting_id=?", (d["meeting_id"],)).fetchall()]
        d["risks"] = [dict(x) for x in c.execute("SELECT text,severity,owner,status,speaker,timestamp,segment_id FROM risks WHERE meeting_id=?", (d["meeting_id"],)).fetchall()]
        return d

    _SYNTHETIC_SOURCES = ("mock", "mock_mcp", "local_json")

    def list_meetings(self, synthetic_only: bool = False):
        where = "WHERE source_mode IN ('mock','mock_mcp','local_json')" if synthetic_only else ""
        with self._conn() as c:
            rows = c.execute(f"SELECT * FROM meetings {where} ORDER BY date, meeting_id").fetchall()
            return [self._meeting_from_row(c, r) for r in rows]

    def backfill_structured_from_segments(self) -> int:
        """Offline backfill for pre-v2 rows whose structured tables are empty.

        Reads ONLY this database's stored transcript_segments and runs the
        deterministic keyword heuristic. Never contacts MCP/network, never
        deletes or overwrites existing structured rows, and copies speaker /
        timestamp / segment_id verbatim from the source segment (nothing
        invented). Returns the number of rows added."""
        from insights import heuristic_insights
        added = 0
        with self._conn() as c:
            # Only backfill a genuinely pre-v2 database whose structured tables
            # are GLOBALLY empty. Never fill per-meeting gaps on an already
            # populated database: a meeting with decisions=[] intentionally has
            # no confirmed decisions (heuristic guesses would fabricate them).
            total_d = c.execute("SELECT COUNT(*) FROM decisions").fetchone()[0]
            total_a = c.execute("SELECT COUNT(*) FROM action_items").fetchone()[0]
            if total_d or total_a:
                return 0
            meetings = c.execute("SELECT meeting_id, date FROM meetings ORDER BY date, meeting_id").fetchall()
            for m in meetings:
                mid, mdate = m["meeting_id"], m["date"]
                nd = c.execute("SELECT COUNT(*) FROM decisions WHERE meeting_id=?", (mid,)).fetchone()[0]
                na = c.execute("SELECT COUNT(*) FROM action_items WHERE meeting_id=?", (mid,)).fetchone()[0]
                if nd and na:
                    continue
                segs = [dict(s) for s in c.execute(
                    "SELECT segment_id,speaker,role,timestamp,end_timestamp,text FROM transcript_segments "
                    "WHERE meeting_id=? ORDER BY idx", (mid,)).fetchall()]
                if not segs:
                    continue
                h = heuristic_insights(segs)
                if not nd:
                    for d in h["decisions"]:
                        c.execute("INSERT INTO decisions(meeting_id,text,status,speaker,timestamp,segment_id,date) VALUES (?,?,?,?,?,?,?)",
                                  (mid, d["text"], d.get("status", "Confirmed"), d.get("speaker", ""),
                                   d.get("timestamp", ""), d.get("segment_id", ""), mdate))
                        added += 1
                if not na:
                    for a in h["action_items"]:
                        c.execute("INSERT INTO action_items(meeting_id,task,assignee,deadline,status,speaker,timestamp,segment_id) VALUES (?,?,?,?,?,?,?,?)",
                                  (mid, a["task"], a.get("assignee", "Unknown"), a.get("deadline", ""),
                                   a.get("status", "Unknown"), a.get("speaker", ""), a.get("timestamp", ""),
                                   a.get("segment_id", "")))
                        added += 1
        return added

    def get_meeting(self, mid):
        with self._conn() as c:
            r = c.execute("SELECT * FROM meetings WHERE meeting_id=?", (mid,)).fetchone()
            return self._meeting_from_row(c, r) if r else None

    def meeting_count(self, synthetic_only: bool = False):
        where = "WHERE source_mode IN ('mock','mock_mcp','local_json')" if synthetic_only else ""
        with self._conn() as c:
            return c.execute(f"SELECT COUNT(*) FROM meetings {where}").fetchone()[0]

    def list_decisions(self, synthetic_only: bool = False):
        where = "WHERE m.source_mode IN ('mock','mock_mcp','local_json')" if synthetic_only else ""
        with self._conn() as c:
            return [dict(r) for r in c.execute(
                f"SELECT d.*, m.title AS meeting_title FROM decisions d JOIN meetings m ON d.meeting_id=m.meeting_id {where} ORDER BY m.date, d.decision_id").fetchall()]

    def list_action_items(self, synthetic_only: bool = False):
        where = "WHERE m.source_mode IN ('mock','mock_mcp','local_json')" if synthetic_only else ""
        with self._conn() as c:
            return [dict(r) for r in c.execute(
                f"SELECT a.*, m.title AS meeting_title FROM action_items a JOIN meetings m ON a.meeting_id=m.meeting_id {where} ORDER BY m.date, a.item_id").fetchall()]

    def list_risks(self, synthetic_only: bool = False):
        where = "WHERE m.source_mode IN ('mock','mock_mcp','local_json')" if synthetic_only else ""
        with self._conn() as c:
            return [dict(r) for r in c.execute(
                f"SELECT r.*, m.title AS meeting_title, m.date AS meeting_date FROM risks r JOIN meetings m ON r.meeting_id=m.meeting_id {where} ORDER BY m.date, r.risk_id").fetchall()]

    # ---------- conversations / messages / citations ----------
    def create_conversation(self, title="New conversation", session_id=""):
        with self._conn() as c:
            cur = c.execute("INSERT INTO conversations(title,session_id,created_at,updated_at) VALUES(?,?,?,?)",
                            (title[:80], session_id, _now(), _now()))
            return cur.lastrowid

    def list_conversations(self, session_id: str | None = None):
        with self._conn() as c:
            if session_id is None:
                rows = c.execute("SELECT * FROM conversations ORDER BY updated_at DESC").fetchall()
            else:
                rows = c.execute("SELECT * FROM conversations WHERE session_id=? ORDER BY updated_at DESC", (session_id,)).fetchall()
            return [dict(r) for r in rows]

    def owns_conversation(self, conv_id, session_id: str) -> bool:
        with self._conn() as c:
            r = c.execute("SELECT 1 FROM conversations WHERE conversation_id=? AND session_id=?",
                          (conv_id, session_id)).fetchone()
            return bool(r)

    def add_message(self, conv_id, role, content, citations=None, session_id: str | None = None):
        if session_id is not None and not self.owns_conversation(conv_id, session_id):
            raise PermissionError("Conversation does not belong to this session")
        with self._conn() as c:
            cur = c.execute("INSERT INTO messages(conversation_id,role,content,citations,created_at) VALUES(?,?,?,?,?)",
                            (conv_id, role, content, json.dumps(citations or []), _now()))
            mid = cur.lastrowid
            for ct in citations or []:
                c.execute("""INSERT INTO citations(message_id,citation_id,meeting_id,title,date,speaker,role,timestamp,segment_id,excerpt,source_url)
                             VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                          (mid, ct.get("id"), ct.get("meeting_id", ""), ct.get("title", ""), ct.get("date", ""),
                           ct.get("speaker", ""), ct.get("role", ""), ct.get("timestamp", ""),
                           ct.get("segment_id", ""), ct.get("excerpt", ""), ct.get("source_url", "")))
            c.execute("UPDATE conversations SET updated_at=? WHERE conversation_id=?", (_now(), conv_id))

    def get_messages(self, conv_id, session_id: str | None = None):
        with self._conn() as c:
            if session_id is not None:
                return [dict(r) for r in c.execute(
                    "SELECT m.* FROM messages m JOIN conversations c ON c.conversation_id=m.conversation_id "
                    "WHERE m.conversation_id=? AND c.session_id=? ORDER BY m.message_id",
                    (conv_id, session_id)).fetchall()]
            return [dict(r) for r in c.execute(
                "SELECT * FROM messages WHERE conversation_id=? ORDER BY message_id", (conv_id,)).fetchall()]

    # ---------- logs / metadata / insights ----------
    def log_query(self, question, retrieval_ms, response_ms, status, citation_count, request_id="", guardrail=0):
        with self._conn() as c:
            c.execute("INSERT INTO query_logs(request_id,question,retrieval_ms,response_ms,status,citation_count,guardrail,created_at) VALUES(?,?,?,?,?,?,?,?)",
                      (request_id, (question or "")[:500], retrieval_ms, response_ms, status, citation_count, 1 if guardrail else 0, _now()))

    def list_query_logs(self, limit=200):
        with self._conn() as c:
            return [dict(r) for r in c.execute(
                "SELECT * FROM query_logs ORDER BY query_id DESC LIMIT ?", (limit,)).fetchall()]

    def log_sync(self, mode, status, fetched=0, indexed=0, failed=0, detail=""):
        with self._conn() as c:
            cur = c.execute("INSERT INTO sync_logs(mode,status,fetched,indexed,failed,detail,created_at) VALUES(?,?,?,?,?,?,?)",
                            (mode, status, fetched, indexed, failed, detail[:500], _now()))
            return cur.lastrowid

    def last_sync(self):
        with self._conn() as c:
            r = c.execute("SELECT * FROM sync_logs ORDER BY sync_id DESC LIMIT 1").fetchone()
            return dict(r) if r else None

    def set_index_meta(self, provider, model, dim, version="1"):
        with self._conn() as c:
            c.execute("INSERT OR REPLACE INTO index_metadata VALUES (1,?,?,?,?,?)", (provider, model, dim, version, _now()))

    def get_index_meta(self):
        with self._conn() as c:
            r = c.execute("SELECT * FROM index_metadata WHERE meta_id=1").fetchone()
            return dict(r) if r else None

    def save_evaluation_run(self, dataset_version, provider, summary, results):
        with self._conn() as c:
            c.execute("INSERT INTO evaluation_runs(created_at,dataset_version,provider,summary,results) VALUES(?,?,?,?,?)",
                      (_now(), dataset_version, provider, json.dumps(summary), json.dumps(results)))

    def list_evaluation_runs(self, limit=5):
        with self._conn() as c:
            return [dict(r) for r in c.execute(
                "SELECT run_id,created_at,dataset_version,provider,summary FROM evaluation_runs ORDER BY run_id DESC LIMIT ?", (limit,)).fetchall()]

    def get_insight(self, chash, itype):
        with self._conn() as c:
            r = c.execute("SELECT data FROM insights WHERE content_hash=? AND insight_type=?", (chash, itype)).fetchone()
            return json.loads(r[0]) if r else None

    def save_insight(self, chash, itype, data):
        with self._conn() as c:
            c.execute("INSERT OR REPLACE INTO insights(content_hash,insight_type,data,created_at) VALUES(?,?,?,?)",
                      (chash, itype, json.dumps(data), _now()))

    def close(self):
        pass  # per-operation connections; kept for API compatibility
