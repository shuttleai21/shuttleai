"""Rally windows, hit detection and attribution on synthetic data."""
import numpy as np

from shuttleai import rallies as R
from shuttleai.analytics import full as A
from shuttleai.full_report import rally_windows


def zigzag(fps=30, hits=6, flight=0.8, gap_before=1.0):
    """Shuttle path bouncing between a far hitter (y=300) and a near hitter (y=600)."""
    pts = [(np.nan, np.nan)] * int(gap_before * fps)
    for k in range(hits):
        n = int(flight * fps)
        y0, y1 = (300, 600) if k % 2 == 0 else (600, 300)
        for i in range(n):
            s = i / n
            pts.append((640 + 40 * np.sin(3 * s), y0 + (y1 - y0) * s - 120 * np.sin(np.pi * s)))
    return np.array(pts, float)


def test_active_segments_bridge_short_gaps():
    vis = np.array([1] * 30 + [0] * 10 + [1] * 30 + [0] * 60 + [1] * 15, bool)
    segs = R.active_segments(vis, 30, 100.0)
    assert len(segs) == 1 and abs(segs[0][0] - 100.0) < 1e-6 and abs(segs[0][1] - (100 + 69 / 30)) < 1e-6


def test_rally_window_is_last_long_activity_before_score_change():
    fps, t0 = 30, 0.0
    vis = np.zeros(30 * 40, bool)
    vis[30 * 2:30 * 4] = True       # warm-up knock, 2 s
    vis[30 * 10:30 * 22] = True     # the rally, 12 s
    vis[30 * 30:30 * 31] = True     # shuttle picked up after the point
    pts = [{"game": 1, "winner": "T", "t": 26.0, "flags": []}]
    rs = R.segment_rallies(pts, vis, fps, t0)
    assert len(rs) == 1 and abs(rs[0].t_start - 10) < 0.1 and abs(rs[0].t_end - (22 - 1 / 30)) < 0.1 and rs[0].conf == "High"


def test_hits_found_at_turns_and_alternate_sides():
    xy = zigzag()
    f = R.detect_hits(xy, 30, 0.0, 0, len(xy) - 1)
    assert 4 <= len(f) <= 6
    boxes = {"far": (1, np.array([600, 280, 680, 420, 1.0]), np.array([3.0, 3.0])),
             "near": (2, np.array([600, 480, 680, 700, 1.0]), np.array([3.0, 10.0]))}
    hits = R.attribute(f, xy, 30, 0.0, lambda t: list(boxes.values()))
    sides = [h.side for h in hits]
    assert all(a != b for a, b in zip(sides, sides[1:]))


def test_windows_merge_and_skip_hidden():
    pts = [{"t": 50.0}, {"t": 70.0}, {"t": None}, {"t": 200.0}]
    w = rally_windows(pts, 300.0)
    assert w[0] == (10.0, 71.0) and w[1] == (160.0, 201.0)


def test_zone_is_from_players_own_view():
    assert A.zone((0.3, 12.5)) == "rear_left"       # near side, left as they face the net
    assert A.zone((0.3, 0.9)) == "rear_right"       # far side: their left is our right
    assert A.zone((3.0, 6.0)) == "front_centre"
