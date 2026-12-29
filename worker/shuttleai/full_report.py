"""Full Coach Report: teaser (scoreboard) + court + players + shuttle + rallies -> contract doc.

GPU-heavy stages only run inside rally windows (the stretch before each score change), not
over dead time between points. Each stage reports ok / gated / failed; a gated stage's
sections are null and the report says why.
"""
from __future__ import annotations

import copy
import json
import os
import subprocess
import time
import urllib.request

import cv2
import numpy as np

from . import court, players, rallies as R, scoreboard_reader, shuttle
from .analytics import full as A
from .analytics.scoreboard import Format, scoreboard_insights
from .report import validate
from .teaser import run_teaser

WINDOW_BEFORE_S = 16.0     # rallies start <= 17 s before their score change (golden U11: max 17.1 s)
EXTEND_S = 20.0            # look further back when the shuttle is already in play at the window start
MAX_EXTENDS = 2
PLAYER_FPS = 10.0
VIEW_OK = 0.45             # court-view agreement below this = cut-away / advert / zoom


def rally_windows(points: list[dict], duration: float) -> list[tuple[float, float]]:
    """One [start, end] span per visible score change: from 16 s before it (never before the
    previous change + 1 s) to 1 s after. Not merged, so the time budget can stop between any two
    rallies; a window whose start still shows play is extended back in run_full."""
    spans, prev = [], None
    for p in sorted((p for p in points if p.get("t") is not None), key=lambda p: p["t"]):
        t = p["t"]
        lo = 0.0 if prev is None else prev + 1.0
        a = max(lo, t - WINDOW_BEFORE_S)
        if a < t:
            spans.append((a, min(duration, t + 1.0)))
        prev = t
    return spans


def _in_play_at_start(st, secs: float = 1.5) -> bool:
    n = max(1, int(secs * st.fps))
    v = st.visible()[:n]
    return len(v) > 0 and float(v.mean()) > 0.5


def log(msg: str) -> None:
    """One line per step in the RunPod worker log, so a slow run shows where it is."""
    print(f"[full {time.strftime('%H:%M:%S')}] {msg}", flush=True)


class Timings(dict):
    def add(self, k, v):
        self[k] = self.get(k, 0.0) + v


def process_window(path, meta, fit, det, sh_stream, t0, t1, player_every=3, timings: Timings | None = None):
    """ONE decode pass over [t0, t1]: every frame -> shuttle; every `player_every`-th -> player
    detection; one frame a second -> court-view check. Returns (player frames, view agreement)."""
    timings = timings if timings is not None else Timings()
    w, h, fps = meta["width"], meta["height"], meta["fps"]
    proc = subprocess.Popen(
        ["ffmpeg", "-loglevel", "error", "-threads", "0", "-ss", f"{t0:.3f}", "-t", f"{t1 - t0:.3f}", "-i", path,
         "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], stdout=subprocess.PIPE, bufsize=w * h * 3 * 4)
    n, i, out, agree = w * h * 3, 0, [], []
    every_s = max(1, int(round(fps)))
    while True:
        t = time.monotonic()
        b = proc.stdout.read(n)
        timings.add("decode_s", time.monotonic() - t)
        if len(b) < n:
            break
        img = np.frombuffer(b, np.uint8).reshape(h, w, 3)
        ts = t0 + i / fps
        t = time.monotonic()
        small = cv2.cvtColor(cv2.resize(img, (shuttle.TW, shuttle.TH), interpolation=cv2.INTER_LINEAR), cv2.COLOR_BGR2RGB)
        sh_stream.push(small)
        timings.add("shuttle_s", time.monotonic() - t)
        if i % player_every == 0:
            t = time.monotonic()
            dets = det(img)
            timings.add("detect_s", time.monotonic() - t)
            out.append((ts, [players.Det(ts, d, c, cl, players.torso_colour(img, d)) for d, c, cl in players.on_court(dets, fit, h)]))
        if i % every_s == 0:
            t = time.monotonic()
            agree.append((ts, court.view_agreement(img, fit)))
            timings.add("view_s", time.monotonic() - t)
        i += 1
    proc.wait()
    timings.add("frames", i)
    return out, agree


def run_full(*, video_path: str, inp: dict, meta: dict, quality_checks: list | None = None, our_tap=None,
             progress=lambda *_: None) -> dict:
    t_all = time.monotonic()
    fmt = inp["format"]
    given = inp.get("teaser_report")
    if given and (given.get("score") or {}).get("points"):
        # The CPU teaser already read the scoreboard; reuse it instead of re-reading on the GPU.
        teaser = copy.deepcopy(given)
        fmt = teaser.get("format") or fmt   # the teaser may have corrected the format from the scores
        log(f"reusing the teaser's scoreboard read ({len(teaser['score']['points'])} points)")
    else:
        teaser = run_teaser(video_path=video_path, job_id=inp["job_id"], source=_source(inp, meta), fmt=fmt,
                            teams=inp["teams"], coached=inp.get("coached", "T"), our_row=inp.get("our_row", "top"),
                            user_finals={int(k): v for k, v in (inp.get("user_finals") or {}).items()} or None,
                            quality_checks=quality_checks, meta=meta)
        if "error" in teaser:
            return teaser
    stages = teaser["quality"]["stages"]
    points = teaser["score"]["points"]
    progress("court")

    # ---- F1 court
    log(f"teaser ok ({len(points)} points)")
    t = time.monotonic()
    lay = scoreboard_reader.locate(video_path, meta)
    excl = []
    if lay:  # the whole overlay panel, not just the digit boxes: names and logos are white too
        x, y, w, h = lay.roi
        excl = [(max(0, x - 3 * w), max(0, y - h // 2), 4 * w + 20, 2 * h + 40)]
    bg = court.background(video_path, meta["duration_s"], meta["width"], meta["height"])
    fit = court.fit(bg, exclude=excl)
    if fit is None or fit.score < 0.3 or fit.inlier_px > 4.0:
        stages["court"] = {"status": "gated", "seconds": round(time.monotonic() - t, 1),
                           "metric": f"court lines not found reliably ({'none' if fit is None else f'score {fit.score}, {fit.inlier_px} px'})"}
        return _finish(teaser, stages, sections=None, t_all=t_all)
    stages["court"] = {"status": "ok", "seconds": round(time.monotonic() - t, 1), "metric": f"line fit {fit.inlier_px} px, score {fit.score}"}

    # ---- F2 + F3 inside rally windows: one decode pass per window feeds both trackers
    windows = rally_windows(points, meta["duration_s"])
    span = sum(b - a for a, b in windows)
    log(f"court ok ({stages['court']['seconds']}s); {len(windows)} windows, {span:.0f}s of video to track")
    det = players.Detector()
    sh_sess = shuttle._session("tracknet.onnx")
    prov = {"detector": shuttle.session_providers(det.sess), "tracknet": shuttle.session_providers(sh_sess)}
    log(f"providers: {prov}")
    if os.environ.get("SHUTTLEAI_REQUIRE_CUDA") == "1" and not all("CUDAExecutionProvider" in v for v in prov.values()):
        # On CPU this run would take hours and hit the timeout; stop now so the coupon is refunded.
        return {"error": "gpu_unavailable", "detail": f"models are not running on the GPU: {prov}"}
    t = time.monotonic()
    med = shuttle.median_background(video_path, meta["duration_s"], n=31)
    log(f"shuttle background {time.monotonic() - t:.1f}s")

    # Interleaved order (0, 2, 4, ..., then 1, 3, 5, ...): if the time budget cuts tracking short,
    # the tracked rallies still span the whole match instead of only its start.
    budget = float(os.environ.get("SHUTTLEAI_FULL_BUDGET_S", "1450"))   # endpoint timeout 1800 s
    order = list(range(0, len(windows), 2)) + list(range(1, len(windows), 2))
    done: dict[int, tuple] = {}
    tm = Timings()
    t_track = time.monotonic()
    video_done = 0.0
    for n, k in enumerate(order):
        a, b = windows[k]
        el_all = time.monotonic() - t_all
        if video_done > 0:
            rate = (time.monotonic() - t_track) / video_done          # wall seconds per video second
            if el_all + 1.25 * rate * (b - a) + 60 > budget:          # 60 s reserve for assembly + upload
                log(f"time budget: stopping after {len(done)}/{len(windows)} windows ({el_all:.0f}s elapsed)")
                break
        st = shuttle.ShuttleStream(meta, med, a, session=sh_sess)
        df, ag = process_window(video_path, meta, fit, det, st, a, b, timings=tm)
        tr = st.finish()
        tm.add("tracknet_infer_s", st.infer_s)
        video_done += b - a
        lo = windows[k - 1][1] if k > 0 else 0.0
        for _ in range(MAX_EXTENDS):          # long rally: the shuttle is already in play at the start
            if not _in_play_at_start(tr) or a - lo < 1.0:
                break
            a2 = max(lo, a - EXTEND_S)
            st2 = shuttle.ShuttleStream(meta, med, a2, session=sh_sess)
            df2, ag2 = process_window(video_path, meta, fit, det, st2, a2, a, timings=tm)
            pre = st2.finish()
            tm.add("tracknet_infer_s", st2.infer_s)
            video_done += a - a2
            tr = shuttle.ShuttleTrack(fps=tr.fps, t0=a2, xy=np.concatenate([pre.xy, tr.xy]), conf=np.concatenate([pre.conf, tr.conf]))
            df, ag, a = df2 + df, ag2 + ag, a2
            tm.add("extended", 1)
        windows[k] = (a, b)
        done[k] = (df, ag, tr)
        if n % 5 == 0 or n == len(order) - 1:
            el = time.monotonic() - t_track
            eta = el / video_done * (span - video_done)
            log(f"tracking {n + 1}/{len(windows)} windows: {video_done:.0f}/{span:.0f}s video in {el:.0f}s, "
                f"~{eta / 60:.1f} min left (decode {tm.get('decode_s', 0):.0f}s, detect {tm.get('detect_s', 0):.0f}s, "
                f"shuttle {tm.get('shuttle_s', 0):.0f}s, view {tm.get('view_s', 0):.0f}s)")
    t_p = time.monotonic() - t_track
    t_s = tm.get("shuttle_s", 0.0)
    keep = sorted(done)
    n_all = len(windows)
    windows = [windows[k] for k in keep]
    det_frames = sorted((f for k in keep for f in done[k][0]), key=lambda f: f[0])
    agree = sorted((x for k in keep for x in done[k][1]), key=lambda x: x[0])
    sh_parts = [done[k][2] for k in keep]
    coverage = (f"tracked {len(keep)} of {n_all} rally windows" + (" (time limit reached)" if len(keep) < n_all else "")
                + (f", {int(tm.get('extended', 0))} extended for long rallies" if tm.get("extended") else ""))
    log(coverage)
    inp = {**inp, "_coverage": coverage}
    stages["players"] = {"status": "ok", "seconds": round(t_p, 1), "metric": None}
    stages["shuttle"] = {"status": "ok", "seconds": round(t_s, 1), "metric": None}
    log("assembling report")
    sections = assemble(teaser, stages, inp, windows, det_frames, agree, sh_parts, fit, our_tap=our_tap)
    return _finish(teaser, stages, sections, t_all)


def assemble(teaser, stages, inp, windows, det_frames, agree, sh_parts, fit, our_tap=None) -> dict | None:
    """Everything after the GPU: officials, tracks, teams, rallies, hits, analytics, overlay.
    Pure given its inputs, so it is tested on saved stage outputs."""
    points = teaser["score"]["points"]
    spots = players.static_spots(det_frames)
    det_frames = players.remove_officials(det_frames, spots)
    tracks = players.track(det_frames)
    four = np.mean([len(d) == 4 for _, d in det_frames]) if det_frames else 0
    if not tracks:
        stages["players"].update(status="gated", metric="no players tracked on court")
        return None
    centres, _ = players.team_colours(tracks)
    coached_c = _coached_centre(centres, our_tap, tracks)
    teams = players.teams_by_side(tracks, centres, coached_c, _game_of(points))
    pid, pid_level = A.player_ids(tracks, teams)
    stages["players"]["metric"] = (f"all 4 players found in {round(100 * four)}% of sampled frames; "
                                   f"{len(spots)} officials' spots removed; teams from the half each colour played in")

    view_ok = _view_ok(agree)
    at = _players_at(tracks, det_frames)
    all_rallies, vis_share = [], []
    for (a, b), st in zip(windows, sh_parts):
        vis_share.append(float(st.visible().mean()) if len(st.xy) else 0.0)
        pts = [p for p in points if p["t"] is not None and a <= p["t"] <= b + 0.5]
        rs = R.segment_rallies(pts, st.visible(), st.fps, st.t0, view_ok)
        for r in rs:
            if r.excluded or r.t_start is None:
                continue
            fa, fb = int((r.t_start - st.t0) * st.fps), int((r.t_end - st.t0) * st.fps)
            r.hits = R.attribute(R.detect_hits(st.xy, st.fps, st.t0, fa, fb), st.xy, st.fps, st.t0, at)
            R.classify(r.hits)
            r.server = _server_of(points, r)
            r.landing = R.landing_point(st.xy, st.fps, fa, min(len(st.xy) - 1, fb + int(st.fps)), fit, lambda p: True)
        all_rallies += rs
    for i, r in enumerate(all_rallies):
        r.id = i + 1
    tracked = [r for r in all_rallies if not r.excluded]
    vs = float(np.mean(vis_share)) if vis_share else 0.0
    stages["shuttle"].update(status="ok" if vs > 0.3 else "gated",
                             metric=f"shuttle seen in {round(100 * vs)}% of rally-window frames; {inp.get('_coverage', '')}".rstrip("; "))
    stages["rallies"] = {"status": "ok" if len(tracked) >= A.MIN_RALLIES else "gated", "seconds": 0.0,
                         "metric": f"{len(tracked)} of {len(all_rallies)} scoreboard points matched to a tracked rally"}

    # Teams never cross the net within a game: a hit's team comes from its side; the track
    # only decides which partner (1 or 2). A box from the other half can't flip the team.
    game_of = _game_of(points)
    side_team = {}
    for tr in tracks:
        if tr.id in teams:
            far = np.median([d.court[1] for d in tr.dets]) < 6.70
            side_team.setdefault((game_of(tr.dets[0].t), far), []).append(teams[tr.id])
    side_team = {k: max(set(v), key=v.count) for k, v in side_team.items()}
    hit_pid = {}
    for r in tracked:
        srv = getattr(r, "server", None)
        if r.hits and srv:
            first_team = side_team.get((r.game, r.hits[0].side == "far"))
            if first_team and first_team != srv and r.hits[0].kind == "serve":
                r.hits[0].kind = "other"      # the serve itself wasn't seen; this is the return
                r.inferred_serve = True
        for hgt in r.hits:
            team = side_team.get((r.game, hgt.side == "far"))
            base = pid.get(hgt.hitter)
            if team and base:
                hit_pid[id(hgt)] = base if base[0] == team else team + base[1]
                if base[0] != team:
                    hgt.conf = "Low"
    mov = A.movement(tracks, pid)
    shots = A.shot_section(tracked, pid, hit_pid) if stages["shuttle"]["status"] == "ok" else []
    cards = A.player_cards(mov, shots, tracked, pid_level)
    fmt = teaser.get("format") or inp["format"]   # corrected by the teaser if the scores disagreed
    labels = {k: v["label"] for k, v in inp["teams"].items()}
    f_ins, f_plan = A.full_insights(tracked, shots, cards, inp.get("coached", "T"), labels)
    from .teaser import points_from_reader
    _, sb_plan = scoreboard_insights(points_from_reader(points), Format(fmt["points_per_game"], fmt["cap"], fmt["games_to_win"]),
                                     inp.get("coached", "T"), labels)
    return {
        "rallies": A.rally_section(all_rallies),
        "players": cards or None,
        "heatmaps": {"positions": A.heat_cells(mov), "rally_ends": A.rally_end_points(tracked)},
        "shots": shots or None,
        "targeting": A.targeting(shots, tracked) if shots else None,
        "insights_full": f_ins,
        "plan": sb_plan + f_plan,
        "overlay": _overlay(tracks, pid, teams, sh_parts, inp.get("overlay_put_url")),
    }


def _finish(teaser: dict, stages: dict, sections: dict | None, t_all: float) -> dict:
    doc = json.loads(json.dumps(teaser))
    doc["job"]["stage"] = "full"
    doc["quality"]["stages"] = stages
    doc["locked"] = []
    if sections:
        for k in ("rallies", "players", "heatmaps", "shots", "targeting", "plan", "overlay"):
            doc[k] = sections[k]
        doc["insights"] = doc["insights"] + sections["insights_full"]
    errs = validate(doc)
    if errs:
        raise ValueError("full report failed contract validation: " + "; ".join(errs[:5]))
    doc["quality"]["stages"]["total"] = {"status": "ok", "seconds": round(time.monotonic() - t_all, 1), "metric": None}
    return doc


def _server_of(points, rally):
    """Who served this rally: the score point carries it (rally-point rule: the previous point's
    winner serves; unknown at a game's first point)."""
    return (rally.point or {}).get("server")


def _game_of(points):
    """Game number at time t: the game of the next visible score change."""
    ts = [(p["t"], p["game"]) for p in points if p.get("t") is not None]

    def g(t):
        for tt, gg in ts:
            if tt >= t:
                return gg
        return ts[-1][1] if ts else 1
    return g


def _source(inp, meta):
    return {"kind": "upload", "ref": inp.get("object_key") or "upload", "duration_s": meta["duration_s"],
            "fps": meta["fps"], "width": meta["width"], "height": meta["height"]}


def _coached_centre(centres, our_tap, tracks) -> int:
    """Which shirt colour is ours: the player the user tapped, else colour cluster 0 (Low conf)."""
    if our_tap:
        t, x, y = our_tap["t"], our_tap["x"], our_tap["y"]
        best = None
        for tr in tracks:
            for d in tr.dets:
                if abs(d.t - t) < 0.3:
                    x1, y1, x2, y2 = d.box[:4]
                    if x1 <= x <= x2 and y1 <= y <= y2 and not np.isnan(d.colour).any():
                        best = d.colour
        if best is not None:
            return int(np.argmin(np.linalg.norm(centres - best, axis=1)))
    return 0


def _view_ok(agree):
    arr = np.array(agree) if agree else np.zeros((0, 2))

    def ok(a, b):
        sel = arr[(arr[:, 0] >= a - 1) & (arr[:, 0] <= b + 1)] if len(arr) else arr
        return True if not len(sel) else float(np.min(sel[:, 1])) >= VIEW_OK
    return ok


def _players_at(tracks, det_frames):
    by_t = {}
    for tr in tracks:
        for d in tr.dets:
            by_t.setdefault(round(d.t, 2), []).append((tr.id, d.box, d.court))
    ts = np.array(sorted(by_t))

    def at(t):
        if not len(ts):
            return []
        i = int(np.argmin(np.abs(ts - t)))
        return by_t[ts[i]] if abs(ts[i] - t) <= 0.15 else []
    return at


def overlay_data(tracks, pid, teams, sh_parts) -> dict:
    """Per-frame boxes (10 fps) + shuttle points (30 fps) for drawing in the browser."""
    data = {"players": [], "shuttle": []}
    for tr in tracks:
        p = pid.get(tr.id)
        if not p:
            continue
        data["players"].append({"id": p, "team": teams.get(tr.id),
                                "f": [[round(d.t, 2)] + [int(v) for v in d.box[:4]] for d in tr.dets]})
    for st in sh_parts:
        for i, (x, y) in enumerate(st.xy):
            if not np.isnan(x):
                data["shuttle"].append([round(st.t0 + i / st.fps, 3), int(x), int(y)])
    return data


def _overlay(tracks, pid, teams, sh_parts, put_url):
    if not put_url:
        return None
    body = json.dumps(overlay_data(tracks, pid, teams, sh_parts), separators=(",", ":")).encode()
    req = urllib.request.Request(put_url, data=body, method="PUT", headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=60).read()
    return {"tracks_url": "overlay", "fps": PLAYER_FPS}


def bench(*, video_path: str, meta: dict, t0: float | None = None, dur: float = 60.0) -> dict:
    """~1-2 min diagnostic: court fit + one window of the real tracking pass, per-part timings
    and the execution providers actually used. Answers 'why is the full run slow?'."""
    out = {}
    t = time.monotonic()
    lay = scoreboard_reader.locate(video_path, meta)
    excl = []
    if lay:
        x, y, w, h = lay.roi
        excl = [(max(0, x - 3 * w), max(0, y - h // 2), 4 * w + 20, 2 * h + 40)]
    bg = court.background(video_path, meta["duration_s"], meta["width"], meta["height"])
    fit = court.fit(bg, exclude=excl)
    out["court_s"] = round(time.monotonic() - t, 1)
    out["court_fit_px"] = fit.inlier_px if fit else None
    if fit is None:
        return out
    det = players.Detector()
    sh_sess = shuttle._session("tracknet.onnx")
    out["providers"] = {"detector": shuttle.session_providers(det.sess), "tracknet": shuttle.session_providers(sh_sess)}
    t = time.monotonic()
    med = shuttle.median_background(video_path, meta["duration_s"], n=31)
    out["background_s"] = round(time.monotonic() - t, 1)
    t0 = t0 if t0 is not None else meta["duration_s"] * 0.4
    tm = Timings()
    st = shuttle.ShuttleStream(meta, med, t0, session=sh_sess)
    t = time.monotonic()
    df, ag = process_window(video_path, meta, fit, det, st, t0, t0 + dur, timings=tm)
    tr = st.finish()
    wall = time.monotonic() - t
    n = max(1, int(tm["frames"]))
    out.update({"window_s": dur, "frames": n, "wall_s": round(wall, 1),
                "ms_per_frame": {k: round(1000 * tm.get(k, 0) / n, 2) for k in ("decode_s", "shuttle_s", "detect_s", "view_s")},
                "tracknet_infer_ms_per_frame": round(1000 * st.infer_s / n, 2),
                "shuttle_seen_pct": round(100 * float(tr.visible().mean()), 1),
                "players_per_frame": round(float(np.mean([len(d) for _, d in df])), 2) if df else 0,
                "realtime_factor": round(dur / wall, 2)})
    return out
