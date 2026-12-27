"""Scoreboard reader: decoding and score-change logic (no video needed)."""
import json
from pathlib import Path

import numpy as np

from shuttleai import scoreboard_reader as sr
from shuttleai.teaser import apply_user_finals, points_from_reader

CACHE = Path(__file__).resolve().parents[2] / "eval" / "cache" / "tn-u11-bd-sf-2026.readings.json"


def R(t, *cols):
    """reading with columns given as (a, b) tuples; last column is current"""
    d = {i: c for i, c in enumerate(cols)}
    return (t, len(cols) - 1, cols[-1][0], cols[-1][1], d)


def test_live_points_and_hidden_jump():
    rd = [R(0, (0, 0)), R(4, (0, 0)), R(5, (1, 0)), R(8, (1, 0)), R(9, (1, 1)), (10, None), (40, None), R(41, (3, 1))]
    pts, finals, cov = sr.to_points(rd)
    assert [(p["winner"], p["t"], p["flags"]) for p in pts] == [
        ("T", 5, []), ("O", 9, []), ("T", None, ["hidden"]), ("T", None, ["hidden"])]
    assert finals == {1: {"T": 3, "O": 1}}
    assert cov["first_seen"]["score"] == {"T": 0, "O": 0}


def test_operator_correction_reassigns_last_point():
    rd = [R(9, (1, 2)), R(10, (1, 3)), R(13, (1, 3)), R(14, (2, 2))]  # point given to wrong side, then fixed
    pts, _, _ = sr.to_points(rd)
    assert len(pts) == 1
    assert pts[0]["winner"] == "T" and pts[0]["score_after"] == {"T": 2, "O": 2} and "correction" in pts[0]["flags"]


def test_new_game_column_and_frozen_final():
    rd = [R(0, (14, 12)), (5, None), R(60, (15, 12), (0, 0)), R(70, (15, 12), (0, 1))]
    pts, finals, _ = sr.to_points(rd)
    assert finals == {1: {"T": 15, "O": 12}, 2: {"T": 0, "O": 1}}
    g1 = [p for p in pts if p["game"] == 1]
    assert g1[-1]["flags"] == ["hidden"] and g1[-1]["winner"] == "T"


def test_reset_style_overlay_starts_next_game():
    rd = [R(4, (20, 18)), R(5, (21, 18)), R(60, (0, 0)), R(64, (0, 0)), R(65, (1, 0))]
    pts, finals, _ = sr.to_points(rd)
    assert finals[2] == {"T": 1, "O": 0}
    assert [p["game"] for p in pts] == [1, 2]


def test_viterbi_refuses_impossible_jumps():
    # glyph 0 looks like "5", glyph 1 is ambiguous between 6 and 8, glyph 2 is "7"
    S = np.full((3, 10), 0.2, np.float32)
    S[0, 5] = 0.95
    S[1, 6], S[1, 8] = 0.80, 0.85  # wrong digit scores higher on its own
    S[2, 7] = 0.95
    obs = [[0]] * 5 + [[1]] * 5 + [[2]] * 5
    assert sr._viterbi(obs, S) == [5] * 5 + [6] * 5 + [7] * 5


def test_user_final_fills_hidden_last_point():
    raw = [{"game": 3, "winner": "O", "score_after": {"T": 15, "O": 16}, "t": 1754, "flags": []}]
    pts = points_from_reader(raw)
    notes = apply_user_finals(pts, {3: {"T": 15, "O": 17}})
    assert pts[-1].score_after == {"T": 15, "O": 17} and pts[-1].flags == ["hidden"] and pts[-1].t is None
    assert "not shown" in notes[0]
    assert "below" in apply_user_finals(pts, {3: {"T": 14, "O": 17}})[0]  # never deletes points


def test_u11_cached_readings_rebuild_the_match():
    c = json.loads(CACHE.read_text())
    rd = [r if r[1] is None else (r[0], r[1], r[2], r[3], {int(k): tuple(v) for k, v in r[4].items()})
          for r in c["readings"]]
    pts, finals, cov = sr.to_points(rd)
    assert finals == {1: {"T": 15, "O": 12}, 2: {"T": 6, "O": 15}, 3: {"T": 15, "O": 16}}
    assert len(pts) == 77  # 15-17 is never on the overlay in this video
    assert cov["first_seen"]["score"] == {"T": 1, "O": 1}
    assert sum("correction" in p["flags"] for p in pts) == 1
