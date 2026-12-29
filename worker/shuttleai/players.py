"""F2 players: detect people, keep those standing on the court, track them, assign teams.

- Detector: YOLOX-m (ONNX export from OpenMMLab via rtmlib, Apache-2.0); NMS is inside the model.
- On-court filter: bottom-centre of the box (feet) mapped to court metres through the F1
  homography; inside the court +/- a margin. Removes umpire, line judges, coaches, crowd.
- Tracking: per frame, Hungarian assignment on court-metre distance to the last position of
  each track, gated by a running speed limit. Tracks that go unmatched for > 2 s close.
- Teams: torso colour (Lab) clustered into two groups over the whole match; the coached
  team's colour comes from one tap on a frame (or, when absent, the side its scoreboard row
  serves from is unknown, so the team mapping is reported as Low confidence).
- Boxes cut by the frame edge (near players' feet often are) are kept for presence but their
  feet are flagged 'clipped' and excluded from distance/speed.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np
from scipy.optimize import linear_sum_assignment

from .court import CourtFit, L, W_D

MODELS = Path(os.environ.get("SHUTTLEAI_MODELS", "/models"))
DET_FILE = "rtmlib/yolox_m_8xb8-300e_humanart-c2c7a14a.onnx"


class Detector:
    def __init__(self, providers=None):
        import onnxruntime as ort
        from .shuttle import providers as default_providers
        from .shuttle import make_session
        self.sess = make_session(MODELS / DET_FILE, providers or default_providers())

    def __call__(self, img: np.ndarray, thr: float = 0.35) -> np.ndarray:
        """img BGR -> (N, 5) boxes x1,y1,x2,y2,score for people."""
        size = 640
        h, w = img.shape[:2]
        r = min(size / h, size / w)
        pad = np.full((size, size, 3), 114, np.uint8)
        rs = cv2.resize(img, (int(w * r), int(h * r)))
        pad[:rs.shape[0], :rs.shape[1]] = rs
        dets, labels = self.sess.run(None, {"input": pad.transpose(2, 0, 1)[None].astype(np.float32)})
        d, lab = dets[0], labels[0]
        d = d[(d[:, 4] > thr) & (lab == 0)].copy()
        d[:, :4] /= r
        return d


@dataclass
class Det:
    t: float
    box: np.ndarray          # x1 y1 x2 y2 score (image px)
    court: np.ndarray        # feet in court metres
    clipped: bool            # feet cut by the frame edge
    colour: np.ndarray       # torso Lab mean


def on_court(dets: np.ndarray, fit: CourtFit, frame_h: int, margin_x=1.2, margin_y=(1.5, 2.5)) -> list[tuple[np.ndarray, np.ndarray, bool]]:
    if not len(dets):
        return []
    feet = np.stack([(dets[:, 0] + dets[:, 2]) / 2, dets[:, 3]], 1)
    cm = fit.to_court(feet)
    keep = []
    for d, c in zip(dets, cm):
        clipped = d[3] > frame_h - 4
        if -margin_x <= c[0] <= W_D + margin_x and -margin_y[0] <= c[1] <= L + margin_y[1]:
            keep.append((d, c, bool(clipped)))
    # drop partial duplicates: a box mostly inside a bigger one (occluded halves of one player)
    keep.sort(key=lambda k: -(k[0][2] - k[0][0]) * (k[0][3] - k[0][1]))
    out = []
    for d, c, cl in keep:
        inside = False
        for o, _, _ in out:
            ix = max(0, min(d[2], o[2]) - max(d[0], o[0])) * max(0, min(d[3], o[3]) - max(d[1], o[1]))
            if ix > 0.7 * (d[2] - d[0]) * (d[3] - d[1]):
                inside = True
                break
        if not inside:
            out.append((d, c, cl))
    return out


def torso_colour(img: np.ndarray, box: np.ndarray) -> np.ndarray:
    x1, y1, x2, y2 = box[:4].astype(int)
    h, w = y2 - y1, x2 - x1
    crop = img[max(0, y1 + int(0.22 * h)):max(0, y1 + int(0.50 * h)), max(0, x1 + int(0.25 * w)):max(0, x2 - int(0.25 * w))]
    if crop.size == 0:
        return np.array([np.nan] * 3)
    lab = cv2.cvtColor(crop, cv2.COLOR_BGR2LAB).reshape(-1, 3).astype(np.float32)
    return np.median(lab, axis=0)


def static_spots(det_frames, cell=0.5, min_share=0.35) -> list[np.ndarray]:
    """Officials (line judges, service judge) stand in the same spot all match: court cells
    occupied in a large share of frames. Players move, so no single cell holds them that long."""
    n = max(1, len(det_frames))
    occ: dict = {}
    for _, dets in det_frames:
        seen = set()
        for d in dets:
            k = (int(np.floor(d.court[0] / cell)), int(np.floor(d.court[1] / cell)))
            if k not in seen:
                occ[k] = occ.get(k, 0) + 1
                seen.add(k)
    # merge each hot cell with its neighbours so a judge shifting weight still counts
    hot = []
    for (i, j), c in occ.items():
        cx, cy = (i + 0.5) * cell, (j + 0.5) * cell
        edge = cx < 0.5 or cx > W_D - 0.5 or cy < 0.5 or cy > L - 0.5   # officials stand on/outside the lines
        tot = sum(occ.get((i + a, j + b), 0) for a in (-1, 0, 1) for b in (-1, 0, 1))
        if edge and tot / n >= min_share:
            hot.append(np.array([(i + 0.5) * cell, (j + 0.5) * cell]))
    return hot


def remove_officials(det_frames, spots, radius=0.8, per_side=2, net_y=6.70):
    out = []
    for t, dets in det_frames:
        keep = [d for d in dets if all(np.linalg.norm(d.court - s) > radius for s in spots)]
        far = sorted([d for d in keep if d.court[1] < net_y], key=lambda d: -d.box[4])[:per_side]
        near = sorted([d for d in keep if d.court[1] >= net_y], key=lambda d: -d.box[4])[:per_side]
        out.append((t, far + near))
    return out


@dataclass
class Track:
    id: int
    dets: list = field(default_factory=list)
    last_t: float = 0.0

    @property
    def pos(self):
        return self.dets[-1].court


def track(det_frames: list[tuple[float, list[Det]]], max_gap_s: float = 2.0, max_speed: float = 9.0) -> list[Track]:
    """det_frames: [(t, [Det, ...]), ...] in time order."""
    tracks: list[Track] = []
    live: list[Track] = []
    nid = 0
    for t, dets in det_frames:
        live = [tr for tr in live if t - tr.last_t <= max_gap_s]
        if live and dets:
            C = np.array([[np.linalg.norm(d.court - tr.pos) for d in dets] for tr in live])
            gate = np.array([[max_speed * (t - tr.last_t) + 0.8 for _ in dets] for tr in live])
            C_g = np.where(C <= gate, C, 1e6)
            r, c = linear_sum_assignment(C_g)
            used = set()
            for i, j in zip(r, c):
                if C_g[i, j] < 1e6:
                    live[i].dets.append(dets[j]); live[i].last_t = t; used.add(j)
            rest = [d for j, d in enumerate(dets) if j not in used]
        else:
            rest = dets
        for d in rest:
            tr = Track(id=nid, dets=[d], last_t=t); nid += 1
            tracks.append(tr); live.append(tr)
    return [tr for tr in tracks if len(tr.dets) >= 3]


def team_colours(tracks: list[Track]) -> tuple[np.ndarray, np.ndarray]:
    """Two shirt-colour centres (Lab) from all on-court detections, by 2-means."""
    X = np.array([d.colour for tr in tracks for d in tr.dets if not np.isnan(d.colour).any()], np.float32)
    crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 50, 0.5)
    _, lab, centres = cv2.kmeans(X, 2, None, crit, 5, cv2.KMEANS_PP_CENTERS)
    return centres, lab.ravel()


def assign_teams(tracks: list[Track], centres: np.ndarray, coached_centre: int) -> dict[int, str]:
    """Track id -> 'T' or 'O' by majority shirt colour."""
    out = {}
    for tr in tracks:
        cols = np.array([d.colour for d in tr.dets if not np.isnan(d.colour).any()])
        if not len(cols):
            continue
        dist = np.linalg.norm(cols[:, None, :] - centres[None], axis=2)
        k = np.bincount(dist.argmin(1), minlength=2).argmax()
        out[tr.id] = "T" if k == coached_centre else "O"
    return out


def teams_by_side(tracks: list[Track], centres: np.ndarray, coached_centre: int, game_of) -> dict[int, str]:
    """Teams never cross the net within a game. Per game, the shirt colour seen most on the far
    half decides which team is there; each track then takes the team of the half it played in.
    Far players are small and shadowed, so this beats a per-track colour vote."""
    far_votes: dict[int, list] = {}
    for tr in tracks:
        for d in tr.dets:
            if d.court[1] < 6.70 and not np.isnan(d.colour).any():
                k = int(np.argmin(np.linalg.norm(centres - d.colour, axis=1)))
                far_votes.setdefault(game_of(d.t), []).append(k)
    far_team = {g: ("T" if np.bincount(v, minlength=2).argmax() == coached_centre else "O") for g, v in far_votes.items()}
    out = {}
    for tr in tracks:
        g = game_of(tr.dets[len(tr.dets) // 2].t)
        if g not in far_team:
            continue
        far = np.median([d.court[1] for d in tr.dets]) < 6.70
        out[tr.id] = far_team[g] if far else ("O" if far_team[g] == "T" else "T")
    return out
