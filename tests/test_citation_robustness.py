"""Step 6 citation robustness suite (11 scenarios).

Deterministic checks of make_citations and validate_citations — no network or
LLM calls. Every atomic check is recorded in a ledger that is written on module
teardown to data/citation_test_results.json with exact numerator/denominator.

Metrics:
- speaker_accuracy: primary/moment speaker emitted by make_citations equals the
  ground-truth segment speaker ("" when the segment has no speaker).
- timestamp_accuracy: primary/moment timestamp emitted by make_citations equals
  the ground-truth segment timestamp ("" -> display 'Timestamp unavailable',
  never borrowing chunk start_timestamp when segment metadata exists).
- valid_citation_acceptance: genuinely supported claims/abstentions accepted.
- invalid_citation_rejection: fabricated/misattributed/uncited claims rejected.
- segment_integrity: hard-split long-segment slices and _tail exclusions.

Note on validate_citations `context`: passing the retrieved `context` chunks
cross-checks source meeting_ids and rebuilds moments/structured facts from real
chunks, so a caller cannot smuggle fabricated moments into `sources`. The live
answer pipeline (generate_answer) always passes context.
"""
import copy, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import pytest

from rag import (
    VectorStore, chunk_segments, index_meetings, make_citations, validate_citations,
    _segment_line, _sentences_of, NO_ANSWER, SAFE_REFUSAL,
)

BASE = Path(__file__).resolve().parent.parent
METRICS = (
    "speaker_accuracy", "timestamp_accuracy", "valid_citation_acceptance",
    "invalid_citation_rejection", "segment_integrity",
)
_LEDGER: dict = {"rows": []}


@pytest.fixture(scope="module", autouse=True)
def _write_citation_report():
    _LEDGER["rows"].clear()
    yield
    def pack(pairs):
        den = len(pairs)
        num = sum(1 for ok in pairs if ok)
        return {
            "numerator": num, "denominator": den,
            "accuracy": round(num / den, 6) if den else None,
            "percent": round(100.0 * num / den, 2) if den else None,
        }
    scenarios = {}
    for sc in sorted({r["scenario"] for r in _LEDGER["rows"]}):
        scenarios[sc] = {m: pack([r["ok"] for r in _LEDGER["rows"] if r["scenario"] == sc and r["metric"] == m])
                         for m in METRICS if any(r["scenario"] == sc and r["metric"] == m for r in _LEDGER["rows"])}
    report = {
        "generated_by": "pytest tests/test_citation_robustness.py",
        "mode": "deterministic local citation checks (no Gemini/network calls)",
        "context_cross_check": "validate_citations(..., context=ctx) cross-checks caller sources against ground-truth chunks",
        "metrics": {m: pack([r["ok"] for r in _LEDGER["rows"] if r["metric"] == m]) for m in METRICS},
        "total_checks": len(_LEDGER["rows"]),
        "total_passed": sum(1 for r in _LEDGER["rows"] if r["ok"]),
        "scenarios": scenarios,
    }
    out_path = BASE / "data" / "citation_test_results.json"
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")


def _check(metric: str, scenario: str, ok: bool, detail: str = ""):
    ok = bool(ok)
    _LEDGER["rows"].append({"metric": metric, "scenario": scenario, "ok": ok, "detail": detail[:160]})
    assert ok, f"[{scenario} / {metric}] {detail}"


def _seg(i, spk, role, ts, text):
    return {"segment_id": f"seg-{i:04d}", "speaker": spk, "role": role,
            "timestamp": ts, "end_timestamp": "", "text": text}


def _chunk(meeting_id, title, date, segs, start_ts=None, structured=None):
    sts = [s["timestamp"] for s in segs if s.get("timestamp")]
    md = {
        "meeting_id": meeting_id, "title": title, "date": date, "project": "Fictional",
        "source_url": "", "source_mode": "mock",
        "start_timestamp": start_ts if start_ts is not None else (sts[0] if sts else ""),
        "end_timestamp": sts[-1] if sts else "",
        "participants": ", ".join(sorted({s["speaker"] for s in segs if s["speaker"]})),
        "speakers": ", ".join(sorted({s["speaker"] for s in segs if s["speaker"]})),
        "segments_json": json.dumps(segs, ensure_ascii=False),
        "structured_json": json.dumps(structured or [], ensure_ascii=False),
        "structured_text": " ".join(r.get("label", "") for r in (structured or [])),
    }
    return {"text": " ".join(_segment_line(s) for s in segs), "metadata": md}


def _both(answer, cites, ctx):
    """Validate with ground-truth context AND in sources-only mode; return pair of bools."""
    return validate_citations(answer, cites, context=ctx), validate_citations(answer, cites)


# 1. Multiple speakers (including two speakers at the exact same timestamp)
def test_sc01_multiple_speakers():
    sc = "multiple_speakers"
    s0 = _seg(0, "Elena Marsh", "CFO", "09:00", "The contingency reserve is two million dollars.")
    s1 = _seg(1, "Marcus Webb", "CTO", "09:00", "The database migration window is four hours.")
    ctx = [_chunk("MA01", "Budget Review", "2026-03-02", [s0, s1])]
    c0 = make_citations(ctx, [1], moment_map={1: [s0]})
    c1 = make_citations(ctx, [1], moment_map={1: [s1]})
    cboth = make_citations(ctx, [1], moment_map={1: [s0, s1]})
    _check("speaker_accuracy", sc, c0[0]["speaker"] == "Elena Marsh", str(c0[0]["speaker"]))
    _check("speaker_accuracy", sc, c1[0]["speaker"] == "Marcus Webb", str(c1[0]["speaker"]))
    _check("timestamp_accuracy", sc, c0[0]["timestamp"] == "09:00" and c1[0]["timestamp"] == "09:00")

    a0 = "[09:00] Elena Marsh (CFO): The contingency reserve is two million dollars. [1]"
    a1 = "[09:00] Marcus Webb (CTO): The database migration window is four hours. [1]"
    _check("valid_citation_acceptance", sc, validate_citations(a0, c0, context=ctx))
    _check("valid_citation_acceptance", sc, validate_citations(a1, c1, context=ctx))
    comb_ans = ("[09:00] Elena Marsh (CFO): The contingency reserve is two million dollars. "
                "[09:00] Marcus Webb (CTO): The database migration window is four hours. [1]")
    both_ok = validate_citations(comb_ans, cboth, context=ctx)  # both lines, single [1]
    _check("valid_citation_acceptance", sc, both_ok)

    bad1 = "[09:00] Elena Marsh (CFO): The database migration window is four hours. [1]"
    bad2 = "[09:00] Marcus Webb (CTO): The contingency reserve is two million dollars. [1]"
    for bad in (bad1, bad2):
        with_ctx, without_ctx = _both(bad, c0, ctx)
        _check("invalid_citation_rejection", sc, not with_ctx, f"context accepted: {bad}")
        _check("invalid_citation_rejection", sc, not without_ctx, f"no-context accepted: {bad}")


# 2. Multiple timestamps in one chunk
def test_sc02_multiple_timestamps_in_chunk():
    sc = "multiple_timestamps_in_chunk"
    s0 = _seg(0, "Helen Brooks", "QA Manager", "08:15", "Regression testing covers 320 cases.")
    s1 = _seg(1, "Ivan Petrov", "Release Lead", "10:45", "The release candidate build is tagged rc-seven.")
    s2 = _seg(2, "Helen Brooks", "QA Manager", "14:20", "Smoke tests passed on the staging cluster.")
    ctx = [_chunk("MB02", "Release Planning", "2026-03-03", [s0, s1, s2])]
    for seg, spk, ts, body in (
        (s0, "Helen Brooks", "08:15", "Regression testing covers 320 cases."),
        (s1, "Ivan Petrov", "10:45", "The release candidate build is tagged rc-seven."),
        (s2, "Helen Brooks", "14:20", "Smoke tests passed on the staging cluster."),
    ):
        cites = make_citations(ctx, [1], moment_map={1: [seg]})
        _check("speaker_accuracy", sc, cites[0]["speaker"] == spk)
        _check("timestamp_accuracy", sc, cites[0]["timestamp"] == ts)
        ok_w, ok_wo = _both(f"[{ts}] {spk}: {body} [1]", cites, ctx)
        _check("valid_citation_acceptance", sc, ok_w)
        _check("valid_citation_acceptance", sc, ok_wo)

    cites = make_citations(ctx, [1], moment_map={1: [s0, s1, s2]})
    for bad in (
        "[12:00] Helen Brooks (QA Manager): Regression testing covers 320 cases. [1]",
        "[08:15] Helen Brooks (QA Manager): The release candidate build is tagged rc-seven. [1]",
        "[10:45] Helen Brooks (QA Manager): The release candidate build is tagged rc-seven. [1]",
        "At 23:59 Helen Brooks confirmed smoke tests passed on the staging cluster. [1]",
    ):
        with_ctx, without_ctx = _both(bad, cites, ctx)
        _check("invalid_citation_rejection", sc, not with_ctx, f"context accepted: {bad}")
        _check("invalid_citation_rejection", sc, not without_ctx, f"no-context accepted: {bad}")


# 3. Similar speaker names (same first name, different surnames)
def test_sc03_similar_speaker_names():
    sc = "similar_speaker_names"
    s0 = _seg(0, "Clara Lind", "Researcher", "11:00", "Interview recruitment reached forty participants.")
    s1 = _seg(1, "Clara Lindgren", "Engineer", "11:10", "Cache invalidation takes ninety milliseconds.")
    ctx = [_chunk("MC03", "Design Review", "2026-03-04", [s0, s1])]
    for seg, spk, ts, body in (
        (s0, "Clara Lind", "11:00", "Interview recruitment reached forty participants."),
        (s1, "Clara Lindgren", "11:10", "Cache invalidation takes ninety milliseconds."),
    ):
        cites = make_citations(ctx, [1], moment_map={1: [seg]})
        _check("speaker_accuracy", sc, cites[0]["speaker"] == spk)
        _check("timestamp_accuracy", sc, cites[0]["timestamp"] == ts)
        ok_w, ok_wo = _both(f"[{ts}] {spk} ({seg['role']}): {body} [1]", cites, ctx)
        _check("valid_citation_acceptance", sc, ok_w)
        _check("valid_citation_acceptance", sc, ok_wo)

    cites = make_citations(ctx, [1], moment_map={1: [s0, s1]})
    for bad in (
        "[11:00] Clara Lindgren (Engineer): Interview recruitment reached forty participants. [1]",
        "[11:10] Clara Lind (Researcher): Cache invalidation takes ninety milliseconds. [1]",
    ):
        with_ctx, without_ctx = _both(bad, cites, ctx)
        _check("invalid_citation_rejection", sc, not with_ctx)
        _check("invalid_citation_rejection", sc, not without_ctx)


# 4. Missing timestamps (never borrow chunk start_timestamp when segments_json exists)
def test_sc04_missing_timestamps():
    sc = "missing_timestamps"
    s0 = _seg(0, "Owen Tate", "Facilitator", "", "Parking validation codes are on the reception desk.")
    s1 = _seg(1, "Priya Nair", "Operations", "14:05", "Shuttles leave from the north entrance.")
    ctx = [_chunk("MD04", "Offsite Notes", "2026-03-05", [s0, s1], start_ts="14:00")]
    c0 = make_citations(ctx, [1], moment_map={1: [s0]})
    _check("speaker_accuracy", sc, c0[0]["speaker"] == "Owen Tate")
    _check("timestamp_accuracy", sc, c0[0]["timestamp"] == "" and c0[0]["start_timestamp"] == ""
           and c0[0]["timestamp_display"] == "Timestamp unavailable", str(c0[0]))
    c1 = make_citations(ctx, [1], question="shuttles north entrance")
    _check("timestamp_accuracy", sc, c1[0]["timestamp"] == "14:05" and c1[0]["speaker"] == "Priya Nair")

    ok_line = "Owen Tate (Facilitator): Parking validation codes are on the reception desk. [1]"
    ok_w, ok_wo = _both(ok_line, c0, ctx)
    _check("valid_citation_acceptance", sc, ok_w)
    _check("valid_citation_acceptance", sc, ok_wo)

    for bad in (
        "[14:00] Owen Tate (Facilitator): Parking validation codes are on the reception desk. [1]",
        "At 14:00 Owen Tate explained parking validation codes on the reception desk. [1]",
    ):
        with_ctx, without_ctx = _both(bad, c0, ctx)
        _check("invalid_citation_rejection", sc, not with_ctx)
        _check("invalid_citation_rejection", sc, not without_ctx)


# 5. Missing speakers
def test_sc05_missing_speakers():
    sc = "missing_speakers"
    s0 = _seg(0, "", "", "15:10", "Background noise and an unlabeled remark about catering.")
    s1 = _seg(1, "Tomasz Nowak", "Chef", "15:15", "The lunch menu includes a vegan soup option.")
    ctx = [_chunk("ME05", "Ambient Capture", "2026-03-06", [s0, s1])]
    c0 = make_citations(ctx, [1], moment_map={1: [s0]})
    _check("speaker_accuracy", sc, c0[0]["speaker"] == "")
    _check("timestamp_accuracy", sc, c0[0]["timestamp"] == "15:10")
    c1 = make_citations(ctx, [1], moment_map={1: [s1]})
    _check("speaker_accuracy", sc, c1[0]["speaker"] == "Tomasz Nowak")

    ok_line = "Background noise and an unlabeled remark about catering. [1]"
    ok_w, ok_wo = _both(ok_line, c0, ctx)
    _check("valid_citation_acceptance", sc, ok_w)
    _check("valid_citation_acceptance", sc, ok_wo)

    for bad in (
        "[15:10] Oliver Reed (Caterer): Background noise and an unlabeled remark about catering. [1]",
        "Oliver Reed (Caterer): Background noise and an unlabeled remark about catering. [1]",
    ):
        with_ctx, without_ctx = _both(bad, c0, ctx)
        _check("invalid_citation_rejection", sc, not with_ctx)
        _check("invalid_citation_rejection", sc, not without_ctx)


# 6. Multiple meetings (same speaker, same timestamp, different meetings)
def test_sc06_multiple_meetings():
    sc = "multiple_meetings"
    s0 = _seg(0, "Leila Haddad", "PM", "10:00", "The alpha rollout uses a ring-fenced sandbox.")
    s1 = _seg(0, "Leila Haddad", "PM", "10:00", "The beta rollout uses direct customer migration.")
    c_a = _chunk("M_ALPHA", "Alpha Kickoff", "2026-03-07", [s0])
    c_b = _chunk("M_BETA", "Beta Kickoff", "2026-03-09", [s1])
    ctx = [c_a, c_b]
    cites = make_citations(ctx, [1, 2], moment_map={1: [s0], 2: [s1]})
    _check("speaker_accuracy", sc, cites[0]["speaker"] == "Leila Haddad" and cites[0]["meeting_id"] == "M_ALPHA")
    _check("speaker_accuracy", sc, cites[1]["speaker"] == "Leila Haddad" and cites[1]["meeting_id"] == "M_BETA")
    _check("timestamp_accuracy", sc, cites[0]["timestamp"] == "10:00" and cites[1]["timestamp"] == "10:00")

    a_line = "[10:00] Leila Haddad (PM): The alpha rollout uses a ring-fenced sandbox."
    b_line = "[10:00] Leila Haddad (PM): The beta rollout uses direct customer migration."
    for ans in (a_line + " [1]", b_line + " [2]", a_line + " [1] " + b_line + " [2]"):
        ok_w, ok_wo = _both(ans, cites, ctx)
        _check("valid_citation_acceptance", sc, ok_w, ans)
        _check("valid_citation_acceptance", sc, ok_wo, ans)

    for bad in (
        a_line + " [2]",                       # correct statement -> wrong meeting citation
        b_line + " [1]",
        "The alpha rollout uses a ring-fenced sandbox. [2]",
        "The beta rollout uses direct customer migration. [1]",
    ):
        with_ctx, without_ctx = _both(bad, cites, ctx)
        _check("invalid_citation_rejection", sc, not with_ctx, bad)
        _check("invalid_citation_rejection", sc, not without_ctx, bad)


# 7. Long segments (700-word single segment hard-split with chunk_size=200, overlap=40)
def test_sc07_long_segments(tmp_path):
    sc = "long_segments"
    full_text = " ".join(f"checkpoint batch {i} review evidence" for i in range(140))  # 700 words
    assert len(full_text.split()) == 700
    seg = {"segment_id": "seg-long-0", "speaker": "Daria Kwan", "role": "Auditor",
           "timestamp": "09:30", "end_timestamp": "10:00", "text": full_text}
    raw_chunks = chunk_segments([seg], chunk_size=200, overlap=40)
    pieces = [s for c in raw_chunks for s in c["segments"] if not s.get("_tail")]
    tails = [s for c in raw_chunks for s in c["segments"] if s.get("_tail")]
    _check("segment_integrity", sc, len(raw_chunks) >= 4 and len(pieces) >= 4)
    full_words = full_text.split()
    step = 200 - 40
    for k, p in enumerate(pieces):
        pw = p["text"].split()
        _check("segment_integrity", sc, len(pw) <= 200 and pw == full_words[k * step: k * step + len(pw)], f"piece {k}")
    _check("segment_integrity", sc, pieces[-1]["text"].split()[-1] == full_words[-1], "last piece must reach end")
    _check("speaker_accuracy", sc, all(p["speaker"] == "Daria Kwan" and p["role"] == "Auditor" for p in pieces))
    _check("timestamp_accuracy", sc, all(p["timestamp"] == "09:30" and p["end_timestamp"] == "10:00" for p in pieces))
    _check("segment_integrity", sc, all(p["segment_id"] == "seg-long-0" for p in pieces))
    _check("segment_integrity", sc, all(t["timestamp"] == "" and t["speaker"] == "" for t in tails))

    # Index through the real pipeline and verify indexed segments_json excludes _tail
    from utils import normalize_meeting
    m = normalize_meeting({"meeting_id": "MLONG", "title": "Long Audit Review", "date": "2026-03-10",
                           "participants": ["Daria Kwan"], "project": "Fictional", "summary": "Audit.",
                           "segments": [seg]})
    store = VectorStore(str(tmp_path / "chroma"))
    index_meetings([m], store=store)
    docs = [d for d in store.all_docs() if d["metadata"].get("meeting_id") == "MLONG"]
    ctx = docs
    from config import CONFIG as _CFG
    csize, cov = int(_CFG["chunk_size"]), int(_CFG["chunk_overlap"])
    seg_lists = [json.loads(d["metadata"]["segments_json"]) for d in docs]
    flat_indexed = [s for sl in seg_lists for s in sl]
    cstep = csize - cov
    for k, s in enumerate(flat_indexed):
        sw = s["text"].split()
        _check("segment_integrity", sc, len(sw) <= csize and sw == full_words[k * cstep: k * cstep + len(sw)],
               f"indexed piece {k} mismatch")
    _check("segment_integrity", sc, flat_indexed[-1]["text"].split()[-1] == full_words[-1])
    _check("timestamp_accuracy", sc, all(s["timestamp"] == "09:30" for sl in seg_lists for s in sl))
    _check("speaker_accuracy", sc, all(s["speaker"] == "Daria Kwan" for sl in seg_lists for s in sl))

    first_seg = seg_lists[0][0]
    s_first = _sentences_of(first_seg["text"])[0]
    good_ans = f"{_segment_line({**first_seg, 'text': s_first})} [1]"
    cites = make_citations(ctx, [1], moment_map={1: [{**first_seg, "text": s_first}]})
    _check("valid_citation_acceptance", sc, validate_citations(good_ans, cites, context=ctx))
    bad_ans = f"{_segment_line({**first_seg, 'text': s_first})} All vendor evidence was fabricated yesterday [1]"
    # fabricated trailing sentence attached to the cited block
    bad_ans2 = f"{_segment_line({**first_seg, 'text': s_first})} [1] The entire audit collapsed in Mayfair."
    _check("invalid_citation_rejection", sc, not validate_citations(bad_ans2, cites, context=ctx))
    _check("invalid_citation_rejection", sc, not validate_citations("Audit verdict [99].", cites, context=ctx))


# 8. Incorrect citation IDs
def test_sc08_incorrect_ids():
    sc = "incorrect_ids"
    s0 = _seg(0, "Yusuf Ali", "Archivist", "12:00", "The archive retention window is seven years.")
    ctx = [_chunk("M_ID", "ID Check", "2026-03-11", [s0])]
    cites = make_citations(ctx, [1])
    _check("speaker_accuracy", sc, cites[0]["speaker"] == "Yusuf Ali")
    _check("timestamp_accuracy", sc, cites[0]["timestamp"] == "12:00")
    _check("valid_citation_acceptance", sc, validate_citations("The archive retention window is seven years. [1]", cites, context=ctx))
    _check("valid_citation_acceptance", sc, validate_citations(NO_ANSWER, []))
    _check("valid_citation_acceptance", sc, validate_citations(SAFE_REFUSAL, []))

    for bad in (
        "The archive retention window is seven years. [99]",
        "The archive retention window is seven years. [0]",
        "The archive retention window is seven years. [-1]",
        "The archive retention window is seven years. [abc]",
        "The archive retention window is seven years.",
        "The archive retention window is seven years. [1] [99]",
        "Seven years. [2]",
    ):
        with_ctx, without_ctx = _both(bad, cites, ctx)
        _check("invalid_citation_rejection", sc, not with_ctx, bad)
        _check("invalid_citation_rejection", sc, not without_ctx, bad)
    _check("invalid_citation_rejection", sc,
           not validate_citations("The archive retention window is seven years. [1]", [{"id": 99, "excerpt": s0["text"]}] ))


# 9. Correct meeting, wrong statement
def test_sc09_correct_meeting_wrong_statement():
    sc = "correct_meeting_wrong_statement"
    s0 = _seg(0, "Bianca Costa", "Engineer", "13:00", "The search index uses BM25 lexical scoring.")
    s1 = _seg(1, "Bianca Costa", "Engineer", "13:10", "The cache eviction policy is least recently used.")
    ctx = [_chunk("M_STM", "Architecture Sync", "2026-03-12", [s0, s1])]
    cites = make_citations(ctx, [1], moment_map={1: [s0, s1]})
    _check("speaker_accuracy", sc, cites[0]["speaker"] == "Bianca Costa")
    _check("timestamp_accuracy", sc, cites[0]["timestamp"] == "13:00")

    for good in (
        "[13:00] Bianca Costa (Engineer): The search index uses BM25 lexical scoring. [1]",
        "[13:10] Bianca Costa (Engineer): The cache eviction policy is least recently used. [1]",
        "Bianca Costa confirmed BM25 lexical scoring for the search index [1].",
    ):
        ok_w, ok_wo = _both(good, cites, ctx)
        _check("valid_citation_acceptance", sc, ok_w, good)
        _check("valid_citation_acceptance", sc, ok_wo, good)

    for bad in (
        "[13:00] Bianca Costa: The database uses vertical sharding across regions. [1]",
        # true sentence hiding a false sentence before the same citation marker:
        "[13:00] Bianca Costa: The search index uses BM25 lexical scoring. [13:10] Bianca Costa: The cache eviction policy uses random replacement. [1]",
        # trailing uncited factual claim after a cited one:
        "The search index uses BM25 lexical scoring. [1] The search index was decommissioned last Tuesday.",
        "The search index uses PostgreSQL full text search. [1]",
    ):
        with_ctx, without_ctx = _both(bad, cites, ctx)
        _check("invalid_citation_rejection", sc, not with_ctx, bad)
        _check("invalid_citation_rejection", sc, not without_ctx, bad)


# 10. Correct statement, wrong timestamp
def test_sc10_correct_statement_wrong_timestamp():
    sc = "correct_statement_wrong_timestamp"
    s0 = _seg(0, "Farah Qureshi", "SRE", "08:15", "Backup verification completed without errors.")
    s1 = _seg(1, "Farah Qureshi", "SRE", "10:45", "Disk encryption rollout reached all laptops.")
    ctx = [_chunk("M_TS", "Ops Handover", "2026-03-13", [s0, s1])]
    cites = make_citations(ctx, [1], moment_map={1: [s0, s1]})
    _check("speaker_accuracy", sc, cites[0]["speaker"] == "Farah Qureshi")
    _check("timestamp_accuracy", sc, cites[0]["timestamp"] == "08:15")

    for good in (
        "[08:15] Farah Qureshi (SRE): Backup verification completed without errors. [1]",
        "[10:45] Farah Qureshi (SRE): Disk encryption rollout reached all laptops. [1]",
    ):
        ok_w, ok_wo = _both(good, cites, ctx)
        _check("valid_citation_acceptance", sc, ok_w)
        _check("valid_citation_acceptance", sc, ok_wo)

    for bad in (
        "[10:45] Farah Qureshi: Backup verification completed without errors. [1]",
        "[08:15] Farah Qureshi: Disk encryption rollout reached all laptops. [1]",
        "At 09:30 backup verification completed without errors [1].",
        "[11:00] Farah Qureshi: Backup verification completed without errors. [1]",
    ):
        with_ctx, without_ctx = _both(bad, cites, ctx)
        _check("invalid_citation_rejection", sc, not with_ctx, bad)
        _check("invalid_citation_rejection", sc, not without_ctx, bad)


# 11. Fabricated evidence (invented quotes/metrics, and spoofed caller-supplied source objects)
def test_sc11_fabricated_evidence():
    sc = "fabricated_evidence"
    s0 = _seg(0, "Noah Berg", "Finance Lead", "16:00", "Operating expenses stayed within the approved budget.")
    rec = {"kind": "decision", "text": "Annual budget ceiling is fixed", "task": "Annual budget ceiling is fixed",
           "assignee": "", "label": "Decision (Confirmed): Annual budget ceiling is fixed",
           "moment": {"speaker": "Noah Berg", "timestamp": "16:00", "text": s0["text"]}}
    ctx = [_chunk("M_FAB", "Finance Review", "2026-03-14", [s0], structured=[rec])]
    cites = make_citations(ctx, [1], moment_map={1: [s0]}, extra_support={1: [rec["label"]]})
    _check("speaker_accuracy", sc, cites[0]["speaker"] == "Noah Berg")
    _check("timestamp_accuracy", sc, cites[0]["timestamp"] == "16:00")

    for good in (
        "Operating expenses stayed within the approved budget [1].",
        "Decision (Confirmed): Annual budget ceiling is fixed [1].",
        "[16:00] Noah Berg (Finance Lead): Operating expenses stayed within the approved budget. [1]",
    ):
        ok_w, ok_wo = _both(good, cites, ctx)
        _check("valid_citation_acceptance", sc, ok_w, good)
        _check("valid_citation_acceptance", sc, ok_wo, good)

    for bad in (
        "Operating expenses increased by 47 percent and 12 people resigned. [1]",
        "[16:00] Noah Berg: We lost the merger deal yesterday. [1]",
        "Annual budget ceiling was raised to 90 million euros [1].",
    ):
        with_ctx, without_ctx = _both(bad, cites, ctx)
        _check("invalid_citation_rejection", sc, not with_ctx, bad)
        _check("invalid_citation_rejection", sc, not without_ctx, bad)

    # Spoofed caller-supplied moments/excerpts/structured_facts MUST be ignored
    # whenever ground-truth `context` is provided (the pipeline's mode).
    fake_cites = copy.deepcopy(cites)
    fake_cites[0]["excerpt"] = "Merger approved for ten billion dollars"
    fake_cites[0]["structured_facts"] = ["Decision (Confirmed): Merger approved for ten billion dollars"]
    fake_cites[0]["moments"] = [{"speaker": "Noah Berg", "role": "Finance Lead", "timestamp": "16:00",
                                "text": "Merger approved for ten billion dollars"}]
    spoof_ans = "Merger approved for ten billion dollars. [1]"
    _check("invalid_citation_rejection", sc,
           not validate_citations(spoof_ans, fake_cites, context=ctx),
           "spoofed source moments must not validate against real context")

    wrong_meeting_cite = copy.deepcopy(cites)
    wrong_meeting_cite[0]["meeting_id"] = "M_DIFFERENT"
    _check("invalid_citation_rejection", sc,
           not validate_citations("Operating expenses stayed within the approved budget [1].",
                                  wrong_meeting_cite, context=ctx))
