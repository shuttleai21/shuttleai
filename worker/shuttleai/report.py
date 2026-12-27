"""Assemble a contract-valid MatchAnalysis document from stage outputs, per tier."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from jsonschema import Draft202012Validator

from .analytics.scoreboard import Format, Point, fill_servers, momentum_section, pick_teaser_clip, score_section, scoreboard_insights

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "contract" / "match_analysis.schema.json"
RETENTION = timedelta(hours=72)

# What the full Coach Report adds, shown in the teaser without numbers.
LOCKED_FULL = [
    ("overlay_video", "Overlay video of every rally: player labels, shuttle path, shot labels"),
    ("rallies", "Rally timeline: length, shots and how each rally ended"),
    ("players", "Player cards: shots, winners, errors, points won, distance, top speed"),
    ("heatmaps", "Where each player covered, and where rallies ended, by outcome"),
    ("head_to_head", "Head to head: winners, errors, conversion, distance, shots"),
    ("shot_mix", "Shot mix per player, with confidence"),
    ("targeting", "Who the opponent attacked, and whether it worked"),
    ("strengths_weaknesses", "Our strengths and weaknesses against this opponent; their weak zones"),
    ("plan", "Next-match plan and training drills, linked to the moments in the video"),
]


def validator() -> Draft202012Validator:
    return Draft202012Validator(json.loads(SCHEMA_PATH.read_text()))


def validate(doc: dict) -> list[str]:
    return [f"{'/'.join(map(str, e.absolute_path))}: {e.message}" for e in validator().iter_errors(doc)]


def build_teaser(*, job_id: str, source: dict, format: dict, teams: dict, coached: str, coverage: dict,
                 quality: dict, points: list[Point], scoreboard_finals: dict | None = None,
                 now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    fmt = format
    f = Format(fmt["points_per_game"], fmt["cap"], fmt["games_to_win"])
    fill_servers(points)
    labels = {k: v["label"] for k, v in teams.items()}
    insights, _plan = scoreboard_insights(points, f, coached, labels)  # plan is a full-tier section
    clip = pick_teaser_clip(points, f, coached)
    return {
        "schema_version": "2.0",
        "job": {"id": job_id, "tier": "coach", "stage": "teaser",
                "created_at": now.isoformat(), "expires_at": (now + RETENTION).isoformat()},
        "source": source, "format": fmt, "teams": teams, "coached": coached,
        "coverage": coverage, "quality": quality,
        "score": score_section(points, f, scoreboard_finals),
        "momentum": momentum_section(points, f),
        "rallies": None, "players": None, "heatmaps": None, "shots": None, "targeting": None,
        "insights": insights, "plan": None,
        "clips": [clip] if clip else [],
        "overlay": None,
        "locked": [{"section": s, "description": d} for s, d in LOCKED_FULL],
        "casual": None,
    }
