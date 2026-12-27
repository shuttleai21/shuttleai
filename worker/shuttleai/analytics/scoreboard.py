"""Scoreboard-level analytics: everything the teaser can say from the point sequence alone.

Input is the ordered point list (who won each point, score after it, when it was seen).
Output fills the contract's `score`, `momentum`, scoreboard insights, plan items and the
teaser clip choice. Pure functions, no I/O, no CV — cheap enough to run for free users.

Team ids are always "T" and "O"; `coached` says which one is ours.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

TEAMS = ("T", "O")
RUN_MIN = 4            # a run is 4+ consecutive points
COLLAPSE_PEAK_MIN = 4  # a lead worth protecting
COLLAPSE_FLOOR = 2     # lead shrank to this or less (or flipped)
CONVERSION_MIN_ATTEMPTS = 3


def other(team: str) -> str:
    return "O" if team == "T" else "T"


@dataclass(frozen=True)
class Format:
    points_per_game: int = 21
    cap: int = 30
    games_to_win: int = 2


@dataclass
class Point:
    game: int
    winner: str
    score_after: dict           # {"T": int, "O": int}
    t: float | None = None
    flags: list = field(default_factory=list)
    idx: int = 0
    server: str | None = None

    def before(self) -> dict:
        s = dict(self.score_after)
        s[self.winner] -= 1
        return s


def wins_game_with_next_point(team: str, score: dict, fmt: Format) -> bool:
    mine, theirs = score[team] + 1, score[other(team)]
    if mine >= fmt.cap:
        return True
    return mine >= fmt.points_per_game and mine - theirs >= 2


def game_winner(score: dict, fmt: Format) -> str | None:
    for team in TEAMS:
        mine, theirs = score[team], score[other(team)]
        if mine >= fmt.cap or (mine >= fmt.points_per_game and mine - theirs >= 2):
            return team
    return None


def by_game(points: Iterable[Point]) -> dict[int, list[Point]]:
    games: dict[int, list[Point]] = {}
    for p in points:
        games.setdefault(p.game, []).append(p)
    for g, pts in games.items():
        for i, p in enumerate(pts, 1):
            p.idx = i
    return games


def fill_servers(points: list[Point]) -> None:
    """Rally-point scoring: the winner of a point serves the next one. First serve of a game is unknown."""
    prev_game, prev_winner = None, None
    for p in points:
        if p.server is None and p.game == prev_game:
            p.server = prev_winner
        prev_game, prev_winner = p.game, p.winner


def score_section(points: list[Point], fmt: Format, scoreboard_finals: dict[int, dict] | None = None) -> dict:
    games = by_game(points)
    out_games, recon = [], []
    games_won = {"T": 0, "O": 0}
    for g, pts in sorted(games.items()):
        final = pts[-1].score_after
        winner = game_winner(final, fmt)
        if winner:
            games_won[winner] += 1
        out_games.append({"game": g, "T": final["T"], "O": final["O"], "winner": winner})
        sb = (scoreboard_finals or {}).get(g, final)
        recon.append({
            "game": g,
            "scoreboard_final": {"T": sb["T"], "O": sb["O"]},
            "rebuilt_final": {"T": final["T"], "O": final["O"]},
            "agree": sb["T"] == final["T"] and sb["O"] == final["O"],
            "points": len(pts),
            "points_exact_time": sum(1 for p in pts if p.t is not None and not ({"merged", "hidden"} & set(p.flags))),
            "merged": sum(1 for p in pts if "merged" in p.flags),
            "corrections": sum(1 for p in pts if "correction" in p.flags),
            "hidden": sum(1 for p in pts if "hidden" in p.flags),
            "detector_misses": sum(1 for p in pts if "detector_miss" in p.flags),
        })
    match_winner = next((t for t in TEAMS if games_won[t] >= fmt.games_to_win), None)
    return {
        "games": out_games,
        "winner": match_winner,
        "points": [
            {"game": p.game, "idx": p.idx, "winner": p.winner, "server": p.server,
             "score_after": {"T": p.score_after["T"], "O": p.score_after["O"]}, "t": p.t, "flags": list(p.flags)}
            for p in points
        ],
        "reconciliation": recon,
    }


def runs(points: list[Point]) -> list[dict]:
    found = []
    for g, pts in sorted(by_game(points).items()):
        i = 0
        while i < len(pts):
            j = i
            while j + 1 < len(pts) and pts[j + 1].winner == pts[i].winner:
                j += 1
            length = j - i + 1
            if length >= RUN_MIN:
                found.append({"game": g, "team": pts[i].winner, "length": length,
                              "from_score": pts[i].before(), "to_score": dict(pts[j].score_after),
                              "t_start": pts[i].t})
            i = j + 1
    return found


def game_points(points: list[Point], fmt: Format) -> list[dict]:
    """Every point played where one side would win the game (or match) by winning it."""
    result = []
    games_won = {"T": 0, "O": 0}
    for g, pts in sorted(by_game(points).items()):
        for p in pts:
            before = p.before()
            for team in TEAMS:
                if wins_game_with_next_point(team, before, fmt):
                    result.append({
                        "game": g, "team": team, "at_score": before,
                        "match_point": games_won[team] == fmt.games_to_win - 1,
                        "converted": p.winner == team, "t": p.t,
                    })
        w = game_winner(pts[-1].score_after, fmt)
        if w:
            games_won[w] += 1
    return result


def lead_collapses(points: list[Point]) -> list[dict]:
    found = []
    for g, pts in sorted(by_game(points).items()):
        for team in TEAMS:
            lead = [p.score_after[team] - p.score_after[other(team)] for p in pts]
            peak_i = max(range(len(lead)), key=lambda i: lead[i])
            if lead[peak_i] < COLLAPSE_PEAK_MIN:
                continue
            after = list(range(peak_i + 1, len(pts)))
            if not after:
                continue
            low_i = min(after, key=lambda i: lead[i])
            if lead[low_i] > COLLAPSE_FLOOR:
                continue
            window = pts[peak_i + 1: low_i + 1]
            found.append({"game": g, "team": team, "peak_lead": lead[peak_i],
                          "at_score": dict(pts[peak_i].score_after),
                          "lost_points": sum(1 for p in window if p.winner != team),
                          "of_points": len(window)})
    return found


def momentum_section(points: list[Point], fmt: Format) -> dict:
    return {"runs": runs(points), "game_points": game_points(points, fmt), "lead_collapses": lead_collapses(points)}


def fmt_score(s: dict, team: str) -> str:
    """Score from `team`'s side, e.g. 14–11."""
    return f"{s[team]}–{s[other(team)]}"


def _conf(level: str, reason: str) -> dict:
    return {"level": level, "reason": reason}


def scoreboard_insights(points: list[Point], fmt: Format, coached: str, labels: dict) -> tuple[list[dict], list[dict]]:
    """Insights + plan items from the point sequence. Wording is deterministic: every number comes from the data."""
    us, them = coached, other(coached)
    our, their = labels[us], labels[them]
    mom = momentum_section(points, fmt)
    games = by_game(points)
    insights, plan = [], []
    base_conf = _conf("High", "read from the on-screen scoreboard and checked against final scores")

    # 1. Closing: game / match point conversion
    ours_gp = [gp for gp in mom["game_points"] if gp["team"] == us]
    if len(ours_gp) >= CONVERSION_MIN_ATTEMPTS:
        conv = sum(gp["converted"] for gp in ours_gp)
        rate = conv / len(ours_gp)
        observed = []
        for g in sorted({gp["game"] for gp in ours_gp}):
            gps = [gp for gp in ours_gp if gp["game"] == g]
            missed = [fmt_score(gp["at_score"], us) for gp in gps if not gp["converted"]]
            made = [fmt_score(gp["at_score"], us) for gp in gps if gp["converted"]]
            kind = "match points" if any(gp["match_point"] for gp in gps) else "game points"
            part = f"Game {g}: {kind} at {', '.join(missed)} lost" if missed else f"Game {g}:"
            if made:
                part += f"; converted at {made[0]}"
            observed.append(part + ".")
        evidence = [{"kind": "observed", "text": " ".join(observed)}]
        # What happened after the first missed point in each game we failed to close
        for g in sorted({gp["game"] for gp in ours_gp}):
            gps = [gp for gp in ours_gp if gp["game"] == g]
            if all(not gp["converted"] for gp in gps):
                start = next(i for i, p in enumerate(games[g]) if p.before() == gps[0]["at_score"])
                tail = games[g][start:]
                lost = sum(1 for p in tail if p.winner == them)
                evidence.append({"kind": "observed", "text": f"Game {g}: from {fmt_score(gps[0]['at_score'], us)}, {their} won {lost} of the last {len(tail)} points."})
        if rate < 0.5:
            evidence.append({"kind": "inferred", "text": "Points played at game point decided this match more than the long middle stretches did."})
        insights.append({
            "id": "closing", "section": "closing", "priority": rate < 0.5,
            "title": f"We converted {conv} of {len(ours_gp)} game and match points.",
            "evidence": evidence, "conf": base_conf,
            "anchors": [gp["t"] for gp in ours_gp if gp["t"] is not None and not gp["converted"]],
            "tier": "teaser",
        })
        if rate < 0.5:
            plan.append({"kind": "train", "insight_ref": "closing",
                         "title": "Rehearse end-games: practice games that start at 12–10, 13–12 and 14–13 (or 18–16, 19–18, 20–19 in 21-point games).",
                         "why": f"{conv} of {len(ours_gp)} game/match points converted.",
                         "say": None, "drill": "Play from the set score; first to close wins; swap serve each round."})

    # 2. Lead collapses (ours)
    ours_col = [c for c in mom["lead_collapses"] if c["team"] == us]
    if ours_col:
        parts = [f"Game {c['game']}: from {fmt_score(c['at_score'], us)}, {their} won {c['lost_points']} of the next {c['of_points']} points." for c in ours_col]
        insights.append({
            "id": "lead_collapse", "section": "weaknesses", "priority": False,
            "title": "Big leads shrink fast.", "evidence": [{"kind": "observed", "text": " ".join(parts)}],
            "conf": base_conf, "anchors": [], "tier": "teaser",
        })
        plan.append({"kind": "tell", "insight_ref": "lead_collapse",
                     "title": "A big lead is not finished. Keep the same pattern until the game is won.",
                     "say": "Same plan until the last point.", "why": parts[0], "drill": None})

    # 3. Our best runs (strength)
    ours_runs = sorted([r for r in mom["runs"] if r["team"] == us], key=lambda r: -r["length"])[:2]
    if ours_runs:
        txt = "; ".join(f"{r['length']}-point run in game {r['game']} ({fmt_score(r['from_score'], us)} → {fmt_score(r['to_score'], us)})" for r in ours_runs)
        insights.append({
            "id": "our_runs", "section": "strengths", "priority": False,
            "title": "Our best stretches." if not all(r["from_score"][us] <= r["from_score"][them] for r in ours_runs) else "Our best stretches came from behind or level.",
            "evidence": [{"kind": "observed", "text": txt + "."}], "conf": base_conf,
            "anchors": [r["t_start"] for r in ours_runs if r["t_start"] is not None], "tier": "teaser",
        })

    # 4. Slow starts: opponent wins the first 4+ points of a game
    for g, pts in sorted(games.items()):
        first = pts[0]
        if first.before() != {"T": 0, "O": 0}:
            continue
        n = 0
        while n < len(pts) and pts[n].winner == them:
            n += 1
        if n >= RUN_MIN:
            insights.append({
                "id": f"slow_start_g{g}", "section": "weaknesses", "priority": False,
                "title": f"Game {g} started 0–{n}.",
                "evidence": [{"kind": "observed", "text": f"{their} won the first {n} points of game {g}."}],
                "conf": base_conf, "anchors": [p.t for p in pts[:1] if p.t is not None], "tier": "teaser",
            })
            plan.append({"kind": "next_match", "insight_ref": f"slow_start_g{g}",
                         "title": "Treat the first six points of every game as end-game points.",
                         "say": "Start like it's 14–14.", "why": f"Game {g} began 0–{n}.", "drill": None})

    # 5. Opponent profile: comebacks
    them_col = [c for c in mom["lead_collapses"] if c["team"] == us]  # their comebacks are our collapses
    them_gp_saved = [gp for gp in mom["game_points"] if gp["team"] == us and not gp["converted"]]
    if them_col or len(them_gp_saved) >= 2:
        txt = []
        for c in them_col:
            txt.append(f"recovered from {fmt_score(c['at_score'], them)} in game {c['game']}")
        if them_gp_saved:
            txt.append(f"saved {len(them_gp_saved)} of our game/match points")
        insights.append({
            "id": "opponent_comebacks", "section": "opponent", "priority": False,
            "title": f"{their} come back from deficits.",
            "evidence": [{"kind": "observed", "text": f"{their} " + " and ".join(txt) + "."},
                         {"kind": "inferred", "text": f"A lead is not safe against {their} until the game is over."}],
            "conf": base_conf, "anchors": [], "tier": "teaser",
        })
    return insights, plan


def pick_teaser_clip(points: list[Point], fmt: Format, coached: str, lead_s: float = 25.0, tail_s: float = 2.0) -> dict | None:
    """The single most costly lost point for the coached team: a lost match point, else a lost game point,
    else the first point of an opponent run. The scoreboard updates a few seconds after the rally ends,
    so the window ends just before the score change."""
    gps = [gp for gp in game_points(points, fmt) if gp["team"] == coached and not gp["converted"] and gp["t"] is not None]
    choice, reason = None, None
    mps = [gp for gp in gps if gp["match_point"]]
    if mps:
        choice, reason = mps[-1], f"Lost match point at {fmt_score(mps[-1]['at_score'], coached)}"
    elif gps:
        choice, reason = gps[-1], f"Lost game point at {fmt_score(gps[-1]['at_score'], coached)}"
    if not choice:
        their_runs = sorted([r for r in runs(points) if r["team"] != coached and r["t_start"] is not None], key=lambda r: -r["length"])
        if not their_runs:
            return None
        r = their_runs[0]
        choice, reason = {"t": r["t_start"]}, f"Start of their {r['length']}-point run"
    t = float(choice["t"])
    return {"id": "teaser-1", "rally_id": None, "t_start": max(0.0, t - lead_s), "t_end": max(0.0, t - tail_s),
            "reason": reason, "url": None, "tier": "teaser"}
