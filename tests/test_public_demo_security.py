"""PUBLIC_DEMO security & session-isolation tests.

Every test patches CONFIG / env / tmp paths via monkeypatch so PUBLIC_DEMO never
leaks into other test modules (e.g. tests/test_mcp*.py) and repo data/chroma or
data/meetmind.db are never modified.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

import insights
import llm
import rag
from config import CONFIG, is_public_demo
from database import Database
from mcp_client import MCPError, MeetingClient
from utils import (RATE_LIMIT_RULES, check_rate_limit, normalize_meeting,
                   reset_rate_limits)

PRIVATE_MARKER = "CONFIDENTIALACQUISITION"
PRIVATE_MEETING_ID = "PRV1"
FAKE_GEMINI_SECRET = "AIzaFAKE_PUBLIC_DEMO_SECRET_987654"
FAKE_KEPT_TOKEN = "FAKE_KEPT_BEARER_TOKEN_112233"
FAKE_KEPT_URL = "https://fake-kept-endpoint.invalid/secret-mcp"


def _private_meeting() -> dict:
    return normalize_meeting({
        "meeting_id": PRIVATE_MEETING_ID,
        "title": "Board M&A Confidential Review",
        "date": "2026-04-01",
        "participants": ["Helena Cross", "Victor Kane"],
        "project": "ProjectNightingale",
        "source_mode": "real_kept",
        "source_url": "https://private-kept.invalid/board",
        "transcript": (
            f"[09:00] Helena Cross (CEO): We decided to acquire {PRIVATE_MARKER} for 50 million dollars.\n"
            f"[09:05] Victor Kane (CFO): {PRIVATE_MARKER} diligence budget is approved and I will wire escrow Friday."
        ),
        "decisions": [{"text": f"Acquire {PRIVATE_MARKER} for 50 million dollars", "status": "Confirmed",
                       "speaker": "Helena Cross", "timestamp": "09:00"}],
        "action_items": [{"task": f"Wire escrow for {PRIVATE_MARKER}", "assignee": "Victor Kane",
                          "deadline": "2026-04-03", "status": "Open"}],
        "risks": [{"text": f"Regulatory risk blocking {PRIVATE_MARKER}", "severity": "High"}],
    }, "real_kept")


def _synthetic_meetings() -> list[dict]:
    m1 = normalize_meeting({
        "meeting_id": "SYN1", "title": "Demo Sprint Planning", "date": "2026-04-02",
        "participants": ["Maya Chen", "Devon Brooks"], "project": "DemoPortal",
        "source_mode": "mock_mcp",
        "transcript": (
            "[10:00] Maya Chen (Product Manager): We decided the demo release date is April 20 for the DemoPortal project.\n"
            "[10:05] Devon Brooks (Backend Lead): I will implement the search filter API before April 17."
        ),
        "decisions": [{"text": "Demo release date is April 20", "status": "Confirmed", "speaker": "Maya Chen", "timestamp": "10:00"}],
        "action_items": [{"task": "Implement search filter API", "assignee": "Devon Brooks", "deadline": "2026-04-17", "status": "Open"}],
        "risks": [{"text": "Search indexing delay could affect demo schedule", "severity": "Medium"}],
    }, "mock_mcp")
    m2 = normalize_meeting({
        "meeting_id": "SYN2", "title": "Demo Design Review", "date": "2026-04-05",
        "participants": ["Priya Nair"], "project": "DemoPortal",
        "source_mode": "local_json",
        "transcript": (
            "[14:00] Priya Nair (Frontend Lead): We chose a clean two-column layout for the DemoPortal dashboard.\n"
            "[14:05] Priya Nair (Frontend Lead): I will share the Figma prototype by April 12."
        ),
        "decisions": [{"text": "Two-column layout chosen for dashboard", "status": "Confirmed", "speaker": "Priya Nair", "timestamp": "14:00"}],
        "action_items": [{"task": "Share Figma prototype", "assignee": "Priya Nair", "deadline": "2026-04-12", "status": "Open"}],
        "risks": [],
    }, "local_json")
    return [m1, m2]


@pytest.fixture
def seeded_db(tmp_path, monkeypatch):
    """Tmp SQLite DB holding 1 private (real_kept) + 2 synthetic meetings."""
    db_path = tmp_path / "public_demo.db"
    db = Database(str(db_path))
    pm = _private_meeting()
    db.upsert_meeting(pm)
    db.set_indexing_status(pm["meeting_id"], "indexed")
    for m in _synthetic_meetings():
        db.upsert_meeting(m)
        db.set_indexing_status(m["meeting_id"], "indexed")
    monkeypatch.setitem(CONFIG, "database_path", str(db_path))
    return db


def _enable_public_demo(monkeypatch):
    monkeypatch.setenv("PUBLIC_DEMO", "true")
    monkeypatch.setitem(CONFIG, "public_demo", True)
    assert is_public_demo() is True


# ---------------- 1. MCP mode lockdown ----------------

def test_public_demo_converts_real_kept_to_mock_and_blocks_forced_real(monkeypatch, seeded_db, tmp_path):
    _enable_public_demo(monkeypatch)
    monkeypatch.setitem(CONFIG, "mcp_mode", "real")
    monkeypatch.setitem(CONFIG, "kept_mcp_url", FAKE_KEPT_URL)

    for alias in ("real", "real_kept", "kept"):
        c = MeetingClient(mode=alias)
        assert c.mode == "MOCK_MCP", f"{alias} must be forced to MOCK_MCP in public demo"
    c_default = MeetingClient()  # picks up CONFIG['mcp_mode']='real'
    assert c_default.mode == "MOCK_MCP"
    assert c_default.status(seeded_db)["connected"] is True  # mock server reachable

    # Even if a caller bypasses __init__ and forces REAL_KEPT after construction,
    # every network/sync entry point refuses under PUBLIC_DEMO.
    forced = MeetingClient(mode="mock")
    forced.mode = "REAL_KEPT"
    with pytest.raises(MCPError):
        forced._transport_cm()
    with pytest.raises(MCPError):
        forced.discover_tools()
    with pytest.raises(MCPError):
        forced.sync_meetings(seeded_db)
    with pytest.raises(MCPError):
        forced.list_meetings()


def test_public_demo_mcp_sync_preserves_private_rows_and_only_syncs_synthetic(monkeypatch, seeded_db, tmp_path):
    _enable_public_demo(monkeypatch)
    tmp_store = rag.VectorStore(str(tmp_path / "chroma_sync"))
    monkeypatch.setattr(rag, "_store", tmp_store)

    before_priv = seeded_db.get_meeting(PRIVATE_MEETING_ID)
    stats = MeetingClient(mode="real").sync_meetings(seeded_db, vector_store=tmp_store)
    assert stats["mode"] == "MOCK_MCP"
    # Private row still present in raw DB (never modified/deleted by synthetic reconciliation),
    # and never visible via synthetic-only queries.
    after_priv = seeded_db.get_meeting(PRIVATE_MEETING_ID)
    assert after_priv is not None and after_priv["source_mode"] == "real_kept"
    assert PRIVATE_MARKER in after_priv["transcript"]
    assert seeded_db.list_meetings(synthetic_only=True)
    assert all(m["meeting_id"] != PRIVATE_MEETING_ID for m in seeded_db.list_meetings(synthetic_only=True))
    # Mock-synced synthetic rows use mock source modes, not real_kept
    for m in seeded_db.list_meetings():
        if m["meeting_id"] != PRIVATE_MEETING_ID:
            assert m["source_mode"] in ("mock", "mock_mcp", "local_json")


# ---------------- 2. Private data isolation: DB, insights, vector index, RAG ----------------

def test_private_data_excluded_from_db_insights_and_rag_even_with_dirty_index(monkeypatch, seeded_db, tmp_path):
    # Build a vector store BEFORE public demo that physically contains private chunks
    # (worst case: shared vector store previously used in non-public mode).
    monkeypatch.setitem(CONFIG, "database_path", str(tmp_path / "meta.db"))
    store = rag.VectorStore(str(tmp_path / "chroma_dirty"))
    rag.index_meetings([seeded_db.get_meeting(PRIVATE_MEETING_ID)] + seeded_db.list_meetings(synthetic_only=True), store=store)
    assert store.count() > 0
    assert any(d["metadata"]["meeting_id"] == PRIVATE_MEETING_ID for d in store.all_docs())
    monkeypatch.setattr(rag, "_store", store)

    # Sanity: without public demo, private evidence IS retrievable (proves test setup actually indexed it)
    priv_before = rag.retrieve_context(f"What is {PRIVATE_MARKER} acquisition price?", store=store)
    assert any(PRIVATE_MARKER in c.get("text", "") for c in priv_before)

    # Now enable PUBLIC_DEMO
    _enable_public_demo(monkeypatch)

    # DB synthetic_only filters
    assert seeded_db.meeting_count(synthetic_only=True) == 2
    assert seeded_db.meeting_count() == 3  # raw unfiltered count unchanged (non-destructive)
    assert all(m["meeting_id"] != PRIVATE_MEETING_ID for m in seeded_db.list_meetings(synthetic_only=True))
    for rows in (seeded_db.list_decisions(synthetic_only=True),
                 seeded_db.list_action_items(synthetic_only=True),
                 seeded_db.list_risks(synthetic_only=True)):
        blob = json.dumps(rows)
        assert PRIVATE_MARKER not in blob and PRIVATE_MEETING_ID not in blob and "Board M&A" not in blob

    # Insights functions (all _syn()-filtered internally)
    metrics = insights.meeting_metrics(seeded_db)
    assert metrics["total_meetings"] == 2
    assert metrics["decisions"] == 2 and metrics["action_items"] == 2 and metrics["risks"] == 1
    for out in (insights.build_decision_tracker(seeded_db), insights.build_action_items(seeded_db),
                insights.build_risks(seeded_db), insights.detect_conflicts(seeded_db), metrics):
        assert PRIVATE_MARKER not in json.dumps(out)

    # RAG retrieval must not return private chunks even though they are IN the vector store
    ctx = rag.retrieve_context(f"What is {PRIVATE_MARKER} acquisition price?", store=store)
    assert all(c["metadata"]["meeting_id"] != PRIVATE_MEETING_ID for c in ctx)
    assert all(c["metadata"].get("source_mode") in ("mock", "mock_mcp", "local_json") for c in ctx)
    assert all(PRIVATE_MARKER not in c.get("text", "") for c in ctx)

    # answer_question answer + citations never leak private marker
    r = rag.answer_question(f"What was decided about {PRIVATE_MARKER}?", store=store)
    assert PRIVATE_MARKER not in r["answer"] and PRIVATE_MEETING_ID not in json.dumps(r["citations"])

    # index_meetings called directly with private meeting under PUBLIC_DEMO skips it
    stats = rag.index_meetings([_private_meeting()], store=store)
    assert stats["chunks"] == 0 and stats["meetings"] == 0


# ---------------- 3. Global-empty backfill guard ----------------

def test_backfill_runs_only_when_both_structured_tables_globally_empty(tmp_path):
    db = Database(str(tmp_path / "bf.db"))
    m1 = normalize_meeting({
        "meeting_id": "BF1", "title": "Migration Planning", "date": "2026-03-01",
        "participants": ["Asha Rao"], "project": "Infra", "source_mode": "mock",
        "transcript": "[09:00] Asha Rao (Lead): We decided to migrate the cluster to the new region next month.",
    }, "mock")
    m2 = normalize_meeting({
        "meeting_id": "BF2", "title": "Load Testing Sync", "date": "2026-03-02",
        "participants": ["Omar Ali"], "project": "Infra", "source_mode": "mock",
        "transcript": "[10:00] Omar Ali (QA): I will run the load test suite before Friday to verify throughput.",
    }, "mock")
    # Keep transcripts explicit without source decisions/actions so heuristic backfill has material
    for m in (m1, m2):
        m["decisions"], m["action_items"], m["risks"] = [], [], []
        db.upsert_meeting(m)

    # Case 1: completely empty -> backfill adds rows; second call adds 0 (idempotent)
    added_first = db.backfill_structured_from_segments()
    assert added_first > 0
    assert db.backfill_structured_from_segments() == 0

    # Case 2: fresh DB with ONLY ONE pre-existing decision row -> globally non-empty -> returns 0
    db2 = Database(str(tmp_path / "bf2.db"))
    for m in (m1, m2):
        m2_copy = dict(m, decisions=[{"text": "Manually curated decision", "status": "Confirmed"}] if m["meeting_id"] == "BF1" else [])
        db2.upsert_meeting(m2_copy)
    before_d = len(db2.list_decisions())
    assert db2.backfill_structured_from_segments() == 0
    assert len(db2.list_decisions()) == before_d

    # Case 3: decisions empty but action_items non-empty -> still must NOT backfill
    db3 = Database(str(tmp_path / "bf3.db"))
    for m in (m1, m2):
        m3_copy = dict(m, action_items=[{"task": "Manual task", "assignee": "Asha Rao"}] if m["meeting_id"] == "BF1" else [])
        db3.upsert_meeting(m3_copy)
    assert len(db3.list_decisions()) == 0
    assert db3.backfill_structured_from_segments() == 0
    assert len(db3.list_decisions()) == 0


# ---------------- 4. Session isolation ----------------

def test_session_isolation_conversations_db_level(tmp_path):
    db = Database(str(tmp_path / "sess.db"))
    cA = db.create_conversation("Session A topic", session_id="sess-A")
    cB = db.create_conversation("Session B topic", session_id="sess-B")
    db.add_message(cA, "user", "Question from session A", [{"id": 1, "meeting_id": "SYN1", "excerpt": "demo"}],
                   session_id="sess-A")
    db.add_message(cA, "assistant", "Answer for session A", session_id="sess-A")
    db.add_message(cB, "user", "Question from session B", session_id="sess-B")

    assert len(db.get_messages(cA, session_id="sess-A")) == 2
    assert db.get_messages(cA, session_id="sess-B") == []
    assert db.get_messages(cB, session_id="sess-A") == []
    assert db.owns_conversation(cA, "sess-A") is True
    assert db.owns_conversation(cA, "sess-B") is False

    # Cross-session write raises PermissionError and writes nothing
    with pytest.raises(PermissionError):
        db.add_message(cA, "user", "Injected by session B", session_id="sess-B")
    assert len(db.get_messages(cA, session_id="sess-A")) == 2

    # Conversation listings are scoped per session
    ids_b = [c["conversation_id"] for c in db.list_conversations("sess-B")]
    ids_a = [c["conversation_id"] for c in db.list_conversations("sess-A")]
    assert ids_b == [cB] and cA not in ids_b
    assert ids_a == [cA] and cB not in ids_a


# ---------------- 5. Full-page PUBLIC_DEMO AppTest security verification ----------------

def _rendered_strings(at) -> list[str]:
    vals: list[str] = []
    for attr in ("markdown", "caption", "text", "info", "warning", "error", "success"):
        for el in getattr(at, attr, []) or []:
            v = getattr(el, "value", None)
            if isinstance(v, str):
                vals.append(v)
    for el in getattr(at, "button", []) or []:
        if getattr(el, "label", None):
            vals.append(el.label)
    for el in getattr(at, "expander", []) or []:
        if getattr(el, "label", None):
            vals.append(el.label)
    for el in getattr(at, "selectbox", []) or []:
        vals.extend(str(o) for o in (getattr(el, "options", []) or []))
    return vals


def test_public_demo_all_pages_hide_private_and_secrets_and_disable_admin(tmp_path, monkeypatch):
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    # Seed tmp DB with private + synthetic rows
    db_path = tmp_path / "ui_public.db"
    db = Database(str(db_path))
    pm = _private_meeting()
    db.upsert_meeting(pm)
    db.set_indexing_status(pm["meeting_id"], "indexed")
    for m in _synthetic_meetings():
        db.upsert_meeting(m)
        db.set_indexing_status(m["meeting_id"], "indexed")

    # Offline Gemini client override from the start so the vector index and query
    # embeddings both use local 384-dim vectors (no network calls, no index rebuild).
    monkeypatch.setattr(llm, "get_client", lambda: None)
    monkeypatch.setattr(llm, "_client", None)
    monkeypatch.setattr(rag, "_probe_sig", None)

    chroma_path = tmp_path / "chroma_ui"
    store = rag.VectorStore(str(chroma_path))
    rag.index_meetings([pm] + _synthetic_meetings(), store=store)

    _enable_public_demo(monkeypatch)
    monkeypatch.setenv("DATABASE_PATH", str(db_path))
    monkeypatch.setenv("CHROMA_PATH", str(chroma_path))
    monkeypatch.setenv("MCP_MODE", "real")  # adversarial config: public demo must override to MOCK_MCP
    monkeypatch.setenv("KEPT_MCP_URL", FAKE_KEPT_URL)
    monkeypatch.setenv("KEPT_MCP_TOKEN", FAKE_KEPT_TOKEN)
    monkeypatch.setenv("GOOGLE_API_KEY", FAKE_GEMINI_SECRET)
    monkeypatch.setitem(CONFIG, "database_path", str(db_path))
    monkeypatch.setitem(CONFIG, "chroma_path", str(chroma_path))
    monkeypatch.setitem(CONFIG, "google_api_key", FAKE_GEMINI_SECRET)
    monkeypatch.setitem(CONFIG, "kept_mcp_url", FAKE_KEPT_URL)
    monkeypatch.setitem(CONFIG, "kept_mcp_token", FAKE_KEPT_TOKEN)
    monkeypatch.setitem(CONFIG, "mcp_mode", "real")
    monkeypatch.setattr(rag, "_store", store)
    monkeypatch.setattr(rag, "_probe_sig", None)

    base = Path(__file__).resolve().parent.parent
    pages = ["app.py", "pages/0_Overview.py", "pages/1_Meetings.py", "pages/2_Insights.py",
             "pages/3_Evaluation.py", "pages/4_Monitoring.py", "pages/5_Connection.py"]
    forbidden = [PRIVATE_MARKER, "Board M&A", "Helena Cross", PRIVATE_MEETING_ID,
                 FAKE_GEMINI_SECRET, FAKE_KEPT_TOKEN, FAKE_KEPT_URL, "private-kept.invalid"]

    try:
        st.cache_resource.clear()
        for page in pages:
            st.cache_resource.clear()
            at = AppTest.from_file(str(base / page), default_timeout=120)
            at.run()
            assert not at.exception, f"{page} exception under PUBLIC_DEMO: {[str(e.value) for e in at.exception]}"
            strings = _rendered_strings(at)
            joined = "\n".join(strings)
            for f in forbidden:
                assert f not in joined, f"{page} leaked forbidden value {f!r}: {[s for s in strings if f in s][:2]}"

            if page == "app.py":
                # MCP real coerced to MOCK_MCP in UI banner
                assert any("MOCK_MCP" in s for s in strings)
                # Indexed meetings metric reflects synthetic count (2), not total DB count (3)
                metric_vals = {m.label: m.value for m in at.metric}
                assert str(metric_vals.get("Indexed meetings")) == "2"
                # Meeting filter selectbox never lists PRV1
                m_opts = [sb for sb in at.selectbox if sb.label == "Meeting"][0].options
                assert all("PRV1" not in o for o in m_opts)
                # Public chat about private marker never leaks it and never mutates shared meetings/decisions.
                # Note: the UI legitimately echoes the user's OWN typed prompt in st.markdown(question);
                # what must never leak is private evidence in assistant answers, citations, or expanders.
                n_meetings_before = len(db.list_meetings())
                n_dec_before = len(db.list_decisions())
                user_q = f"What was decided about {PRIVATE_MARKER}?"
                at.chat_input[0].set_value(user_q).run()
                assert not at.exception
                chat_strings = [s for s in _rendered_strings(at) if user_q not in s]
                assert all(PRIVATE_MARKER not in s for s in chat_strings), (
                    f"private marker leaked outside user's own prompt echo: "
                    f"{[s for s in chat_strings if PRIVATE_MARKER in s][:3]}"
                )
                for m in at.session_state["messages"]:
                    if m["role"] == "assistant":
                        assert PRIVATE_MARKER not in m["content"]
                        assert PRIVATE_MARKER not in json.dumps(m.get("citations") or [])
                        assert PRIVATE_MEETING_ID not in json.dumps(m.get("citations") or [])
                assert len(Database(str(db_path)).list_meetings()) == n_meetings_before
                assert len(Database(str(db_path)).list_decisions()) == n_dec_before

            elif page == "pages/1_Meetings.py":
                btns = {b.label: b for b in at.button}
                assert btns["Synchronize meetings"].disabled is True
                assert btns["Rebuild index"].disabled is True

            elif page == "pages/3_Evaluation.py":
                btns = {b.label: b for b in at.button}
                assert btns["Run evaluation"].disabled is True
                assert any("Public demo" in s for s in strings)

            elif page == "pages/5_Connection.py":
                btns = {b.label: b for b in at.button}
                assert btns["Discover tools now"].disabled is True
                assert any("Selected data source:** MOCK_MCP" in s for s in strings)
                # Boolean-only flags for secrets (True is allowed, secret value is not)
                assert any("Gemini API key configured:** True" in s for s in strings)
                assert any("Kept MCP URL configured:** True" in s for s in strings)
                # Local mock tools discovered via stdio (read-only synthetic tools only)
                assert len(at.dataframe) >= 1
    finally:
        st.cache_resource.clear()


def test_independent_apptest_sessions_have_distinct_session_ids_and_reset_foreign_conversation(tmp_path, monkeypatch):
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    db_path = tmp_path / "iso_ui.db"
    db = Database(str(db_path))
    for m in _synthetic_meetings():
        db.upsert_meeting(m)
        db.set_indexing_status(m["meeting_id"], "indexed")

    chroma_path = tmp_path / "chroma_iso"
    store = rag.VectorStore(str(chroma_path))
    rag.index_meetings(_synthetic_meetings(), store=store)

    monkeypatch.setenv("PUBLIC_DEMO", "true")
    monkeypatch.setitem(CONFIG, "public_demo", True)
    monkeypatch.setenv("DATABASE_PATH", str(db_path))
    monkeypatch.setenv("CHROMA_PATH", str(chroma_path))
    monkeypatch.setenv("MCP_MODE", "mock")
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setitem(CONFIG, "database_path", str(db_path))
    monkeypatch.setitem(CONFIG, "chroma_path", str(chroma_path))
    monkeypatch.setitem(CONFIG, "google_api_key", "")
    monkeypatch.setitem(CONFIG, "mcp_mode", "mock")
    monkeypatch.setattr(llm, "_client", None)
    monkeypatch.setattr(rag, "_store", store)

    base = Path(__file__).resolve().parent.parent
    try:
        st.cache_resource.clear()
        at1 = AppTest.from_file(str(base / "app.py"), default_timeout=120).run()
        st.cache_resource.clear()
        at2 = AppTest.from_file(str(base / "app.py"), default_timeout=120).run()
        sid1, sid2 = at1.session_state["session_id"], at2.session_state["session_id"]
        assert sid1 and sid2 and sid1 != sid2

        # Session 2 creates its own private-in-demo conversation with a message
        c2 = db.create_conversation("Session2 only", session_id=sid2)
        db.add_message(c2, "user", "Session 2 secret question text", session_id=sid2)

        # Session 1 state is tampered with (conversation_id pointing to session 2's conversation):
        # app.py ownership check rejects it and creates a fresh owned conversation with empty messages.
        at1.session_state["conversation_id"] = c2
        at1.session_state["messages"] = [{"role": "user", "content": "Session 2 secret question text"}]
        at1.run()
        assert not at1.exception
        assert at1.session_state["conversation_id"] != c2
        assert db.owns_conversation(at1.session_state["conversation_id"], sid1) is True
        assert at1.session_state["messages"] == []
        joined_md = "\n".join(m.value for m in at1.markdown)
        assert "Session 2 secret question text" not in joined_md
    finally:
        st.cache_resource.clear()


# ---------------- 6. Rate limiting for Gemini-consuming UI actions ----------------

def test_rate_limiter_per_session_window_isolation_and_scope(monkeypatch):
    reset_rate_limits()
    monkeypatch.setitem(RATE_LIMIT_RULES, "chat",
                        {"window_sec": 60.0, "per_session": 2, "global": 10})
    try:
        # Two allowed questions for session A; third denied with a retry hint.
        assert check_rate_limit("chat", "sess-A", now=100.0) == (True, 0)
        assert check_rate_limit("chat", "sess-A", now=101.0) == (True, 0)
        ok, retry = check_rate_limit("chat", "sess-A", now=102.0)
        assert ok is False and retry == 58
        # Denied attempts must not consume quota: session B still has its full budget.
        assert check_rate_limit("chat", "sess-B", now=103.0) == (True, 0)
        assert check_rate_limit("chat", "sess-B", now=104.0) == (True, 0)
        assert check_rate_limit("chat", "sess-B", now=105.0)[0] is False
        # Separate feature bucket is independent of the chat bucket.
        assert check_rate_limit("summary", "sess-A", now=105.0) == (True, 0)
        # Once the old timestamps leave the 60 s window, session A is allowed again.
        assert check_rate_limit("chat", "sess-A", now=160.0) == (True, 0)
    finally:
        reset_rate_limits()


def test_rate_limiter_global_cap_spans_new_sessions_and_prunes_buckets(monkeypatch):
    reset_rate_limits()
    monkeypatch.setitem(RATE_LIMIT_RULES, "summary",
                        {"window_sec": 60.0, "per_session": 10, "global": 2})
    try:
        # Fresh session ids cannot bypass the app-wide cap.
        assert check_rate_limit("summary", "new-session-1", now=200.0) == (True, 0)
        assert check_rate_limit("summary", "new-session-2", now=201.0) == (True, 0)
        ok, retry = check_rate_limit("summary", "new-session-3", now=202.0)
        assert ok is False and retry == 58
        # Rejected attempt is not recorded; after the window slides it succeeds.
        assert check_rate_limit("summary", "new-session-3", now=260.0) == (True, 0)
    finally:
        reset_rate_limits()


def test_public_chat_rate_limit_blocks_excess_live_gemini_questions(tmp_path, monkeypatch):
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    db_path = tmp_path / "rl_chat.db"
    db = Database(str(db_path))
    for m in _synthetic_meetings():
        db.upsert_meeting(m, _status="indexed")
    chroma_path = tmp_path / "rl_chat_chroma"
    store = rag.VectorStore(str(chroma_path))

    monkeypatch.setattr(llm, "get_client", lambda: None)
    monkeypatch.setattr(llm, "_client", None)
    monkeypatch.setattr(rag, "_probe_sig", None)
    rag.index_meetings(_synthetic_meetings(), store=store)

    _enable_public_demo(monkeypatch)
    monkeypatch.setenv("DATABASE_PATH", str(db_path))
    monkeypatch.setenv("CHROMA_PATH", str(chroma_path))
    monkeypatch.setenv("MCP_MODE", "mock")
    monkeypatch.setitem(CONFIG, "database_path", str(db_path))
    monkeypatch.setitem(CONFIG, "chroma_path", str(chroma_path))
    monkeypatch.setitem(CONFIG, "mcp_mode", "mock")
    monkeypatch.setattr(rag, "_store", store)

    monkeypatch.setitem(RATE_LIMIT_RULES, "chat",
                        {"window_sec": 60.0, "per_session": 1, "global": 5})
    calls: list[str] = []

    def fake_answer(question, history=None, filters=None, store=None):
        calls.append(question)
        return {
            "answer": "Synthetic answer from the demo release date evidence [1].",
            "mode": "gemini", "response_ms": 1.0, "retried": False,
            "citations": [{"id": 1, "title": "Demo Sprint Planning", "date": "2026-04-02",
                           "excerpt": "We decided the demo release date is April 20.",
                           "speaker": "Maya Chen", "timestamp": "10:00"}],
            "retrieval_ms": 0.5, "status": "answered", "request_id": "rl-test",
        }

    monkeypatch.setattr(rag, "answer_question", fake_answer)
    monkeypatch.setattr(llm, "get_client", lambda: object())
    monkeypatch.setattr(llm, "is_live", lambda: True)

    base = Path(__file__).resolve().parent.parent
    try:
        reset_rate_limits()
        st.cache_resource.clear()
        at = AppTest.from_file(str(base / "app.py"), default_timeout=120).run()
        assert not at.exception
        at.chat_input[0].set_value("What is the demo release date?").run()
        assert not at.exception
        assert len(calls) == 1
        assert len(at.session_state["messages"]) == 2

        at.chat_input[0].set_value("Second question must be rate limited").run()
        assert not at.exception
        assert len(calls) == 1, "rate-limited question must not call the answer path"
        assert any("Rate limit reached" in w.value for w in at.warning)
        assert len(at.session_state["messages"]) == 2
        assert all("Second question must be rate limited" != m["content"]
                   for m in at.session_state["messages"])
    finally:
        reset_rate_limits()
        st.cache_resource.clear()


def test_insights_generate_summary_rate_limit_blocks_excess_live_calls(tmp_path, monkeypatch):
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    db_path = tmp_path / "rl_summary.db"
    db = Database(str(db_path))
    for m in _synthetic_meetings():
        db.upsert_meeting(m, _status="indexed")

    _enable_public_demo(monkeypatch)
    monkeypatch.setenv("DATABASE_PATH", str(db_path))
    monkeypatch.setenv("MCP_MODE", "mock")
    monkeypatch.setitem(CONFIG, "database_path", str(db_path))
    monkeypatch.setitem(CONFIG, "mcp_mode", "mock")
    monkeypatch.setitem(RATE_LIMIT_RULES, "summary",
                        {"window_sec": 60.0, "per_session": 1, "global": 5})
    calls: list[str] = []

    def fake_summary(transcript):
        calls.append(transcript)
        return "LIVE summary text from mocked Gemini client."

    monkeypatch.setattr(llm, "is_live", lambda: True)
    monkeypatch.setattr(llm, "get_client", lambda: object())
    monkeypatch.setattr(llm, "summarize_meeting", fake_summary)

    base = Path(__file__).resolve().parent.parent
    try:
        reset_rate_limits()
        st.cache_resource.clear()
        at = AppTest.from_file(str(base / "pages" / "2_Insights.py"), default_timeout=120).run()
        assert not at.exception
        sb = next(s for s in at.selectbox if s.label == "Select meeting")
        assert len(sb.options) == 2

        next(b for b in at.button if b.label == "Generate summary").click().run()
        assert not at.exception
        assert len(calls) == 1
        assert "LIVE summary text from mocked Gemini client." in "\n".join(
            str(getattr(el, "value", "")) for el in at.markdown)

        # Switch to the second (uncached) meeting; the second live summary is denied.
        sb = next(s for s in at.selectbox if s.label == "Select meeting")
        sb.set_value(sb.options[1]).run()
        assert not at.exception
        next(b for b in at.button if b.label == "Generate summary").click().run()
        assert not at.exception
        assert len(calls) == 1, "rate-limited summary must not call Gemini"
        assert any("Rate limit reached" in w.value for w in at.warning)
    finally:
        reset_rate_limits()
        st.cache_resource.clear()
