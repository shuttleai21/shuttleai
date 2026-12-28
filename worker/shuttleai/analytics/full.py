"""F5 full-report analytics: tracks + rallies + hits -> contract sections 7-15.

Everything here is counting and geometry on detected events; wording is templated. A number
only appears if the events behind it were detected; sections without enough evidence are None
(hidden in the report), never filled with guesses.
"""
from __future__ import annotations

from collections import Counter, defaultdict

import numpy as np

from ..court import L, NET_Y, W_D

MIN_RALLIES = 6  # below this, per-rally patterns are not reported


# ---------------- identity: tracks -> T1/T2/O1/O2 ----------------

def player_ids(tracks, teams: dict[int, str]) -> tuple[dict[int, str], str]:
    """Two slots per team. A track takes a slot that is free when it starts (no overlap in
    time); among free slots, the one whose last track ended nearest in time and place. A
    third simultaneous track for a team is a duplicate detection and gets no player id.
    Partners in identical shirts can still swap between rallies: confidence says so."""
    slots = {k: [None, None] for k in ("T", "O")}       # (end_t, end_pos) of the slot's last track
    out, close_calls = {}, 0
    for tr in sorted(tracks, key=lambda t: t.dets[0].t):
        team = teams.get(tr.id)
        if team is None:
            continue
        t0, p0 = tr.dets[0].t, tr.dets[0].court
        free = [i for i, s in enumerate(slots[team]) if s is None or s[0] < t0]
        if not free:
            continue  # both partners already tracked right now: duplicate
        if len(free) == 2 and all(s is not None for s in slots[team]):
            d = [np.linalg.norm(slots[team][i][1] - p0) + 2.0 * (t0 - slots[team][i][0]) for i in free]
            i = free[int(np.argmin(d))]
            close_calls += abs(d[0] - d[1]) < 1.5
        else:
            i = free[0]
        slots[team][i] = (tr.dets[-1].t, tr.dets[-1].court)
        out[tr.id] = f"{team}{i + 1}"
    return out, ("Medium" if close_calls <= 2 else "Low")


# ---------------- movement ----------------

def movement(tracks, pid: dict[int, str]) -> dict[str, dict]:
    """Distance / top speed / coverage per player, computed per track (never across two
    tracks' positions) from unclipped feet, smoothed, then summed per player."""
    per = defaultdict(lambda: {"dist": 0.0, "speeds": [], "pos": []})
    for tr in tracks:
        p = pid.get(tr.id)
        if not p:
            continue
        rows = [(d.t, d.court) for d in tr.dets if not d.clipped]
        if len(rows) < 5:
            continue
        t = np.array([r[0] for r in rows]); xy = np.array([r[1] for r in rows])
        k = 5
        xs = np.array([np.median(xy[max(0, i - k // 2):i + k // 2 + 1], axis=0) for i in range(len(xy))])
        dt = np.diff(t); step = np.linalg.norm(np.diff(xs, axis=0), axis=1)
        good = (dt > 0) & (dt <= 0.5)
        per[p]["dist"] += float(step[good].sum())
        j = 0
        for i in range(len(t)):  # speed over ~0.6 s spans: frame-to-frame jitter inflates single steps
            while j < len(t) and t[j] - t[i] < 0.6:
                j += 1
            if j < len(t) and t[j] - t[i] <= 0.9 and np.all(np.diff(t[i:j + 1]) <= 0.5):
                per[p]["speeds"].append(np.linalg.norm(xs[j] - xs[i]) / (t[j] - t[i]))
        per[p]["pos"].append(xs)
    out = {}
    half_cells = (W_D / 0.5) * (NET_Y / 0.5)
    for p, m in per.items():
        xs = np.vstack(m["pos"]) if m["pos"] else np.zeros((0, 2))
        cells = {(int(x // 0.5), int(y // 0.5)) for x, y in xs if 0 <= x <= W_D and 0 <= y <= L}
        sp = m["speeds"]
        top = float(np.percentile(sp, 95)) * 3.6 if len(sp) > 20 else None
        out[p] = {"distance_m": round(m["dist"], 1) if len(xs) >= 10 else None,
                  "top_speed_kmh": round(min(top, 30.0), 1) if top else None,
                  "coverage_pct": round(100 * min(1.0, len(cells) / half_cells), 1) if len(xs) >= 10 else None,
                  "positions": xs}
    return out


def heat_cells(mov: dict, cell=0.5) -> list[dict]:
    cells = []
    for p, m in mov.items():
        xy = m["positions"]
        if xy is None or not len(xy):
            continue
        # fold both halves onto one orientation is NOT done: positions stay in court metres as seen
        H, xe, ye = np.histogram2d(xy[:, 0], xy[:, 1], bins=[np.arange(-1, W_D + 1.01, cell), np.arange(-2, L + 2.01, cell)])
        tot = H.sum()
        for i, j in zip(*np.nonzero(H)):
            cells.append({"player": p, "x": round(float(xe[i] + cell / 2), 2), "y": round(float(ye[j] + cell / 2), 2),
                          "w": round(float(H[i, j] / tot), 4)})
    return cells


# ---------------- rallies, shots ----------------

def rally_section(rallies) -> list[dict]:
    out = []
    for r in rallies:
        out.append({"id": r.id, "game": r.game, "t_start": round(r.t_start, 2) if r.t_start else (r.t_end or 0),
                    "t_end": round(r.t_end, 2) if r.t_end else (r.t_start or 0), "winner": r.winner,
                    "end_reason": "unknown", "end_by": None,
                    "shots": (len(r.hits) + (1 if getattr(r, "inferred_serve", False) else 0)) if r.hits and not r.excluded else None,
                    "excluded": r.excluded,
                    "conf": {"level": r.conf if not r.excluded else "Low",
                             "reason": "rally window from scoreboard change + shuttle activity" if not r.excluded else r.excluded}})
    return out


def shot_section(rallies, pid, hit_pid=None) -> list[dict]:
    """hit_pid: per-hit player id (team from the side of the net), overriding the track's."""
    hit_pid = hit_pid or {}
    who = lambda h: hit_pid.get(id(h)) or pid.get(h.hitter)
    out = []
    for r in rallies:
        if r.excluded:
            continue
        for i, h in enumerate(r.hits):
            nxt = r.hits[i + 1] if i + 1 < len(r.hits) else None
            if not who(h):
                continue
            out.append({"rally_id": r.id, "seq": i + 1, "t": round(h.t, 2), "hitter": who(h),
                        "target": who(nxt) if nxt else None, "type": h.kind,
                        "landing_zone": zone(nxt.hitter_court) if nxt and nxt.hitter_court else None,
                        "conf": {"level": h.conf, "reason": "hit from shuttle direction change; type from height, position and flight time"}})
    return out


def zone(c) -> str:
    """Receiver's position as a 3x3 zone of their own half: front/mid/rear x left/centre/right."""
    x, y = c
    far = y < NET_Y
    depth = (NET_Y - y) if far else (y - NET_Y)
    d = "front" if depth < 2.0 else "mid" if depth < 4.6 else "rear"
    # left/right from that player's own perspective (facing the net)
    xr = x if not far else W_D - x
    s = "left" if xr < W_D / 3 else "centre" if xr < 2 * W_D / 3 else "right"
    return f"{d}_{s}"


def player_cards(mov, shots, rallies, pid_level) -> list[dict]:
    by = defaultdict(Counter)
    last_shot = {}
    for r in rallies:
        if r.excluded or not r.hits:
            continue
        last_shot[r.id] = r.hits[-1]
    for s in shots:
        by[s["hitter"]][s["type"] or "other"] += 1
    cards = []
    for p in sorted(set(mov) | set(by)):
        m = mov.get(p, {})
        pts = None
        cards.append({"id": p, "team": p[0], "distance_m": m.get("distance_m"), "top_speed_kmh": m.get("top_speed_kmh"),
                      "coverage_pct": m.get("coverage_pct"), "shots": sum(by[p].values()) or None,
                      "winners": None, "errors": None, "points_won": pts,
                      "shot_mix": dict(by[p]) or None,
                      "conf": {"level": pid_level, "reason": "team from shirt colour; partner identity from movement continuity (identical shirts)"}})
    return cards


def targeting(shots, rallies, by_team="T") -> dict | None:
    """Which opponent our team hit to, and what happened in rallies where one was targeted."""
    ours = [s for s in shots if s["hitter"].startswith(by_team) and s["target"] and s["target"][0] != by_team]
    if len(ours) < 20:
        return None
    c = Counter(s["target"] for s in ours)
    tgt, n = c.most_common(1)[0]
    share = n / len(ours)
    win = {r.id: r.winner for r in rallies}
    per_rally = defaultdict(Counter)
    for s in ours:
        per_rally[s["rally_id"]][s["target"]] += 1
    focus = [rid for rid, cc in per_rally.items() if cc[tgt] / sum(cc.values()) >= 0.6]
    other = [rid for rid in per_rally if rid not in focus]
    opp = "O" if by_team == "T" else "T"
    lw = sum(win.get(r) == opp for r in focus) / len(focus) if focus else 0.0
    lo = sum(win.get(r) == opp for r in other) / len(other) if other else 0.0
    return {"by": by_team, "target": tgt, "share": round(share, 3), "expected": 0.5, "n": len(ours),
            "from_score": None, "loss_when_targeted": round(lw, 3), "loss_otherwise": round(lo, 3),
            "conf": {"level": "Low", "reason": "target = the opponent who played the next shot; partner identity can swap"}}


def rally_end_points(rallies) -> list[dict]:
    return [{"rally_id": r.id, "x": round(r.landing[0], 2), "y": round(r.landing[1], 2), "winner": r.winner}
            for r in rallies if r.landing and not r.excluded]


# ---------------- insights + plan (full tier) ----------------

def full_insights(rallies, shots, cards, coached="T", labels=None) -> tuple[list[dict], list[dict]]:
    labels = labels or {"T": "We", "O": "They"}
    them = "O" if coached == "T" else "T"
    ins, plan = [], []
    good = [r for r in rallies if not r.excluded and r.hits]
    if len(good) >= MIN_RALLIES:
        long_ = [r for r in good if len(r.hits) >= 8]
        short = [r for r in good if len(r.hits) <= 3]
        for name, grp, title_fn in (
            ("long_rallies", long_, lambda w, n: f"Long rallies (8+ shots): we won {w} of {n}."),
            ("short_rallies", short, lambda w, n: f"Rallies over in 3 shots or fewer: we won {w} of {n}."),
        ):
            if len(grp) >= 4:
                w = sum(r.winner == coached for r in grp)
                ins.append({"id": name, "section": "strengths" if w / len(grp) >= 0.5 else "weaknesses",
                            "title": title_fn(w, len(grp)), "priority": False,
                            "evidence": [{"kind": "observed", "text": f"{len(grp)} of {len(good)} tracked rallies; shots counted from shuttle direction changes."}],
                            "conf": {"level": "Medium", "reason": "rally length from detected hits; a missed hit shifts a rally by one shot"},
                            "anchors": [round(r.t_start, 1) for r in grp[:6]], "tier": "full"})
                if name == "short_rallies" and w / len(grp) < 0.5:
                    plan.append({"kind": "train", "title": "Serve and first-three-shots drill",
                                 "say": "Win the first three shots: serve, return, third shot.",
                                 "why": ins[-1]["title"], "drill": "Serve + return + third-shot pattern, 3 x 10 reps each side.",
                                 "insight_ref": name})
    # movement balance between partners
    ours = [c for c in cards if c["team"] == coached and c["distance_m"]]
    if len(ours) == 2:
        a, b = sorted(ours, key=lambda c: -c["distance_m"])
        if a["distance_m"] > 1.3 * b["distance_m"]:
            ins.append({"id": "coverage_balance", "section": "movement",
                        "title": f"One partner covered {round(a['distance_m'] / b['distance_m'], 1)}x the distance of the other.",
                        "priority": False,
                        "evidence": [{"kind": "observed", "text": f"{a['id']}: {a['distance_m']:.0f} m, {b['id']}: {b['distance_m']:.0f} m in tracked play."},
                                     {"kind": "inferred", "text": "Partner identity relies on movement continuity, so the split between partners may be partly swapped."}],
                        "conf": {"level": "Low", "reason": "partners wear identical shirts"},
                        "anchors": [], "tier": "full"})
    # shot mix: where our attacks came from
    our_shots = [s for s in shots if s["hitter"].startswith(coached)]
    their_shots = [s for s in shots if s["hitter"].startswith(them)]
    if len(our_shots) >= 30 and len(their_shots) >= 30:
        def share(lst, kinds):
            return sum(s["type"] in kinds for s in lst) / len(lst)
        a_us, a_them = share(our_shots, {"smash", "drive"}), share(their_shots, {"smash", "drive"})
        l_us = share(our_shots, {"lift"})
        if a_them - a_us >= 0.08:
            ins.append({"id": "attack_share", "section": "weaknesses",
                        "title": f"They attacked more: {round(100 * a_them)}% of their shots were smashes or drives vs our {round(100 * a_us)}%.",
                        "priority": True,
                        "evidence": [{"kind": "observed", "text": f"{len(our_shots)} of our shots and {len(their_shots)} of theirs classified."},
                                     {"kind": "inferred", "text": f"We lifted {round(100 * l_us)}% of the time, which hands them the attack."}],
                        "conf": {"level": "Low", "reason": "shot types are coarse (height, position, flight time)"},
                        "anchors": [], "tier": "full"})
            plan.append({"kind": "next_match", "title": "Fewer lifts, more flat pushes and blocks", "say": "Keep it flat: push to the mid-court instead of lifting.",
                         "why": ins[-1]["title"], "drill": "Defence-to-neutral: block or push the smash to the side mid-court, 3 x 2 min.",
                         "insight_ref": "attack_share"})
    return ins, plan
