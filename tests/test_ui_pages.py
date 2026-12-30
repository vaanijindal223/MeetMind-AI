"""Page-open smoke tests for all 7 pages (isolated tmp DB + tmp Chroma store).

Uses the fictional sample dataset seeded into tmp paths so tests never touch
the developer's real data/meetmind.db or data/chroma/ and behave identically
on a fresh CI checkout where no local database exists yet.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import pytest

BASE = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def seeded_ui_env(tmp_path_factory):
    import streamlit as st
    import llm
    import rag
    from config import CONFIG
    from database import Database
    from utils import normalize_meeting

    tmp = tmp_path_factory.mktemp("ui_pages_smoke")
    db_path = tmp / "meetmind.db"
    chroma_path = tmp / "chroma"

    prev = {
        "database_path": CONFIG["database_path"],
        "chroma_path": CONFIG["chroma_path"],
        "mcp_mode": CONFIG["mcp_mode"],
        "google_api_key": CONFIG.get("google_api_key", ""),
        "_store": rag._store,
        "_probe_sig": getattr(rag, "_probe_sig", None),
        "get_client": llm.get_client,
        "_client": llm._client,
    }
    import os
    prev_env = {k: os.environ.get(k) for k in ("DATABASE_PATH", "CHROMA_PATH", "MCP_MODE", "PUBLIC_DEMO", "GOOGLE_API_KEY")}

    db = Database(str(db_path))
    raw = json.loads((BASE / "data" / "sample_meetings.json").read_text(encoding="utf-8"))
    items = raw.get("meetings", raw) if isinstance(raw, dict) else raw
    meetings = [normalize_meeting(m, "mock_mcp") for m in items]
    for m in meetings:
        db.upsert_meeting(m, _status="indexed")

    llm.get_client = lambda: None
    llm._client = None
    rag._probe_sig = None
    store = rag.VectorStore(str(chroma_path))
    rag.index_meetings(db.list_meetings(), store=store)
    rag._store = store

    CONFIG["database_path"] = str(db_path)
    CONFIG["chroma_path"] = str(chroma_path)
    CONFIG["mcp_mode"] = "mock"
    CONFIG["google_api_key"] = ""
    os.environ["DATABASE_PATH"] = db_path.as_posix()
    os.environ["CHROMA_PATH"] = chroma_path.as_posix()
    os.environ["MCP_MODE"] = "mock"
    os.environ["PUBLIC_DEMO"] = "false"
    os.environ.pop("GOOGLE_API_KEY", None)
    st.cache_resource.clear()

    yield {"db_path": db_path, "chroma_path": chroma_path, "count": len(meetings)}

    st.cache_resource.clear()
    for k, v in prev_env.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    CONFIG["database_path"] = prev["database_path"]
    CONFIG["chroma_path"] = prev["chroma_path"]
    CONFIG["mcp_mode"] = prev["mcp_mode"]
    CONFIG["google_api_key"] = prev["google_api_key"]
    llm.get_client = prev["get_client"]
    llm._client = prev["_client"]
    rag._store = prev["_store"]
    rag._probe_sig = prev["_probe_sig"]


def _run(page):
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(BASE / page), default_timeout=180)
    at.run()
    return at


@pytest.mark.parametrize("page", ["app.py", "pages/0_Overview.py", "pages/1_Meetings.py",
                                  "pages/2_Insights.py", "pages/3_Evaluation.py",
                                  "pages/4_Monitoring.py", "pages/5_Connection.py"])
def test_every_page_opens(seeded_ui_env, page):
    at = _run(page)
    assert not at.exception, f"{page}: {[str(e.value)[:200] for e in at.exception]}"


def test_chat_page_has_suggested_questions(seeded_ui_env):
    at = _run("app.py")
    labels = [b.label for b in at.button]
    assert any("final deployment deadline" in (b or "") for b in labels)
