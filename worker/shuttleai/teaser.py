"""Teaser stage: video -> scoreboard reader -> points -> validated teaser document.

CPU only (~1 min per 30 min of 720p video). No GPU model runs here, so the free
teaser costs cents; the GPU stages run only for the paid full report.
"""
from __future__ import annotations

import time

from . import scoreboard_reader
from .analytics.scoreboard import Format, Point, game_winner
from .report import build_teaser, validate


def points_from_reader(raw_points: list[dict]) -> list[Point]:
    pts = [p for p in raw_points if p["winner"] in ("T", "O")]
    return [Point(game=p["game"], winner=p["winner"], score_after=dict(p["score_after"]), t=p["t"],
                  flags=list(p["flags"]), idx=i + 1) for i, p in enumerate(pts)]


def apply_user_finals(points: list[Point], user_finals: dict[int, dict] | None) -> list[str]:
    """If the user typed the final score and the overlay hid the last point(s) of a game,
    add those points as hidden (winner known from the score, time unknown). Never removes
    points; a contradiction is reported instead."""
    notes = []
    if not user_finals:
        return notes
    for g, uf in sorted(user_finals.items()):
        gp = [p for p in points if p.game == g]
        cur = dict(gp[-1].score_after) if gp else {"T": 0, "O": 0}
        dT, dO = uf["T"] - cur["T"], uf["O"] - cur["O"]
        if dT < 0 or dO < 0:
            notes.append(f"Game {g}: your final {uf['T']}–{uf['O']} is below what the scoreboard showed "
                         f"({cur['T']}–{cur['O']}); kept the scoreboard.")
            continue
        if dT + dO == 0:
            continue
        for w in ["T"] * dT + ["O"] * dO:
            cur = dict(cur)
            cur[w] += 1
            points.append(Point(game=g, winner=w, score_after=cur, t=None, flags=["hidden"]))
        notes.append(f"Game {g}: {dT + dO} final point(s) not shown on the scoreboard; added from your final score.")
    points.sort(key=lambda p: (p.game, p.score_after["T"] + p.score_after["O"]))
    for i, p in enumerate(points):
        p.idx = i + 1
    return notes


def run_teaser(*, video_path: str, job_id: str, source: dict, fmt: dict, teams: dict, coached: str,
               our_row: str = "top", user_finals: dict[int, dict] | None = None,
               quality_checks: list[dict] | None = None, meta: dict) -> dict:
    t0 = time.monotonic()
    top_team = coached if our_row == "top" else ("O" if coached == "T" else "T")
    read = scoreboard_reader.read(video_path, meta)
    stages = {}
    if not read["found"]:
        stages["scoreboard"] = {"status": "failed", "seconds": round(time.monotonic() - t0, 1), "metric": read["reason"]}
        return {"error": "no_scoreboard", "detail": read["reason"], "quality": {"stages": stages}}

    raw, reader_finals, cov = scoreboard_reader.to_points(read["readings"], top_team=top_team)
    points = points_from_reader(raw)
    notes = apply_user_finals(points, user_finals)
    f = Format(fmt["points_per_game"], fmt["cap"], fmt["games_to_win"])
    finals = {g: dict(ps.score_after) for g, ps in _last_by_game(points).items()}
    unfinished = [g for g, s in finals.items() if game_winner(s, f) is None]
    if unfinished:
        notes.append(f"Game(s) {', '.join(map(str, unfinished))} end before a winner is shown on the scoreboard; "
                     "add the final score to complete the result.")
    first = cov["first_seen"]
    starts = f"{first['score'][coached]}–{first['score']['O' if coached == 'T' else 'T']}" if first else None
    complete = bool(first and first["game"] == 1 and sum(first["score"].values()) == 0 and not unfinished)
    if first and not (first["game"] == 1 and sum(first["score"].values()) == 0):
        notes.insert(0, f"Video starts at {starts} in game {first['game']}; earlier points are not included.")

    fit = read.get("glyph_fit_p10") or 0
    clarity = ("High" if fit >= 0.9 else "Medium" if fit >= 0.8 else "Low")
    stages["scoreboard"] = {"status": "ok", "seconds": round(time.monotonic() - t0, 1),
                            "metric": f"glyph_fit_p10={fit}; overlay_seen={read['layout']['seen_frac']}"}
    doc = build_teaser(
        job_id=job_id, source=source, format=fmt, teams=teams, coached=coached,
        coverage={"complete": complete, "starts_at_score": starts, "notes": notes},
        quality={"clarity": {"level": clarity, "reason": f"score overlay read with glyph fit {fit:.2f}"},
                 "checks": quality_checks or [], "stages": stages},
        points=points,
        scoreboard_finals=user_finals or None,
    )
    errors = validate(doc)
    if errors:  # never ship a document that breaks the contract
        raise ValueError("teaser failed contract validation: " + "; ".join(errors[:5]))
    return doc


def _last_by_game(points: list[Point]) -> dict[int, Point]:
    out = {}
    for p in points:
        out[p.game] = p
    return out
