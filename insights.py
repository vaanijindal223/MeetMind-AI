"""Dynamic insights builder — reads ONLY the SQLite database (active dataset).

No hardcoded meetings, dates, people or conflicts. When a source meeting has
no structured decisions/actions/risks (e.g. raw Kept transcripts), a labelled
keyword heuristic extracts candidate rows from segments WITH speaker/timestamp
evidence. Nothing is invented: missing owners/deadlines stay empty/Unknown.
"""
from __future__ import annotations
import re

_DECISION_RE = re.compile(r"\b(decided|confirmed|approved|selected|agreed|chosen|will use|deadline is|is set to)\b", re.I)
_PROPOSED_RE = re.compile(r"\b(propose[ds]?|suggest\w*|recommend\w*|tentative\w*|plan(ned)? for)\b", re.I)
_UNRESOLVED_RE = re.compile(r"\b(unresolved|undecided|still open|not (yet )?(decided|confirmed))\b", re.I)
_ACTION_RE = re.compile(r"\b(assigned to|will (fix|build|complete|write|deliver|prepare|create|set up|shut down|review|simplify|provision|rehearse|execute)|responsible for|owns?|to be done by)\b", re.I)
_RISK_RE = re.compile(r"\b(risk|may (cause|delay|exceed|fail)|could (cause|delay|fail)|overrun|backlog|threaten|incomplete|unresolved)\b", re.I)
_ASSIGNEE_RE = re.compile(r"\b(?:assigned to|responsible for|by)\s+([A-Z][a-z]+(?: [A-Z][a-z]+){0,2})")

def heuristic_insights(segments: list[dict]) -> dict:
    """Offline extraction from segments. Returns {decisions, action_items, risks}
    in the same row shapes the DB tables store."""
    decisions, actions, risks = [], [], []
    for s in segments or []:
        text = s.get("text", "")
        base = {"speaker": s.get("speaker", ""), "timestamp": s.get("timestamp", ""),
                "segment_id": s.get("segment_id", "")}
        if _UNRESOLVED_RE.search(text):
            decisions.append({**base, "text": text, "status": "Unresolved"})
        elif _DECISION_RE.search(text):
            decisions.append({**base, "text": text, "status": "Confirmed"})
        elif _PROPOSED_RE.search(text) and any(w in text.lower() for w in ("deploy", "deadline", "date", "host", "use", "plan")):
            decisions.append({**base, "text": text, "status": "Proposed"})
        if _ACTION_RE.search(text):
            m = _ASSIGNEE_RE.search(text)
            actions.append({**base, "task": text, "assignee": m.group(1) if m else (s.get("speaker", "") or "Unknown"),
                            "deadline": "", "status": "Unknown"})
        if _RISK_RE.search(text) and len(text) > 20:
            risks.append({**base, "text": text, "severity": "", "owner": "", "status": "Open"})
    return {"decisions": decisions, "action_items": actions, "risks": risks}

def enrich_meeting(m: dict) -> dict:
    """Fill structured fields heuristically when the source provided none."""
    if not (m.get("decisions") or m.get("action_items") or m.get("risks")):
        h = heuristic_insights(m.get("segments") or [])
        m = {**m, **h}
    return m

def _topic_words(text: str) -> set:
    from rag import _content_words
    return _content_words(text)

def _syn() -> bool:
    from config import is_public_demo
    return is_public_demo()

def build_decision_tracker(db) -> list[dict]:
    rows = db.list_decisions(synthetic_only=_syn())
    for r in rows:
        tw = _topic_words(r.get("text", ""))
        prev = [x for x in rows if x["date"] < r["date"] and len(tw & _topic_words(x.get("text", ""))) >= 2]
        r["previous_related"] = [{"text": p["text"], "status": p["status"], "date": p["date"],
                                  "meeting_title": p["meeting_title"]} for p in prev]
    return rows

def build_action_items(db) -> list[dict]:
    return db.list_action_items(synthetic_only=_syn())

def build_risks(db) -> list[dict]:
    return db.list_risks(synthetic_only=_syn())

def detect_conflicts(db) -> list[dict]:
    """Pairs of decisions on the same topic (shared content words) whose status
    or wording evolved over time. Resolution is claimed ONLY with evidence
    (supersede/replace/revise language or an explicit Superseded status)."""
    rows = build_decision_tracker(db)
    conflicts = []
    for i in range(len(rows)):
        for j in range(i + 1, len(rows)):
            a, b = rows[i], rows[j]  # rows are date-ordered: a earlier, b later
            if a["date"] == b["date"] and a["meeting_id"] == b["meeting_id"]:
                continue
            if len(_topic_words(a["text"]) & _topic_words(b["text"])) < 2:
                continue
            if (a["text"].strip().lower() == b["text"].strip().lower() and a["status"] == b["status"]):
                continue
            later_text = b["text"].lower()
            resolved = (a["status"] == "Superseded" or b["status"] == "Revised"
                        or any(w in later_text for w in ("supersed", "replac", "revis", "instead of", "moved from", "changes?")))
            conflicts.append({
                "topic_overlap": sorted(_topic_words(a["text"]) & _topic_words(b["text"])),
                "earlier": {"text": a["text"], "status": a["status"], "date": a["date"],
                            "meeting_title": a["meeting_title"], "meeting_id": a["meeting_id"],
                            "speaker": a.get("speaker", ""), "timestamp": a.get("timestamp", "")},
                "later": {"text": b["text"], "status": b["status"], "date": b["date"],
                          "meeting_title": b["meeting_title"], "meeting_id": b["meeting_id"],
                          "speaker": b.get("speaker", ""), "timestamp": b.get("timestamp", "")},
                "resolution": "Resolved by supersession (evidence in later statement)" if resolved else "Unresolved / needs review",
            })
    # dedupe near-identical pairs
    seen, out = set(), []
    for c in conflicts:
        k = (c["earlier"]["text"][:40], c["later"]["text"][:40])
        if k not in seen:
            seen.add(k); out.append(c)
    return out

def meeting_metrics(db) -> dict:
    meetings = db.list_meetings(synthetic_only=_syn())
    by_month: dict[str, int] = {}
    for m in meetings:
        key = (m.get("date") or "unknown")[:7]
        by_month[key] = by_month.get(key, 0) + 1
    return {
        "total_meetings": len(meetings),
        "indexed_meetings": sum(1 for m in meetings if m.get("indexing_status") == "indexed"),
        "decisions": len(db.list_decisions(synthetic_only=_syn())),
        "action_items": len(db.list_action_items(synthetic_only=_syn())),
        "risks": len(db.list_risks(synthetic_only=_syn())),
        "meetings_by_month": dict(sorted(by_month.items())),
    }

def summarize_meeting(meeting: dict, db=None) -> dict:
    """Structured summary from stored records. Uses Gemini only in llm.summarize
    path (page-level); this offline version never invents fields."""
    return {
        "discussion_points": meeting.get("summary") or "No stored summary — see transcript segments.",
        "decisions": meeting.get("decisions") or [],
        "action_items": meeting.get("action_items") or [],
        "risks": meeting.get("risks") or [],
        "open_questions": [d for d in (meeting.get("decisions") or [])
                           if str(d.get("status", "")).lower() in ("unresolved", "proposed")],
        "provider": "stored-records (offline)",
    }

SUMMARY_CACHE_VERSION = "summary-prompt-v2"

def summary_cache_key(meeting: dict) -> str:
    """Content-addressed cache key for generated meeting summaries. Includes the
    prompt version so a prompt fix invalidates stale cached output (e.g. an old
    raw JSON envelope)."""
    import json
    from utils import content_hash
    payload = (SUMMARY_CACHE_VERSION + "|" + str(meeting.get("transcript", ""))
               + str(meeting.get("content_hash", ""))
               + json.dumps([meeting.get("decisions"), meeting.get("action_items"),
                             meeting.get("risks")], sort_keys=True))
    return content_hash(payload)
