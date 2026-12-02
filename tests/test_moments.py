"""Pure helpers of the Gemini watch step (clipper.detect.moments) and the reviewer-examples text."""
import pytest

from clipper.detect import moments as mo


def test_chunk_plan_covers_the_stream_with_overlap():
    plan = mo.chunk_plan(5861.7)
    assert plan[0][0] == 0 and plan[-1][1] == 5861.7
    for (a1, b1), (a2, b2) in zip(plan, plan[1:]):
        assert a2 == pytest.approx(b1 - mo.OVERLAP_S)              # each chunk starts inside the previous one
        assert b1 - a1 <= mo.CHUNK_S * 1.25
    assert mo.chunk_plan(0) == []
    assert mo.chunk_plan(600) == [(0.0, 600.0)]


def test_chunk_plan_folds_a_tiny_tail_into_the_last_chunk():
    plan = mo.chunk_plan(1000)                                     # 900 + a 100 s sliver
    assert plan == [(0.0, 1000.0)]


@pytest.mark.parametrize("value,expected", [(12.5, 12.5), ("12.5", 12.5), ("1:02", 62.0), ("1:02:03", 3723.0),
                                            ("x", None), (None, None)])
def test_parse_time(value, expected):
    assert mo.parse_time(value) == expected


def test_normalize_moves_times_into_stream_seconds_and_drops_bad_rows():
    raw = [{"start_s": 10, "end_s": 35, "score": 9, "hook": "Wow", "kind": "crash"},
           {"start_s": "0:50", "end_s": "0:53"},                   # shorter than 8 s
           {"start_s": "?", "end_s": 20},                          # unreadable time
           {"start_s": 20, "end_s": 120, "score": 5}]              # too long: cut to the maximum
    out = mo.normalize(raw, chunk_start=1000, chunk_end=1900)
    assert [(m["start"], m["end"]) for m in out] == [(1010.0, 1035.0), (1020.0, 1020.0 + mo.MAX_LEN)]
    assert out[0]["hook"] == "Wow" and out[0]["kind"] == "crash"


def test_pick_top_drops_the_duplicate_seen_by_two_chunks():
    a = {"start": 100, "end": 130, "score": 8, "standalone": True}
    dup = {"start": 102, "end": 131, "score": 7, "standalone": True}
    other = {"start": 400, "end": 425, "score": 6, "standalone": True}
    no = {"start": 700, "end": 730, "score": 9, "standalone": False}
    assert mo.pick_top([dup, other, a, no], 5) == [a, other]
    assert mo.pick_top([dup, other, a], 1) == [a]


def _words(*spec):
    return [{"w": "w", "s": s, "e": e} for s, e in spec]


def test_snap_to_speech_moves_to_sentence_edges():
    words = _words((9.0, 9.4), (9.5, 9.9), (10.0, 10.3), (10.4, 10.8), (11.9, 12.3), (12.4, 15.0), (15.1, 18.4),
                   (19.0, 19.4))
    start, end = mo.snap_to_speech(10.2, 18.0, words)
    assert start == pytest.approx(8.85)         # back to the first word after the earlier silence
    assert end == pytest.approx(18.65)          # forward to the end of the word before the next pause


def test_snap_to_speech_leaves_far_edges_alone():
    words = _words((0.0, 0.3), (0.4, 0.7), (0.8, 1.1))
    assert mo.snap_to_speech(50.0, 70.0, words) == (50.0, 70.0)
    assert mo.snap_to_speech(5.0, 20.0, []) == (5.0, 20.0)


def test_to_score_rows_adds_lead_and_tail_and_sequential_numbers():
    m = [{"start": 100, "end": 125, "score": 8, "hook": "H", "event": "E", "kind": "stunt"}]
    row = mo.to_score_rows(m, first_no=1001, lead=6, tail=6, duration=128)[0]
    assert (row["no"], row["start"], row["end"], row["final"]) == ("1001", 94.0, 128, 0.8)
    assert row["hook"]["hook_line"] == "H" and row["watch"] is m[0]
