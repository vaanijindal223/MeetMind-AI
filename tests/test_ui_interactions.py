"""Full 7-page UI interaction tests via Streamlit AppTest (offline, isolated).

Every test runs against a throwaway tmp SQLite DB and tmp Chroma store with three
fictional synthetic meetings. Real repo data (data/meetmind.db, data/chroma/) and
external Gemini APIs are never touched (`llm.get_client` forced to None).
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

import llm
import rag
from config import CONFIG
from database import Database
from utils import normalize_meeting

BASE = Path(__file__).resolve().parent.parent


def _fixture_meetings() -> list[dict]:
    m1 = normalize_meeting({
        "meeting_id": "UI1", "title": "Phoenix Deployment Planning", "date": "2026-03-10",
        "participants": ["Nina Patel", "Owen Clarke"], "project": "Phoenix", "source_mode": "mock_mcp",
        "summary": "Phoenix deployment planning covering the April 18 deployment deadline, backend responsibilities, and payment certification risks.",
        "transcript": (
            "[09:00] Nina Patel (Engineering Manager): We decided the deployment deadline for Project Phoenix is April 18 and the staging environment must be frozen by April 15.\n"
            "[09:05] Owen Clarke (Backend Lead): I am responsible for backend development of the Phoenix deployment service and I will deliver the API changes by April 12.\n"
            "[09:10] Nina Patel (Engineering Manager): The main risk is third-party payment certification delaying the Phoenix deployment rollout."
        ),
        "decisions": [{"text": "Deployment deadline for Project Phoenix is April 18", "status": "Confirmed", "speaker": "Nina Patel", "timestamp": "09:00"}],
        "action_items": [{"task": "Deliver Phoenix deployment API changes", "assignee": "Owen Clarke", "deadline": "2026-04-12", "status": "Open", "speaker": "Owen Clarke", "timestamp": "09:05"}],
        "risks": [{"text": "Third-party payment certification delaying Phoenix deployment rollout", "severity": "High", "owner": "Nina Patel", "status": "Open"}],
    }, "mock_mcp")
    m2 = normalize_meeting({
        "meeting_id": "UI2", "title": "Phoenix Deployment Review", "date": "2026-03-24",
        "participants": ["Nina Patel", "Owen Clarke", "Sara Kim"], "project": "Phoenix", "source_mode": "mock_mcp",
        "summary": "Phoenix deployment review revising the deployment deadline from April 18 to April 25.",
        "transcript": (
            "[10:00] Nina Patel (Engineering Manager): We moved the Phoenix deployment deadline from April 18 to April 25 because payment certification is still pending.\n"
            "[10:05] Owen Clarke (Backend Lead): I will update the deployment rollback runbook before April 21.\n"
            "[10:10] Sara Kim (Security Lead): I will complete the Phoenix security audit by April 20."
        ),
        "decisions": [{"text": "Phoenix deployment deadline moved from April 18 to April 25", "status": "Revised", "speaker": "Nina Patel", "timestamp": "10:00"}],
        "action_items": [
            {"task": "Update deployment rollback runbook", "assignee": "Owen Clarke", "deadline": "2026-04-21", "status": "Open", "speaker": "Owen Clarke", "timestamp": "10:05"},
            {"task": "Complete Phoenix security audit", "assignee": "Sara Kim", "deadline": "2026-04-20", "status": "Open", "speaker": "Sara Kim", "timestamp": "10:10"},
        ],
        "risks": [{"text": "Payment certification remains pending for Phoenix rollout", "severity": "Medium", "owner": "Sara Kim", "status": "Open"}],
    }, "mock_mcp")
    m3 = normalize_meeting({
        "meeting_id": "UI3", "title": "Orchard Catering Menu", "date": "2026-04-02",
        "participants": ["Elena Moss"], "project": "Office", "source_mode": "mock_mcp",
        "summary": "Company picnic catering budget decision.",
        "transcript": "[11:00] Elena Moss (Office Manager): We decided the company picnic catering budget is 4000 dollars and I will confirm the venue menu by April 8.",
        "decisions": [{"text": "Company picnic catering budget is 4000 dollars", "status": "Confirmed", "speaker": "Elena Moss", "timestamp": "11:00"}],
        "action_items": [{"task": "Confirm the picnic venue menu", "assignee": "Elena Moss", "deadline": "2026-04-08", "status": "Open", "speaker": "Elena Moss", "timestamp": "11:00"}],
        "risks": [],
    }, "mock_mcp")
    return [m1, m2, m3]


def _seed_tmp(tmp_path, monkeypatch, with_meetings: bool = True) -> SimpleNamespace:
    import streamlit as st

    db_path = tmp_path / "ui.db"
    db = Database(str(db_path))
    if with_meetings:
        for m in _fixture_meetings():
            db.upsert_meeting(m, _status="indexed")
    chroma_path = tmp_path / "chroma"
    store = rag.VectorStore(str(chroma_path))
    rag.index_meetings(db.list_meetings(), store=store) if with_meetings else None

    monkeypatch.setenv("DATABASE_PATH", db_path.as_posix())
    monkeypatch.setenv("CHROMA_PATH", chroma_path.as_posix())
    monkeypatch.setenv("MCP_MODE", "mock")
    monkeypatch.setenv("PUBLIC_DEMO", "false")
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setitem(CONFIG, "database_path", str(db_path))
    monkeypatch.setitem(CONFIG, "chroma_path", str(chroma_path))
    monkeypatch.setitem(CONFIG, "mcp_mode", "mock")
    monkeypatch.setitem(CONFIG, "public_demo", False)
    monkeypatch.setitem(CONFIG, "google_api_key", "")
    monkeypatch.setitem(CONFIG, "kept_mcp_url", "")
    monkeypatch.setitem(CONFIG, "kept_mcp_token", "")
    monkeypatch.setattr(llm, "get_client", lambda: None)
    monkeypatch.setattr(llm, "_client", None)
    monkeypatch.setattr(rag, "_store", store)
    monkeypatch.setattr(rag, "_probe_sig", None)
    st.cache_resource.clear()
    return SimpleNamespace(db=db, db_path=db_path, store=store)


@pytest.fixture
def ui_env(tmp_path, monkeypatch):
    import streamlit as st
    env = _seed_tmp(tmp_path, monkeypatch, with_meetings=True)
    yield env
    st.cache_resource.clear()


def _run_page(rel: str):
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(BASE / rel), default_timeout=120).run()
    assert not at.exception, f"{rel} exception: {[str(e.value) for e in at.exception]}"
    return at


def _all_text(at) -> str:
    parts = []
    for attr in ("markdown", "caption", "text", "info", "warning", "error", "success"):
        for el in getattr(at, attr, []) or []:
            v = getattr(el, "value", None)
            if isinstance(v, str):
                parts.append(v)
    for el in getattr(at, "button", []) or []:
        if getattr(el, "label", None):
            parts.append(el.label)
    return "\n".join(parts)


def _metrics(at) -> dict:
    return {m.label: m.value for m in at.metric}


# ================= 1. AI Chat (app.py) =================

def test_chat_suggested_question_citations_and_reopen_conversation(ui_env):
    at = _run_page("app.py")
    assert "MOCK_MCP" in _all_text(at)
    assert "Local extractive (no Gemini client)" in _all_text(at)

    # Suggested question button populates question -> grounded cited answer
    next(b for b in at.button if b.key == "sug0").click().run()
    assert not at.exception
    msgs = at.session_state["messages"]
    assistants = [m for m in msgs if m["role"] == "assistant"]
    assert len(assistants) == 1 and assistants[0]["content"] != rag.NO_ANSWER
    assert assistants[0]["citations"], "answered question must carry citations"

    md = "\n".join(m.value for m in at.markdown)
    assert "Mode: extractive" in "\n".join(c.value for c in at.caption)
    assert "**Speaker:**" in md and "**Timestamp:**" in md and "**Evidence:**" in md
    assert "Nina Patel" in md or "Owen Clarke" in md
    src_labels = [e.label for e in at.expander if e.label.startswith("Source [")]
    assert len(src_labels) >= 1
    # Speaker names and clock timestamps never fabricated in citation metadata
    for m in assistants[0]["citations"]:
        assert m["speaker"] in ("Nina Patel", "Owen Clarke", "Sara Kim", "Elena Moss")
        assert m.get("timestamp") and ":" in m["timestamp"]

    # Markdown export download button rendered once messages exist
    dl_labels = [d.label for d in at.download_button]
    assert "Download conversation (Markdown)" in dl_labels

    # Saved conversation in DB is owned by this session
    cid1 = at.session_state["conversation_id"]
    ans1 = assistants[0]["content"]
    n_msgs_db = len(Database(str(ui_env.db_path)).get_messages(cid1, session_id=at.session_state["session_id"]))
    assert n_msgs_db == 2

    # New conversation clears visible chat; previous conversation button restores messages + citations
    next(b for b in at.button if b.label == "New conversation").click().run()
    assert not at.exception
    cid2 = at.session_state["conversation_id"]
    assert cid2 != cid1 and at.session_state["messages"] == []
    assert [e for e in at.expander if e.label.startswith("Source [")] == []

    next(b for b in at.button if b.key == f"conv{cid1}").click().run()
    assert not at.exception
    assert at.session_state["conversation_id"] == cid1
    assert len(at.session_state["messages"]) == 2
    assert at.session_state["messages"][-1]["content"] == ans1
    assert [e for e in at.expander if e.label.startswith("Source [")], "citations restored on reopen"
    assert rag.validate_citations(ans1, at.session_state["messages"][-1]["citations"],
                                  context=rag.retrieve_context(msgs[0]["content"], store=ui_env.store))


def test_chat_followup_meeting_participant_and_date_filters(ui_env):
    at = _run_page("app.py")
    # First turn + follow-up pronoun resolution via conversation history
    at.chat_input[0].set_value("What was the initial Phoenix deployment deadline?").run()
    assert not at.exception
    at.chat_input[0].set_value("Why was it moved?").run()
    assert not at.exception
    msgs = at.session_state["messages"]
    assert len(msgs) == 4 and [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"]
    assert "April 25" in msgs[-1]["content"] and "payment certification" in msgs[-1]["content"]
    assert {c["meeting_id"] for c in msgs[-1]["citations"]} <= {"UI1", "UI2"}

    # Meeting filter restricts context to exactly UI1 (UI2 also discusses deadline but is excluded)
    m_sb = next(sb for sb in at.selectbox if sb.label == "Meeting")
    ui1_opt = next(o for o in m_sb.options if o.startswith("UI1 —"))
    m_sb.set_value(ui1_opt).run()
    assert not at.exception
    at.chat_input[0].set_value("What is the deployment deadline and backend task?").run()
    assert not at.exception
    last_asst = [m for m in at.session_state["messages"] if m["role"] == "assistant"][-1]
    assert last_asst["citations"] and {c["meeting_id"] for c in last_asst["citations"]} == {"UI1"}
    # Latest turn's citation expander titles match filtered meeting (earlier turns on screen
    # legitimately retain their pre-filter citations).
    all_src_exps = [e.label for e in at.expander if e.label.startswith("Source [")]
    new_exps = all_src_exps[-len(last_asst["citations"]):]
    assert new_exps and all("Phoenix Deployment Planning" in t for t in new_exps)
    assert all("Phoenix Deployment Review" not in t for t in new_exps)

    # Participant filter (matching participant answers; non-participant abstains cleanly)
    m_sb = next(sb for sb in at.selectbox if sb.label == "Meeting")
    m_sb.set_value("All").run()
    p_sb = next(sb for sb in at.selectbox if sb.label == "Participant")
    p_sb.set_value("Elena Moss").run()
    at.chat_input[0].set_value("What is the catering budget?").run()
    assert not at.exception
    last_asst = [m for m in at.session_state["messages"] if m["role"] == "assistant"][-1]
    assert "4000" in last_asst["content"] and {c["meeting_id"] for c in last_asst["citations"]} == {"UI3"}

    p_sb = next(sb for sb in at.selectbox if sb.label == "Participant")
    p_sb.set_value("Nina Patel").run()
    at.chat_input[0].set_value("What is the catering budget?").run()
    assert not at.exception
    last_asst = [m for m in at.session_state["messages"] if m["role"] == "assistant"][-1]
    assert last_asst["content"] == rag.NO_ANSWER and last_asst["citations"] == []

    # Date filter: from April 1, 2026 excludes March meetings -> only UI3 (2026-04-02) eligible
    p_sb = next(sb for sb in at.selectbox if sb.label == "Participant")
    p_sb.set_value("All").run()
    d_start = next(d for d in at.date_input if d.label == "From date")
    d_start.set_value(dt.date(2026, 4, 1)).run()
    assert not at.exception
    at.chat_input[0].set_value("What is the catering budget?").run()
    assert not at.exception
    last_asst = [m for m in at.session_state["messages"] if m["role"] == "assistant"][-1]
    assert last_asst["citations"] and {c["meeting_id"] for c in last_asst["citations"]} == {"UI3"}
    at.chat_input[0].set_value("What is the deployment deadline?").run()
    assert not at.exception
    last_asst = [m for m in at.session_state["messages"] if m["role"] == "assistant"][-1]
    assert last_asst["content"] == rag.NO_ANSWER and last_asst["citations"] == []


# ================= 2. Overview (pages/0_Overview.py) =================

def test_overview_metrics_navigation_and_embedding_label(ui_env):
    at = _run_page("pages/0_Overview.py")
    m = _metrics(at)
    db = Database(str(ui_env.db_path))
    assert m["Meetings"] == "3" and m["Indexed"] == "3"
    assert m["Decisions"] == str(len(db.list_decisions()))
    assert m["Action items"] == str(len(db.list_action_items()))
    assert m["Risks"] == str(len(db.list_risks()))
    txt = _all_text(at)
    assert f"Vector chunks: {ui_env.store.count()}" in txt
    assert "Local extractive (no Gemini client)" in txt and "Embedding signature:" in txt

    # Navigation: page_link when supported by runtime, or fallback markdown labels in AppTest
    pl_labels = [getattr(p, "label", "") or "" for p in getattr(at, "page_link", [])]
    all_labels = "\n".join(pl_labels) + "\n" + "\n".join(x.value for x in at.markdown)
    for target in ("AI Chat", "Meetings", "Insights", "Evaluation", "Monitoring", "Connection"):
        assert target in all_labels


# ================= 3. Meetings (pages/1_Meetings.py) =================

def test_meetings_search_participant_filter_rebuild_and_real_sync(ui_env):
    at = _run_page("pages/1_Meetings.py")
    m = _metrics(at)
    assert m["Meetings in database"] == "3" and m["Indexed"] == "3" and m["Failed indexing"] == "0"

    # Case-insensitive search on lowercase query + summary/transcript text
    at.text_input[0].set_value("orchard").run()
    assert not at.exception
    exp_labels = [e.label for e in at.expander]
    assert len(exp_labels) == 1 and "(UI3)" in exp_labels[0]

    # Summary-only search (word present in summary, not title)
    at.text_input[0].set_value("CATERING BUDGET").run()
    assert not at.exception
    assert all("(UI3)" in e.label for e in at.expander) and len(at.expander) == 1

    # Nonsense search -> honest empty state, zero expanders
    at.text_input[0].set_value("zzz-nonexistent-topic-999").run()
    assert not at.exception
    assert len(at.expander) == 0
    assert any("No meetings match" in i.value for i in at.info)

    # Participant filter
    at.text_input[0].set_value("").run()
    sb = next(s for s in at.selectbox if s.label == "Participant filter")
    sb.set_value("Sara Kim").run()
    assert not at.exception
    assert len(at.expander) == 1 and "(UI2)" in at.expander[0].label

    # Reset participant -> all 3 meetings; admin buttons enabled when PUBLIC_DEMO=False
    sb = next(s for s in at.selectbox if s.label == "Participant filter")
    sb.set_value("All").run()
    assert len(at.expander) == 3
    btns = {b.label: b for b in at.button}
    assert btns["Synchronize meetings"].disabled is False
    assert btns["Rebuild index"].disabled is False

    # Rebuild index works on tmp store/DB and reports real counts
    btns["Rebuild index"].click().run()
    assert not at.exception
    assert any("Rebuilt: " in s.value and "local" in s.value for s in at.success)
    assert Database(str(ui_env.db_path)).meeting_count() == 3
    assert _metrics(at)["Indexed"] == "3"

    # Synchronize meetings via REAL stdio MCP into throwaway tmp DB/store
    next(b for b in at.button if b.label == "Synchronize meetings").click().run()
    assert not at.exception
    assert any("Fetched " in s.value for s in at.success)
    db_after = Database(str(ui_env.db_path))
    assert db_after.meeting_count() >= 15, "mock MCP sample meetings imported into tmp DB"
    last_sync = db_after.last_sync()
    assert last_sync and last_sync["status"] == "success" and last_sync["mode"] == "MOCK_MCP"
    assert ui_env.store.count() > 0


# ================= 4. Insights (pages/2_Insights.py) =================

def test_insights_tables_csv_summary_unique_labels_and_empty_state(ui_env, tmp_path, monkeypatch):
    # Insert two meetings with identical date AND title to verify selectbox labels stay unique
    for mid in ("UI4", "UI5"):
        dup = _fixture_meetings()[0]
        dup = {**dup, "meeting_id": mid, "title": "Duplicate Title Meeting", "date": "2026-04-03",
               "transcript": f"[12:00] Nina Patel (Manager): {mid} unique discussion note about budget planning."}
        from utils import content_hash
        dup["content_hash"] = content_hash(dup["transcript"] + mid)
        ui_env.db.upsert_meeting(dup, _status="indexed")

    at = _run_page("pages/2_Insights.py")
    m = _metrics(at)
    assert m["Total meetings"] == "5"
    assert m["Decisions"] == str(len(ui_env.db.list_decisions()))
    assert m["Action items"] == str(len(ui_env.db.list_action_items()))

    # Non-empty decision/action/risk tables + CSV export
    assert len(at.dataframe) >= 3
    assert all(len(df.value) > 0 for df in at.dataframe[:3])
    assert any(d.label == "Download action items (CSV)" for d in at.download_button)

    # Auto-detected conflict expander + history-behind expanders from our superseding decisions
    exp_labels = [e.label for e in at.expander]
    assert any("2026-03-10" in l and "2026-03-24" in l for l in exp_labels)

    # Unique meeting labels (date + title + meeting_id)
    sb = next(s for s in at.selectbox if s.label == "Select meeting")
    assert len(sb.options) == 5 and len(set(sb.options)) == 5
    assert any("(UI4)" in o for o in sb.options) and any("(UI5)" in o for o in sb.options)

    # Offline summary generation (never claims Gemini when offline)
    next(b for b in at.button if b.label == "Generate summary").click().run()
    assert not at.exception
    caps = "\n".join(c.value for c in at.caption)
    assert "Offline summary from stored records — no fabricated AI text." in caps

    # Empty database -> info message and clean st.stop(), no metrics/dataframes, no exception
    empty_env = _seed_tmp(tmp_path / "empty_case", monkeypatch, with_meetings=False)
    at_empty = _run_page("pages/2_Insights.py")
    assert any("No meetings indexed yet" in i.value for i in at_empty.info)
    assert len(at_empty.dataframe) == 0 and len(at_empty.metric) == 0


# ================= 5. Evaluation (pages/3_Evaluation.py) =================

def test_evaluation_page_renders_committed_snapshot_and_split_selector(ui_env):
    snap = json.loads((BASE / "data" / "evaluation_results.json").read_text(encoding="utf-8"))
    s = snap["summary"]
    at = _run_page("pages/3_Evaluation.py")

    btns = {b.label: b for b in at.button}
    assert "Run evaluation" in btns and btns["Run evaluation"].disabled is False
    m = _metrics(at)
    assert m["Questions"] == str(s["total"])
    assert m["Passed"] == f"{s['passed']} / {s['total']}"
    txt = _all_text(at)
    assert f"Effective provider: {snap['provider']}" in txt
    assert f"citation validity {s['citations_valid_count']}/{s['citation_eligible']}" in txt
    assert f"Original 24-question baseline subset: {s['original_subset']['passed']}/24 passed" in txt

    sb = next(x for x in at.selectbox if x.label == "Dataset split")
    sb.set_value("heldout").run()
    assert not at.exception
    assert f"for split '{snap.get('split', 'all')}'" in _all_text(at)


# ================= 6. Monitoring (pages/4_Monitoring.py) =================

def test_monitoring_empty_logs_metrics_nearest_rank_p95_and_alerts(ui_env):
    # Fresh state: no queries, no syncs -> info states and no alerts (store non-empty)
    at = _run_page("pages/4_Monitoring.py")
    assert any("No queries recorded yet" in i.value for i in at.info)
    assert any("No synchronization recorded yet" in i.value for i in at.info)
    assert any("No active alerts" in s.value for s in at.success)

    # 20 query logs with response_ms = 1..20 ms -> nearest-rank p95 = ceil(0.95*20)=19th value = 19 ms
    db = Database(str(ui_env.db_path))
    for i in range(1, 21):
        status = "answered" if i <= 15 else ("abstain" if i <= 18 else "error")
        db.log_query(f"q{i}", 5.0, float(i), status, 1, request_id=f"req-{i}")
    at = _run_page("pages/4_Monitoring.py")
    m = _metrics(at)
    assert m["Total questions"] == "20" and m["Answered"] == "15"
    assert m["Abstentions"] == "3" and m["Errors"] == "2"
    assert m["p95 response"] == "19 ms"
    # Error rate 2/20 = 10% -> below 20% alert threshold -> no high-error alert yet
    assert not any("High error rate" in w.value for w in at.warning)

    # Push recent errors above 20% + failed sync -> rule-based warnings fire
    for i in range(5):
        db.log_query(f"err{i}", 5.0, 100.0, "error", 0, request_id=f"err-{i}")
    db.log_sync("MOCK_MCP", "failed", 0, 0, 1, "simulated failure")
    at = _run_page("pages/4_Monitoring.py")
    warns = "\n".join(w.value for w in at.warning)
    assert "High error rate" in warns
    assert "Last MCP synchronization failed" in warns


# ================= 7. Connection (pages/5_Connection.py) =================

def test_connection_status_discovery_and_secret_privacy(ui_env, monkeypatch):
    fake_secret = "AIzaFAKE_UI_CONNECTION_SECRET_555"
    at = _run_page("pages/5_Connection.py")
    txt = _all_text(at)
    assert "**Selected data source:** MOCK_MCP" in txt
    assert "**Gemini API key configured:** False" in txt
    assert "**Public demo mode:** False" in txt
    assert fake_secret not in txt

    # Mock MCP stdio discovery populated tool schemas table with real tool names
    assert len(at.dataframe) >= 1
    table_blob = " ".join(str(df.value.to_dict()) for df in at.dataframe)
    assert "list_meetings" in table_blob and "get_meeting" in table_blob

    # Manual discovery button enabled (non-public mode) and succeeds via real stdio MCP
    b = next(b for b in at.button if b.label == "Discover tools now")
    assert b.disabled is False
    b.click().run()
    assert not at.exception
    assert any("Discovered" in s.value for s in at.success)

    # With a Gemini API key configured (fake value), page shows boolean True only — never the key value.
    # llm.get_client is still patched to None -> 'Active Gemini client' honestly says 'none — local fallback active'.
    monkeypatch.setenv("GOOGLE_API_KEY", fake_secret)
    monkeypatch.setitem(CONFIG, "google_api_key", fake_secret)
    at2 = _run_page("pages/5_Connection.py")
    txt2 = _all_text(at2)
    assert "**Gemini API key configured:** True" in txt2
    assert fake_secret not in txt2
    assert "none — local fallback active" in txt2
