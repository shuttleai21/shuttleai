"""Score pipeline output against the golden set and fail on regression.

    python eval/run_sample.py                         # scoreboard reader, from cached per-second readings
    python eval/run_sample.py --video u11-sf.mp4      # re-read the video itself (and refresh the cache)
    python eval/run_sample.py --pred out.json         # score a worker MatchAnalysis document instead

Writes eval/metrics.json. Compares each metric with eval/baseline.json and exits 1 if any
metric drops below baseline (minus tolerance) or below its launch gate. Stages without
golden labels yet are reported as "not_labelled", never as passing.

Golden labels are provisional (Claude-generated, review_status=needs_sme): reports say so.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "worker"))

from shuttleai import scoreboard_reader  # noqa: E402

GOLDEN = ROOT / "golden" / "matches" / "tn-u11-bd-sf-2026"
BASELINE = ROOT / "eval" / "baseline.json"
METRICS = ROOT / "eval" / "metrics.json"
READINGS = ROOT / "eval" / "cache" / "tn-u11-bd-sf-2026.readings.json"
TIME_TOL_S = 2.0
TOLERANCE = 0.01

GATES = {  # launch gates from the golden-set spec
    "score.finals_exact_visible": 1.0,  # games whose last point was on the overlay
    "score.point_winner_acc": 0.95,
    "score.point_time_within_2s": 0.95,
    "rallies.matched": 0.95,
    "court.reproj_px_ok": 1.0,
    "players.recall": 0.95,
    "shuttle.f1": 0.80,
    "hits.f1": 0.85,
    "hitter.acc": 0.90,
}


def read_jsonl(p: Path) -> list[dict]:
    return [json.loads(l) for l in p.read_text().splitlines() if l.strip()] if p.exists() else []


def score_points(pred_points: list[dict], golden_points: list[dict], golden_finals: list[dict]) -> dict:
    gold = {(g["game"], g["score_after"]["T"], g["score_after"]["O"]): g for g in golden_points}
    pred = {(p["game"], p["score_after"]["T"], p["score_after"]["O"]): p for p in pred_points}
    matched = [k for k in gold if k in pred]
    winner_ok = sum(1 for k in matched if pred[k]["winner"] == gold[k]["winner_team"])
    timed = [k for k in matched if gold[k]["t_visible"] is not None and pred[k]["t"] is not None]
    time_ok = sum(1 for k in timed if abs(pred[k]["t"] - gold[k]["t_visible"]) <= TIME_TOL_S)
    finals_pred = {}
    for p in pred_points:
        finals_pred[p["game"]] = p["score_after"]
    finals_ok = sum(1 for f in golden_finals if finals_pred.get(f["game"]) == {"T": f["T"], "O": f["O"]})
    visible = [f for f in golden_finals if f.get("seen_on_overlay", True)]
    vis_ok = sum(1 for f in visible if finals_pred.get(f["game"]) == {"T": f["T"], "O": f["O"]})
    return {
        "score.finals_exact": finals_ok / len(golden_finals),
        "score.finals_exact_visible": vis_ok / len(visible) if visible else 0.0,
        "score.point_winner_acc": winner_ok / len(gold),
        "score.point_time_within_2s": time_ok / len(timed) if timed else 0.0,
        "score.points_golden": len(gold),
        "score.points_predicted": len(pred),
    }


def slices(pred_points: list[dict], golden_points: list[dict]) -> dict:
    """Same winner metric per game: a stage that only works in one game shows up here."""
    out = {}
    for g in sorted({p["game"] for p in golden_points}):
        gp = [p for p in golden_points if p["game"] == g]
        pp = [p for p in pred_points if p["game"] == g]
        out[f"game{g}"] = score_points(pp, gp, [{"game": g, **gp[-1]["score_after"]}])["score.point_winner_acc"]
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pred", help="MatchAnalysis JSON from the worker")
    ap.add_argument("--video", help="local copy of the match video: run the reader on it")
    ap.add_argument("--update-baseline", action="store_true")
    args = ap.parse_args()

    golden_points = read_jsonl(GOLDEN / "points.jsonl")
    match = json.loads((GOLDEN / "match.json").read_text())
    if args.pred:
        doc = json.loads(Path(args.pred).read_text())
        pred_points = (doc.get("score") or {}).get("points", [])
    else:
        if args.video:
            from shuttleai import media
            read = scoreboard_reader.read(args.video, media.probe(args.video))
            READINGS.parent.mkdir(parents=True, exist_ok=True)
            READINGS.write_text(json.dumps({"layout": read["layout"], "glyph_fit_p10": read["glyph_fit_p10"],
                                            "readings": read["readings"]}))
        cache = json.loads(READINGS.read_text())
        readings = [r if r[1] is None else (r[0], r[1], r[2], r[3], {int(k): tuple(v) for k, v in r[4].items()})
                    for r in cache["readings"]]
        pred_points, _, _ = scoreboard_reader.to_points(readings, top_team="T")

    m = score_points(pred_points, golden_points, match["final"])
    report = {
        "golden_version": json.loads((ROOT / "golden" / "manifest.json").read_text())["version"],
        "golden_status": "provisional: Claude-generated, not SME-reviewed",
        "predictor": "pred document" if args.pred else "scoreboard_reader (" + ("video" if args.video else "cached readings") + ")",
        "metrics": m,
        "slices": {"score.point_winner_acc": slices(pred_points, golden_points)},
        "not_labelled": [k for k in GATES if not k.startswith("score.")],
    }
    METRICS.write_text(json.dumps(report, indent=2))

    failures = []
    for k, gate in GATES.items():
        if k in m and m[k] < gate:
            failures.append(f"{k}={m[k]:.3f} below gate {gate}")
    if BASELINE.exists() and not args.update_baseline:
        base = json.loads(BASELINE.read_text())["metrics"]
        for k, v in base.items():
            if k in m and isinstance(v, float) and m[k] < v - TOLERANCE:
                failures.append(f"{k} regressed {v:.3f} → {m[k]:.3f}")
    if args.update_baseline:
        BASELINE.write_text(json.dumps(report, indent=2))

    print(json.dumps(report, indent=2))
    if failures:
        print("FAIL:\n  " + "\n  ".join(failures))
        return 1
    print("PASS (against provisional golden labels)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
