"""Regression tests on the real U11 semi-final. These numbers were verified against the
broadcast's own final-result card (12–15, 15–6, 17–15 from the winners' side)."""
from datetime import datetime, timezone

from shuttleai.analytics.scoreboard import Format, game_points, lead_collapses, momentum_section, runs, score_section, scoreboard_insights, pick_teaser_clip
from shuttleai.fixtures import U11_META, load_u11_points
from shuttleai.report import build_teaser, validate

FMT = Format(points_per_game=15, cap=17, games_to_win=2)


def pts():
    p, finals = load_u11_points()
    return p, finals


def test_point_count_and_finals():
    p, finals = pts()
    assert len(p) == 78
    s = score_section(p, FMT, finals)
    assert [(g["T"], g["O"], g["winner"]) for g in s["games"]] == [(15, 12, "T"), (6, 15, "O"), (15, 17, "O")]
    assert s["winner"] == "O"
    assert all(r["agree"] for r in s["reconciliation"])
    assert [r["points"] for r in s["reconciliation"]] == [25, 21, 32]


def test_cap_rule_ends_game_at_17():
    p, _ = pts()
    g3 = [x for x in p if x.game == 3]
    assert g3[-1].score_after == {"T": 15, "O": 17}


def test_game_point_conversion_is_1_of_8():
    p, _ = pts()
    ours = [gp for gp in game_points(p, FMT) if gp["team"] == "T"]
    assert len(ours) == 8
    assert sum(gp["converted"] for gp in ours) == 1
    assert sum(gp["match_point"] for gp in ours) == 4  # game 3, already 1 game up


def test_runs():
    p, _ = pts()
    r = {(x["game"], x["team"], x["length"]) for x in runs(p)}
    assert (1, "T", 6) in r          # 6–5 → 12–5
    assert (2, "O", 6) in r          # 0–0 → 0–6
    assert (3, "T", 5) in r          # 7–10 → 12–10


def test_lead_collapse_game1():
    p, _ = pts()
    c = [x for x in lead_collapses(p) if x["team"] == "T"]
    assert len(c) == 1 and c[0]["game"] == 1
    assert c[0]["at_score"] == {"T": 12, "O": 5}
    assert (c[0]["lost_points"], c[0]["of_points"]) == (7, 9)


def test_insights_text_carries_only_data():
    p, _ = pts()
    ins, plan = scoreboard_insights(p, FMT, "T", {"T": "Teal pair", "O": "Red pair"})
    by_id = {i["id"]: i for i in ins}
    assert by_id["closing"]["title"] == "We converted 1 of 8 game and match points."
    assert by_id["closing"]["priority"] is True
    assert any("won 6 of the last 7 points" in e["text"] for e in by_id["closing"]["evidence"])
    assert "slow_start_g2" in by_id and by_id["slow_start_g2"]["title"] == "Game 2 started 0–6."
    assert "lead_collapse" in by_id and "opponent_comebacks" in by_id
    assert {p_["kind"] for p_ in plan} == {"train", "tell", "next_match"}


def test_teaser_clip_is_last_lost_match_point():
    p, _ = pts()
    clip = pick_teaser_clip(p, FMT, "T")
    assert clip["reason"] == "Lost match point at 15–14"
    assert clip["t_end"] > clip["t_start"]


def test_teaser_document_is_contract_valid_and_has_no_full_sections():
    p, finals = pts()
    doc = build_teaser(job_id="test", now=datetime(2026, 12, 28, tzinfo=timezone.utc),
                       quality={"clarity": {"level": "Medium", "reason": "720p30; near baseline out of frame"},
                                "stages": {"scoreboard": {"status": "ok"}}},
                       points=p, scoreboard_finals=finals, **U11_META)
    assert validate(doc) == []
    for section in ("rallies", "players", "heatmaps", "shots", "targeting", "plan"):
        assert doc[section] is None
    assert len(doc["locked"]) == 9 and all(set(l) == {"section", "description"} for l in doc["locked"])
    assert all(i["tier"] == "teaser" for i in doc["insights"])


def test_validator_rejects_invented_fields():
    p, finals = pts()
    doc = build_teaser(job_id="x", quality={"clarity": {"level": "Low", "reason": "r"}, "stages": {}},
                       points=p, scoreboard_finals=finals, **U11_META)
    doc["insights"][0]["evidence"] = []          # a claim with no evidence
    doc["targeting"] = {"share": 74}            # a half-made section
    assert validate(doc)


def test_format_corrected_from_scores_when_default_left_unchanged():
    from shuttleai.teaser import check_format
    f21 = {"discipline": "doubles", "points_per_game": 21, "cap": 30, "games_to_win": 2}
    u11 = {1: {"T": 15, "O": 12}, 2: {"T": 6, "O": 15}, 3: {"T": 15, "O": 17}}
    fmt, note = check_format(f21, u11)
    assert (fmt["points_per_game"], fmt["cap"], fmt["games_to_win"]) == (15, 17, 2) and "15 points" in note
    assert check_format({**f21, "points_per_game": 15, "cap": 17}, u11)[1] is None      # right format kept
    ok21 = {1: {"T": 21, "O": 18}, 2: {"T": 12, "O": 9}}                                  # g2 still running
    assert check_format(f21, ok21) == (f21, None)
    assert check_format(f21, {1: {"T": 11, "O": 7}, 2: {"T": 3, "O": 2}})[0]["points_per_game"] == 11
