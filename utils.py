"""Shared helpers: hashing, normalisation, logging."""
from __future__ import annotations
import hashlib, json, logging, re
from datetime import datetime

def setup_logging(level="INFO"):
    logging.basicConfig(level=getattr(logging, level.upper(), logging.INFO),
                        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s")
    return logging.getLogger("meetmind")

def content_hash(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:16]

def stable_chunk_id(meeting_id: str, idx: int, text: str) -> str:
    return f"{meeting_id}::chunk-{idx:04d}::{content_hash(text)}"

def normalize_meeting(raw: dict, source_mode: str = "mock") -> dict | None:
    """Normalise any meeting dict (mock or real) to one shape. Returns None if invalid."""
    if not isinstance(raw, dict):
        return None
    mid = str(raw.get("meeting_id") or raw.get("id") or "").strip()
    if not mid:
        return None
    transcript = raw.get("transcript") or raw.get("transcript_text") or ""
    if isinstance(transcript, list):  # list of {speaker, timestamp, text}
        parts = []
        for seg in transcript:
            if isinstance(seg, dict):
                spk = seg.get("speaker", "Unknown")
                ts = seg.get("timestamp", "")
                txt = seg.get("text", "")
                parts.append(f"[{ts}] {spk}: {txt}" if ts else f"{spk}: {txt}")
            else:
                parts.append(str(seg))
        transcript = "\n".join(parts)
    summary = raw.get("summary") or ""
    participants = raw.get("participants") or []
    if isinstance(participants, str):
        participants = [p.strip() for p in participants.split(",") if p.strip()]
    date = str(raw.get("date") or raw.get("meeting_date") or "")
    return {
        "meeting_id": mid,
        "title": str(raw.get("title") or raw.get("meeting_title") or "Untitled Meeting"),
        "date": date,
        "participants": participants,
        "project": str(raw.get("project") or raw.get("project_name") or "MeetMind Demo Project"),
        "summary": summary,
        "transcript": transcript,
        "decisions": raw.get("decisions") or [],
        "action_items": raw.get("action_items") or [],
        "deadlines": raw.get("deadlines") or [],
        "risks": raw.get("risks") or [],
        "source_url": raw.get("source_url") or "",
        "source_mode": raw.get("source_mode") or source_mode,
        "content_hash": content_hash(transcript + summary + str(date)),
    }

def parse_date(s: str):
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%d %B %Y", "%B %d, %Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(str(s)[:10] if fmt == "%Y-%m-%d" else str(s), fmt)
        except Exception:
            continue
    return None

def date_in_range(date_str: str, start=None, end=None) -> bool:
    d = parse_date(date_str)
    if d is None:
        return True  # unknown dates don't get filtered out
    if start and d < parse_date(str(start)):
        return False
    if end and d > parse_date(str(end)):
        return False
    return True

def word_count(text: str) -> int:
    return len(re.findall(r"\S+", text or ""))

def limit_question(q: str, max_chars: int = 2000) -> str:
    return (q or "").strip()[:max_chars]
