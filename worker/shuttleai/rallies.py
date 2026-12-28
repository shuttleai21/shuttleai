"""F4 rallies and hits.

Rallies are anchored on the scoreboard: point k's new score becomes visible at t_k, a few
seconds after its rally ended. The rally is the last stretch of shuttle activity between the
previous point and t_k. Vision alone would confuse warm-up hits, shuttle pick-ups and replays.

Hits: within a rally, the shuttle's image path turns sharply (a racket contact) next to a
player. The hitter is the on-court player whose box (extended above the head for overheads)
is nearest. Consecutive hits must alternate sides of the net; a same-side pair keeps the
better-supported one. Shot types are coarse and carry Low/Medium confidence.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

NET_Y = 6.70


@dataclass
class Hit:
    t: float
    frame: int
    xy: tuple
    hitter: int | None            # track id
    side: str | None              # 'far' | 'near' (court half of the hitter)
    hitter_court: tuple | None    # hitter feet, court metres
    above_head: bool = False
    kind: str | None = None
    conf: str = "Low"


@dataclass
class Rally:
    id: int
    game: int
    point_idx: int
    winner: str
    t_start: float | None
    t_end: float | None
    hits: list = field(default_factory=list)
    landing: tuple | None = None  # court metres where the shuttle came to rest
    excluded: str | None = None
    conf: str = "Low"
    point: dict | None = None     # the scoreboard point this rally decided


def active_segments(vis: np.ndarray, fps: float, t0: float, max_gap_s=0.7, min_len_s=0.8):
    """Stretches where the shuttle is seen, bridging short gaps (blur, occlusion)."""
    segs, start, last = [], None, None
    gap = int(max_gap_s * fps)
    for i, v in enumerate(vis):
        if v:
            if start is None:
                start = i
            elif i - last > gap:
                segs.append((start, last)); start = i
            last = i
    if start is not None:
        segs.append((start, last))
    return [(t0 + a / fps, t0 + b / fps, a, b) for a, b in segs if (b - a) / fps >= min_len_s]


def segment_rallies(points: list[dict], shuttle_vis: np.ndarray, fps: float, t0: float, view_ok=None) -> list[Rally]:
    """points: scoreboard points in order (dicts with game, winner, t, flags). Returns rallies
    for points with a visible score change inside the analysed span."""
    segs = active_segments(shuttle_vis, fps, t0)
    t_end_span = t0 + len(shuttle_vis) / fps
    rallies, prev_t = [], t0
    for k, p in enumerate(points):
        t = p.get("t")
        if t is None:
            continue
        if t < t0 or t > t_end_span + 8:
            prev_t = t
            continue
        lo, hi = prev_t, t - 0.3
        cand = [s for s in segs if s[1] > lo and s[0] < hi]
        r = Rally(id=len(rallies) + 1, game=p["game"], point_idx=k, winner=p["winner"], t_start=None, t_end=None, point=p)
        if not cand:
            r.excluded = "shuttle not tracked for this rally"
        else:
            # the rally is the longest active stretch; ties go to the later one (closer to the score change)
            s = max(cand, key=lambda s: (min(s[1], hi) - max(s[0], lo), s[1]))
            r.t_start, r.t_end = max(s[0], lo), min(s[1], hi)
            dur = r.t_end - r.t_start
            r.conf = "High" if dur >= 2.0 else "Medium" if dur >= 1.0 else "Low"
        if view_ok is not None and r.t_start is not None and not view_ok(r.t_start, r.t_end):
            r.excluded = "camera view changed (advert or cut-away) during this rally"
        rallies.append(r)
        prev_t = t
    return rallies


def detect_hits(xy: np.ndarray, fps: float, t0: float, a: int, b: int, min_turn_deg=40, min_sep_s=0.35):
    """Racket contacts inside frames a..b, from the image path.

    A turn alone is not a hit: at the top of a lift the path also turns (up -> down) while
    slowing. A contact either sends a falling/flat shuttle upward (image vy: + -> -), or
    reverses/turns it with a speed jump (smash, drive, block). Apexes are rejected."""
    seg = xy[a:b + 1]
    ok = ~np.isnan(seg[:, 0])
    if ok.sum() < 6:
        return []
    idx = np.nonzero(ok)[0]
    p = seg[idx]
    ps = np.array([p[max(0, i - 1):i + 2].mean(0) for i in range(len(p))])
    cand = []
    for j in range(2, len(ps) - 2):
        dt1 = (idx[j] - idx[j - 2]) / fps
        dt2 = (idx[j + 2] - idx[j]) / fps
        if dt1 <= 0 or dt2 <= 0 or dt1 > 0.25 or dt2 > 0.25:
            continue
        v1, v2 = (ps[j] - ps[j - 2]) / dt1, (ps[j + 2] - ps[j]) / dt2
        n1, n2 = np.linalg.norm(v1), np.linalg.norm(v2)
        if n1 < 60 or n2 < 60:            # px/s: shuttle (nearly) at rest
            continue
        ang = np.degrees(np.arccos(np.clip(v1 @ v2 / (n1 * n2), -1, 1)))
        if ang < min_turn_deg:
            continue
        down_to_up = v1[1] > 0 and v2[1] < -0.2 * n2
        up_to_down_apex = v1[1] < 0 and v2[1] > 0 and n2 <= 1.3 * n1
        speed_jump = n2 >= 1.4 * n1
        if (down_to_up or speed_jump) and not up_to_down_apex:
            cand.append((a + int(idx[j]), ang + (60 if down_to_up else 0)))
    out = []
    for f, sc in cand:  # one hit per 0.35 s: keep the strongest turn
        if out and (f - out[-1][0]) / fps < min_sep_s:
            if sc > out[-1][1]:
                out[-1] = (f, sc)
        else:
            out.append((f, sc))
    return [f for f, _ in out]


def _contact_dist(sx, sy, box) -> float:
    """Distance from the shuttle to where this player can reach (racket arm + overhead), in
    units of the player's height. 0 = inside the reach zone."""
    x1, y1, x2, y2 = box[:4]
    h = max(y2 - y1, 1.0)
    ex1, ex2, ey1, ey2 = x1 - 0.35 * h, x2 + 0.35 * h, y1 - 0.6 * h, y1 + 0.75 * h
    dx = max(ex1 - sx, 0, sx - ex2)
    dy = max(ey1 - sy, 0, sy - ey2)
    return float(np.hypot(dx, dy) / h)


def attribute(hits_f: list[int], xy: np.ndarray, fps: float, t0: float, players_at, drop_cost=2.5) -> list[Hit]:
    """Choose which candidates are hits and which side hit them, jointly: consecutive hits must
    alternate sides of the net. Each candidate scores how well a far / near player could have
    reached it; dynamic programming picks the alternating subset with the best total, dropping
    candidates (apexes, bounces, occlusion artefacts) at a fixed cost."""
    cands = []
    for f in hits_f:
        t = t0 + f / fps
        sx, sy = xy[f]
        best = {"far": (None, 9.0), "near": (None, 9.0)}
        for tid, box, cxy in players_at(t):
            side = "far" if cxy[1] < NET_Y else "near"
            d = _contact_dist(sx, sy, box)
            if d < best[side][1]:
                best[side] = ((tid, box, cxy), d)
        cands.append((f, t, (sx, sy), best))
    # DP over candidates: state = side of the last kept hit
    INF = 1e18
    score = {"none": 0.0, "far": -INF, "near": -INF}
    back = []
    for f, t, s_xy, best in cands:
        new, bk = {}, {}
        for side in ("none", "far", "near"):          # drop this candidate
            new[side], bk[side] = score[side] - drop_cost, (side, False)
        for side in ("far", "near"):                  # keep it as a `side` hit
            fit = 1.5 - 4.0 * best[side][1] if best[side][0] else -INF
            prev = max((k for k in ("none", "far", "near") if k != side), key=lambda k: score[k])
            v = score[prev] + fit
            if v > new[side]:
                new[side], bk[side] = v, (prev, True)
        back.append(bk)
        score = new
    side = max(score, key=score.get)
    keep = []
    for i in range(len(cands) - 1, -1, -1):
        prev, kept = back[i][side]
        if kept:
            keep.append((i, side))
        side = prev
    keep.reverse()
    out = []
    for i, side in keep:
        f, t, (sx, sy), best = cands[i]
        (tid, box, cxy), d = best[side]
        out.append(Hit(t=t, frame=f, xy=(sx, sy), hitter=tid, side=side, hitter_court=tuple(cxy),
                       above_head=sy < box[1], conf="Medium" if d == 0 else "Low"))
    return out


def classify(hits: list[Hit]) -> None:
    """Coarse shot type from where it was hit, how high, and how fast it reached the other side."""
    for i, h in enumerate(hits):
        nxt = hits[i + 1] if i + 1 < len(hits) else None
        dist_net = abs(h.hitter_court[1] - NET_Y) if h.hitter_court else None
        flight = (nxt.t - h.t) if nxt else None
        if i == 0:
            h.kind = "serve"
        elif dist_net is not None and dist_net < 2.0 and (flight is None or flight > 0.5):
            h.kind = "net"
        elif h.above_head and flight is not None and flight < 0.6:
            h.kind = "smash"
        elif h.above_head:
            h.kind = "overhead"
        elif flight is not None and flight < 0.6:
            h.kind = "drive"
        elif flight is not None and flight > 1.0:
            h.kind = "lift"
        else:
            h.kind = "other"


def landing_point(xy: np.ndarray, fps: float, a: int, b: int, fit, floor_poly_ok=None) -> tuple | None:
    """Where the shuttle came to rest, or None. Only a shuttle lying still on the floor maps
    through the court homography (an airborne one would land metres off), so require:
    >= 0.3 s of near-stillness after the last movement, and a position on or just around the
    court. Anything less returns None: no dot is better than a wrong dot."""
    seg = xy[a:b + 1]
    ok = np.nonzero(~np.isnan(seg[:, 0]))[0]
    need = max(4, int(0.3 * fps))
    if len(ok) < need + 2:
        return None
    tail = seg[ok[-need:]]
    if (ok[-1] - ok[-need]) > 1.6 * need:                  # the still points must be (nearly) consecutive
        return None
    if np.linalg.norm(tail.max(0) - tail.min(0)) > 8:      # px: still means still
        return None
    if floor_poly_ok is not None and not floor_poly_ok(tail[-1]):
        return None
    x, y = fit.to_court([tail.mean(0)])[0]
    if not (-0.6 <= x <= 6.7 and -0.6 <= y <= 14.0):       # on the court or its immediate surround
        return None
    return float(x), float(y)
