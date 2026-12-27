"""Load the U11 sample (scoreboard timeline) as stage input. Used by tests, eval and the web demo."""
from __future__ import annotations

import json
from pathlib import Path

from .analytics.scoreboard import Point

ROOT = Path(__file__).resolve().parents[2]
U11_TIMELINE = ROOT / "samples" / "tn-u11-sf-2026" / "scoreboard_timeline.json"
FLAG_MAP = {"merged": "merged", "inferred": "hidden", "correction": "correction", "detector_miss": "detector_miss"}

U11_META = {
    "source": {"kind": "youtube", "ref": "8Us-c0BX_ZQ", "duration_s": 1861, "fps": 30, "width": 1280, "height": 720},
    "format": {"discipline": "doubles", "points_per_game": 15, "cap": 17, "games_to_win": 2},
    "teams": {
        "T": {"label": "Teal pair", "colour": "teal", "players": [{"id": "T1", "label": "T1"}, {"id": "T2", "label": "T2"}]},
        "O": {"label": "Red pair", "colour": "red", "players": [{"id": "O1", "label": "O1"}, {"id": "O2", "label": "O2"}]},
    },
    "coached": "T",
    "coverage": {"complete": False, "starts_at_score": "1–1", "notes": ["Stream starts after two points of game 1."]},
}


def load_u11_points() -> tuple[list[Point], dict[int, dict]]:
    data = json.loads(U11_TIMELINE.read_text())
    points: list[Point] = []
    finals: dict[int, dict] = {}
    for g in data["games"]:
        for p in g["points"]:
            a, b = (int(x) for x in p["score_after"].split("–"))
            flag = FLAG_MAP.get(p["flag"]) if p["flag"] else None
            points.append(Point(game=g["game"], winner={"A": "T", "B": "O"}[p["winner"]],
                                score_after={"T": a, "O": b}, t=p["t"], flags=[flag] if flag else []))
        fa, fb = (int(x) for x in g["final"].split("–"))
        finals[g["game"]] = {"T": fa, "O": fb}
    return points, finals
