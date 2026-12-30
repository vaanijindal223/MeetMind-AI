import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import pytest

def _run(page):
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(Path(__file__).resolve().parent.parent / page), default_timeout=180)
    at.run()
    return at

@pytest.mark.parametrize("page", ["app.py", "pages/0_Overview.py", "pages/1_Meetings.py",
                                  "pages/2_Insights.py", "pages/3_Evaluation.py",
                                  "pages/4_Monitoring.py", "pages/5_Connection.py"])
def test_every_page_opens(page):
    at = _run(page)
    assert not at.exception, f"{page}: {[str(e.value)[:200] for e in at.exception]}"

def test_chat_page_has_suggested_questions():
    at = _run("app.py")
    labels = [b.label for b in at.button]
    assert any("final deployment deadline" in (b or "") for b in labels)
