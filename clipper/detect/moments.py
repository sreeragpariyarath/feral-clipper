"""Moments found by watching the stream: pure helpers (no files, no network), easy to test.

The watch step cuts the stream into overlapping chunks and asks Gemini for the best moments in each. These
functions plan the chunks, read the model's answers, and turn them into one ranked list for the whole stream.

A moment is a dict: {start, end, score, event, reaction, hook, payoff, kind, standalone}; times are seconds
from the start of the stream.
"""
from __future__ import annotations

import re

CHUNK_S = 900            # 15 minutes per request: short enough to keep timestamps accurate
OVERLAP_S = 30           # chunks overlap, so a moment on a boundary is seen whole by one of them
MIN_LEN, MAX_LEN = 8.0, 45.0


def chunk_plan(duration: float, size: float = CHUNK_S, overlap: float = OVERLAP_S) -> list[tuple[float, float]]:
    """(start, end) of each chunk covering [0, duration]; the last chunk is never a tiny sliver."""
    if duration <= 0:
        return []
    out, start = [], 0.0
    while start < duration:
        end = min(duration, start + size)
        if duration - end < size * 0.25:          # fold a short tail into this chunk
            end = duration
        out.append((round(start, 2), round(end, 2)))
        if end >= duration:
            break
        start = end - overlap
    return out


def parse_time(value) -> float | None:
    """Seconds from 12.5, '12.5', '1:02' or '1:02:03'."""
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str):
        return None
    text = value.strip()
    if re.fullmatch(r"\d+(\.\d+)?", text):
        return float(text)
    m = re.fullmatch(r"(?:(\d+):)?(\d+):(\d+(?:\.\d+)?)", text)
    if not m:
        return None
    h, mi, s = m.groups()
    return int(h or 0) * 3600 + int(mi) * 60 + float(s)


def normalize(raw: list[dict], chunk_start: float, chunk_end: float) -> list[dict]:
    """Model answers (times relative to the chunk) -> clean moments (times in the stream). Bad rows are dropped."""
    out = []
    for r in raw or []:
        a, b = parse_time(r.get("start_s")), parse_time(r.get("end_s"))
        if a is None or b is None:
            continue
        start, end = chunk_start + max(0.0, a), chunk_start + max(0.0, b)
        end = min(end, chunk_end)
        if end - start < MIN_LEN or start >= chunk_end:
            continue
        if end - start > MAX_LEN:
            end = start + MAX_LEN
        out.append({
            "start": round(start, 2), "end": round(end, 2),
            "score": max(0.0, min(10.0, float(r.get("score") or 0))),
            "event": str(r.get("event") or "").strip(), "reaction": str(r.get("reaction") or "").strip(),
            "hook": str(r.get("hook") or "").strip(), "payoff": str(r.get("payoff") or "").strip(),
            "kind": str(r.get("kind") or "other").strip(), "standalone": bool(r.get("standalone", True)),
        })
    return out


def overlap_frac(a: dict, b: dict) -> float:
    """Shared time as a fraction of the shorter moment."""
    shared = min(a["end"], b["end"]) - max(a["start"], b["start"])
    short = min(a["end"] - a["start"], b["end"] - b["start"])
    return max(0.0, shared) / short if short > 0 else 0.0


def pick_top(moments: list[dict], n: int, min_overlap: float = 0.3) -> list[dict]:
    """Best n moments of the stream, best first; a moment overlapping a better one is dropped
    (the same moment can show up in two overlapping chunks)."""
    ranked = sorted((m for m in moments if m.get("standalone", True)), key=lambda m: (-m["score"], m["start"]))
    kept: list[dict] = []
    for m in ranked:
        if all(overlap_frac(m, k) < min_overlap for k in kept):
            kept.append(m)
        if len(kept) == n:
            break
    return kept


def snap_to_speech(start: float, end: float, words: list[dict], reach: float = 2.5,
                   gap: float = 0.35) -> tuple[float, float]:
    """Move the start back to the beginning of a sentence and the end forward to the end of one, so the clip
    never starts or stops in the middle of a word. Only moves by `reach` seconds; stays put when there is no
    pause close by. `words` are {'w','s','e'} in stream seconds."""
    if not words:
        return start, end
    new_start, new_end = start, end
    # a pause before a word = sentence start; take the closest such word at or before `start`, within reach
    for i, w in enumerate(words):
        if w["s"] > start + 0.01:
            break
        prev_end = words[i - 1]["e"] if i else -9.0
        if w["s"] - prev_end >= gap and start - w["s"] <= reach:
            new_start = w["s"] - 0.15
    # a pause after a word = sentence end; take the first such word at or after `end`, within reach
    for i, w in enumerate(words):
        if w["e"] < end - 0.01:
            continue
        nxt = words[i + 1]["s"] if i + 1 < len(words) else w["e"] + 9.0
        if nxt - w["e"] >= gap and w["e"] - end <= reach:
            new_end = w["e"] + 0.25
            break
        if w["e"] - end > reach:
            break
    return round(max(0.0, new_start), 2), round(max(new_start + MIN_LEN, new_end), 2)


def to_score_rows(moments: list[dict], first_no: int = 1001, lead: float = 6.0, tail: float = 6.0,
                  duration: float | None = None) -> list[dict]:
    """Rows in the shape the judge step reads (`no`, start/end of the cut window, peak, final, hook, visual).
    The cut window is the moment plus a little lead and tail, so the checker can move the start and end."""
    rows = []
    for i, m in enumerate(moments):
        start = max(0.0, m["start"] - lead)
        end = m["end"] + tail if duration is None else min(duration, m["end"] + tail)
        rows.append({
            "no": str(first_no + i), "start": round(start, 2), "end": round(end, 2),
            "peak": round((m["start"] + m["end"]) / 2, 2), "final": round(m["score"] / 10, 3),
            "hook": {"hook_line": m["hook"]}, "visual": {"seen": [{"at_s": 0, "kind": m["kind"], "what": m["event"]}]},
            "watch": m, "notes": [], "payoff": 1.0,
        })
    return rows
