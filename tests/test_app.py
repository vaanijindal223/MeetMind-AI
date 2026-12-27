import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import pytest

def test_streamlit_app_starts():
    try:
        from streamlit.testing.v1 import AppTest
    except Exception:
        pytest.skip("Streamlit AppTest unavailable")
    at = AppTest.from_file(str(Path(__file__).resolve().parent.parent / "app.py"), default_timeout=120)
    at.run()
    assert not at.exception or all("GOOGLE" in str(e.value) for e in at.exception)

def test_missing_api_key_graceful():
    import llm
    assert llm.get_client() is None or isinstance(llm.local_embed("test"), list)
    embs, provider = llm.embed_texts(["hello world"])
    assert len(embs[0]) >= 100 and provider in ("gemini", "local")

def test_evaluation_data_shape():
    import json
    from pathlib import Path as P
    base = P(__file__).resolve().parent.parent / "data"
    meetings = json.loads((base / "sample_meetings.json").read_text(encoding="utf-8"))["meetings"]
    evals = json.loads((base / "evaluation_questions.json").read_text(encoding="utf-8"))
    assert len(meetings) >= 15 and len(evals) >= 20
    ids = {m["meeting_id"] for m in meetings}
    assert len(ids) == len(meetings)  # unique ids
    for e in evals:
        assert set(e["expected_meeting_ids"]) <= ids
