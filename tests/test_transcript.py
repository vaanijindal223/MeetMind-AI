import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from utils import parse_transcript, segments_to_text, normalize_meeting, meeting_change_hash

def test_parse_timestamp_speaker_role():
    segs = parse_transcript("[12:30] Sarah Chen (Project Manager): The final deadline is December 30.\n[12:35] Rahul Sharma: Backend is ready.")
    assert segs[0]["timestamp"] == "12:30" and segs[0]["speaker"] == "Sarah Chen"
    assert segs[0]["role"] == "Project Manager" and segs[0]["end_timestamp"] == "12:35"
    assert segs[1]["speaker"] == "Rahul Sharma" and segs[1]["role"] == ""

def test_parse_plain_line_no_fabrication():
    segs = parse_transcript("just some spoken text without a speaker label")
    assert segs[0]["speaker"] == "" and segs[0]["timestamp"] == "" and segs[0]["text"].startswith("just some")

def test_roundtrip_segments_text():
    text = "[09:00] A B (Lead): hello world\n[09:05] C D: hi there"
    assert segments_to_text(parse_transcript(text)).count(":") >= 2

def test_normalize_structured_segments_preserved():
    raw = {"meeting_id": "X1", "title": "T", "date": "2026-01-01",
           "segments": [{"speaker": "Ada Lovelace", "role": "PM", "timestamp": "10:00", "text": "We ship Friday."}]}
    m = normalize_meeting(raw)
    assert m["segments"][0]["speaker"] == "Ada Lovelace" and m["segments"][0]["timestamp"] == "10:00"
    assert "Ada Lovelace (PM): We ship Friday." in m["transcript"]

def test_change_hash_detects_title_only_change():
    base = {"meeting_id": "X1", "title": "Alpha", "date": "2026-01-01", "transcript": "A: hi"}
    m1 = normalize_meeting(base)
    m2 = normalize_meeting({**base, "title": "Beta"})
    m3 = normalize_meeting({**base, "participants": ["Zoe"]})
    assert m1["content_hash"] != m2["content_hash"]
    assert m1["content_hash"] != m3["content_hash"]
    assert m1["content_hash"] == normalize_meeting(base)["content_hash"]
