import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from rag import chunk_text, chunk_segments

def test_hard_bound_900_words():
    chunks = chunk_text("word " * 900, chunk_size=400, overlap=60)
    assert len(chunks) >= 2
    assert all(len(c.split()) <= 400 for c in chunks), [len(c.split()) for c in chunks]

def test_hard_bound_long_speaker_segment():
    text = "[10:00] A B: " + ("alpha beta gamma delta " * 300)
    chunks = chunk_text(text, chunk_size=400, overlap=60)
    assert all(len(c.split()) <= 405 for c in chunks)

def test_speaker_turns_preserved_in_chunks():
    text = "\n".join(f"[{i:02d}:00] Speaker {i}: sentence number {i} about topic {i}." for i in range(1, 40))
    chunks = chunk_text(text, chunk_size=100, overlap=20)
    joined = " ".join(chunks)
    assert "Speaker 1" in joined and "Speaker 39" in joined
    assert all(len(c.split()) <= 100 for c in chunks)

def test_chunk_segments_metadata():
    from utils import parse_transcript
    segs = parse_transcript("[09:00] A B (PM): first point here\n[09:05] C D: second point here")
    chunks = chunk_segments(segs, chunk_size=400, overlap=60)
    assert chunks[0]["speakers"] == ["A B", "C D"]
    assert chunks[0]["start_timestamp"] == "09:00"

def test_empty_and_short():
    assert chunk_text("") == []
    assert len(chunk_text("hello world")) == 1
