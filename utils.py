"""Shared helpers: hashing, transcript-segment parsing, normalisation, logging."""
from __future__ import annotations
import hashlib, logging, math, re, threading, time
from collections import deque
from datetime import datetime

def setup_logging(level="INFO"):
    logging.basicConfig(level=getattr(logging, level.upper(), logging.INFO),
                        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s")
    return logging.getLogger("meetmind")

def content_hash(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:16]

def stable_chunk_id(meeting_id: str, idx: int, text: str) -> str:
    return f"{meeting_id}::chunk-{idx:04d}::{content_hash(text)[:8]}"

# ---------- transcript segment parsing ----------
# Line formats supported:
#   [12:30] Sarah Chen (Project Manager): The deadline is confirmed...
#   Sarah Chen (Project Manager): The deadline is confirmed...
#   Sarah Chen: The deadline is confirmed...
_SEG_RE = re.compile(
    r"^\s*(?:\[(?P<ts>\d{1,2}:\d{2}(?::\d{2})?)\]\s*)?"
    r"(?P<speaker>[A-Z][A-Za-z .'-]{1,60}?)\s*(?:\((?P<role>[^)]+)\))?\s*:\s*(?P<text>.+)$"
)

def parse_transcript(text: str) -> list[dict]:
    """Parse plain-text transcript into structured segments. Unmatched lines become
    segments with speaker='' and timestamp='' (never fabricated)."""
    segments: list[dict] = []
    if not text:
        return segments
    for raw in str(text).splitlines():
        line = raw.strip()
        if not line:
            continue
        m = _SEG_RE.match(line)
        if m and m.group("text").strip():
            segments.append({
                "speaker": m.group("speaker").strip(),
                "role": (m.group("role") or "").strip(),
                "timestamp": (m.group("ts") or "").strip(),
                "text": m.group("text").strip(),
            })
        else:
            segments.append({"speaker": "", "role": "", "timestamp": "", "text": line})
    # end times: next segment's timestamp within the same meeting (only if both parse as clock times)
    for i, seg in enumerate(segments):
        seg["segment_id"] = f"seg-{i:04d}"
        nxt = segments[i + 1]["timestamp"] if i + 1 < len(segments) else ""
        seg["end_timestamp"] = nxt if (seg["timestamp"] and nxt) else ""
    return segments

def segments_to_text(segments: list[dict]) -> str:
    lines = []
    for s in segments:
        head = f"[{s['timestamp']}] " if s.get("timestamp") else ""
        spk = s.get("speaker", "")
        role = f" ({s['role']})" if s.get("role") else ""
        lines.append(f"{head}{spk}{role}: {s['text']}" if spk else f"{head}{s['text']}")
    return "\n".join(lines)

def meeting_change_hash(m: dict, segments: list[dict]) -> str:
    """Hash over transcript AND metadata so title/participant-only edits are detected."""
    payload = "|".join([
        str(m.get("title", "")), str(m.get("date", "")), str(m.get("project", "")),
        ",".join(m.get("participants") or []), str(m.get("source_url", "")),
        str(m.get("summary", "")), segments_to_text(segments),
    ])
    return content_hash(payload)

def normalize_meeting(raw: dict, source_mode: str = "mock") -> dict | None:
    """Normalise any meeting dict (mock MCP / real Kept / JSON) to one canonical shape.

    Returns dict with structured `segments` preserved. Returns None if no meeting_id."""
    if not isinstance(raw, dict):
        return None
    mid = str(raw.get("meeting_id") or raw.get("id") or "").strip()
    if not mid:
        return None
    # structured segments (preferred) or plain text or list-of-segments
    segments: list[dict] = []
    raw_segments = raw.get("segments")
    transcript = raw.get("transcript") or raw.get("transcript_text") or ""
    if isinstance(raw_segments, list) and raw_segments:
        for seg in raw_segments:
            if isinstance(seg, dict):
                segments.append({
                    "speaker": str(seg.get("speaker", "")).strip(),
                    "role": str(seg.get("role", "")).strip(),
                    "timestamp": str(seg.get("timestamp") or seg.get("start_time") or "").strip(),
                    "end_timestamp": str(seg.get("end_timestamp") or seg.get("end_time") or "").strip(),
                    "text": str(seg.get("text", "")).strip(),
                })
        segments = [s for s in segments if s["text"]]
        for i, s in enumerate(segments):
            s["segment_id"] = s.get("segment_id") or f"seg-{i:04d}"
    elif isinstance(transcript, list):
        segs = []
        for seg in transcript:
            if isinstance(seg, dict):
                segs.append({
                    "speaker": str(seg.get("speaker", "")).strip(),
                    "role": str(seg.get("role", "")).strip(),
                    "timestamp": str(seg.get("timestamp") or "").strip(),
                    "end_timestamp": str(seg.get("end_timestamp") or "").strip(),
                    "text": str(seg.get("text", "")).strip(),
                })
            else:
                segs.append({"speaker": "", "role": "", "timestamp": "", "end_timestamp": "", "text": str(seg)})
        segments = parse_transcript(segments_to_text([dict(s, segment_id=f"seg-{i:04d}") for i, s in enumerate(segs)])) if segs else []
        # parse_transcript re-derives segment text from lines; keep simple structured copy instead:
        segments = [s for s in segs if s["text"]]
        for i, s in enumerate(segments):
            s["segment_id"] = f"seg-{i:04d}"
            if not s["end_timestamp"] and i + 1 < len(segments):
                s["end_timestamp"] = segments[i + 1]["timestamp"] if s["timestamp"] else ""
    else:
        segments = parse_transcript(str(transcript))
    participants = raw.get("participants") or []
    if isinstance(participants, str):
        participants = [p.strip() for p in participants.split(",") if p.strip()]
    m = {
        "meeting_id": mid,
        "title": str(raw.get("title") or raw.get("meeting_title") or "Untitled Meeting"),
        "date": str(raw.get("date") or raw.get("meeting_date") or ""),
        "participants": participants,
        "project": str(raw.get("project") or raw.get("project_name") or "MeetMind Demo Project"),
        "summary": str(raw.get("summary") or ""),
        "transcript": segments_to_text(segments),
        "segments": segments,
        "decisions": raw.get("decisions") or [],
        "action_items": raw.get("action_items") or [],
        "deadlines": raw.get("deadlines") or [],
        "risks": raw.get("risks") or [],
        "source_url": str(raw.get("source_url") or ""),
        "source_mode": raw.get("source_mode") or source_mode,
    }
    m["content_hash"] = meeting_change_hash(m, segments)
    return m

def parse_date(s: str):
    s = str(s or "")
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%d %B %Y", "%B %d, %Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(s[:10] if fmt == "%Y-%m-%d" else s, fmt)
        except Exception:
            continue
    return None

def date_in_range(date_str: str, start=None, end=None) -> bool:
    d = parse_date(date_str)
    if d is None:
        return True
    if start and d < parse_date(str(start)):
        return False
    if end and d > parse_date(str(end)):
        return False
    return True

def limit_question(q: str, max_chars: int = 2000) -> str:
    return (q or "").strip()[:max_chars]

# ---------- in-process rate limiting for Gemini-consuming UI actions ----------
# Sliding-window limits protect the shared Gemini quota from public chat / summary
# abuse. They apply per browser session AND app-wide (single Streamlit Cloud process;
# not a distributed limiter). Denied attempts are not recorded, so retrying never
# extends a lockout. Offline extractive mode does not call these limits because it
# spends no API quota.
RATE_LIMIT_RULES = {
    "chat": {"window_sec": 60.0, "per_session": 12, "global": 30},
    "summary": {"window_sec": 60.0, "per_session": 3, "global": 12},
}
_rate_lock = threading.Lock()
_rate_events: dict[str, deque[float]] = {}


def reset_rate_limits() -> None:
    """Clear all in-memory rate-limit buckets (tests / explicit admin reset)."""
    with _rate_lock:
        _rate_events.clear()


def check_rate_limit(scope: str, session_key: str, now: float | None = None) -> tuple[bool, int]:
    """Atomically check and record one Gemini-capable action.

    Returns ``(allowed, retry_after_seconds)``. Checks the per-session and global
    sliding windows for ``scope``; a request is allowed only if both have room.
    """
    rule = RATE_LIMIT_RULES[scope]
    window = float(rule["window_sec"])
    per_session = int(rule["per_session"])
    global_limit = int(rule["global"])
    ts = time.monotonic() if now is None else float(now)
    cutoff = ts - window
    sess_bucket = f"{scope}:session:{session_key or 'anonymous'}"
    glob_bucket = f"{scope}:global"
    with _rate_lock:
        # Prune stale buckets so a stream of fresh session ids cannot grow memory.
        for key in list(_rate_events):
            q = _rate_events[key]
            while q and q[0] <= cutoff:
                q.popleft()
            if not q:
                del _rate_events[key]
        sess_q = _rate_events.setdefault(sess_bucket, deque())
        glob_q = _rate_events.setdefault(glob_bucket, deque())
        waits = []
        if len(sess_q) >= per_session:
            waits.append(window - (ts - sess_q[0]))
        if len(glob_q) >= global_limit:
            waits.append(window - (ts - glob_q[0]))
        if waits:
            return False, max(1, math.ceil(max(waits)))
        sess_q.append(ts)
        glob_q.append(ts)
        return True, 0
