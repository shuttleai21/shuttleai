"""F1 court mapping: image <-> court metres via a homography fitted to the painted lines.

Court frame (metres): x across the court 0..6.10 (doubles sidelines), y along it 0..13.40,
y=0 is the FAR baseline (top of the image), net at y=6.70. Works when the near baseline is
out of frame (common with low tripod cameras): any 2 lengthwise + 2 crosswise lines fix it.

Method: player-free background (per-pixel median over frames across the match) -> white-line
mask -> Hough segments -> long line hypotheses -> every (2 crosswise x 2 lengthwise) choice,
matched to every pair of model lines, gives a homography -> score = share of projected model
line pixels that land on the white mask (minus a penalty for model lines landing off-mask) ->
best one, refined with all inlier line points. Deterministic; no learned model.
"""
from __future__ import annotations

import itertools
import subprocess
from dataclasses import dataclass

import cv2
import numpy as np

W_D, L = 6.10, 13.40
X_LINES = {"doubles_left": 0.0, "singles_left": 0.46, "centre": 3.05, "singles_right": 5.64, "doubles_right": 6.10}
Y_LINES = {"far_baseline": 0.0, "far_long_doubles": 0.76, "far_short": 4.72, "near_short": 8.68,
           "near_long_doubles": 12.64, "near_baseline": 13.40}
NET_Y = 6.70

# Painted segments of the model (for scoring and drawing): (x0, y0, x1, y1) in metres.
MODEL_SEGMENTS = (
    [(x, 0.0, x, L) for k, x in X_LINES.items() if k != "centre"]
    + [(3.05, 0.0, 3.05, 4.72), (3.05, 8.68, 3.05, L)]
    + [(0.0, y, W_D, y) for y in Y_LINES.values()]
)


@dataclass
class CourtFit:
    H: np.ndarray            # court metres -> image pixels
    Hinv: np.ndarray         # image pixels -> court metres
    score: float             # share of visible model line pixels on painted lines
    inlier_px: float         # median distance (px) of line pixels to the fitted model
    visible: dict            # which model lines are inside the frame

    def to_court(self, pts):
        p = cv2.perspectiveTransform(np.asarray(pts, np.float32).reshape(-1, 1, 2), self.Hinv)
        return p.reshape(-1, 2)

    def to_image(self, pts):
        p = cv2.perspectiveTransform(np.asarray(pts, np.float32).reshape(-1, 1, 2), self.H)
        return p.reshape(-1, 2)

    def keypoints(self) -> dict:
        """Named line intersections (golden court.json uses the same names)."""
        out = {}
        for (xn, x), (yn, y) in itertools.product(X_LINES.items(), Y_LINES.items()):
            if xn == "centre" and yn in ("far_baseline", "far_long_doubles", "near_long_doubles", "near_baseline"):
                continue
            out[f"{xn}x{yn}"] = self.to_image([(x, y)])[0].tolist()
        return out


# ---------------- background + line mask ----------------

def background(path: str, duration_s: float, w: int, h: int, n: int = 31) -> np.ndarray:
    frames = []
    for i in range(n):
        t = duration_s * (i + 0.5) / n
        b = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", path, "-frames:v", "1",
                            "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], capture_output=True).stdout
        if len(b) == w * h * 3:
            frames.append(np.frombuffer(b, np.uint8).reshape(h, w, 3))
    return np.median(np.stack(frames), axis=0).astype(np.uint8)


def line_mask(img: np.ndarray) -> np.ndarray:
    """Court paint: thin strokes brighter and/or greyer than the floor right around them.
    Relative to a local background, so faint far lines (1-2 px, blurred) still show."""
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV).astype(np.int16)
    s, v = hsv[..., 1], hsv[..., 2]
    k = (17, 17)
    v_bg = cv2.medianBlur(v.astype(np.uint8), 17).astype(np.int16)
    s_bg = cv2.medianBlur(s.astype(np.uint8), 17).astype(np.int16)
    brighter, greyer = v - v_bg, s_bg - s
    m = (((brighter > 22) & (s < 90)) | ((brighter > 8) & (greyer > 18))).astype(np.uint8) * 255
    return cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))


def floor_mask(img: np.ndarray) -> np.ndarray:
    """The playing surface: the dominant colour of the lower frame, as one filled region.
    Lines inside it are kept; walls, banners, the net tape and overlays are not."""
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    h = img.shape[0]
    low = hsv[int(h * 0.6):]
    hue, sat = np.median(low[..., 0]), np.median(low[..., 1])
    dh = np.abs(hsv[..., 0].astype(np.int16) - int(hue))
    dh = np.minimum(dh, 180 - dh)
    val = np.median(low[..., 2])
    m = ((dh < 10) & (np.abs(hsv[..., 1].astype(np.int16) - int(sat)) < 60)
         & (np.abs(hsv[..., 2].astype(np.int16) - int(val)) < 45)).astype(np.uint8) * 255
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (25, 25)))
    n, lab, st, _ = cv2.connectedComponentsWithStats(m)
    if n <= 1:
        return np.full(m.shape, 255, np.uint8)
    big = 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))
    m = (lab == big).astype(np.uint8) * 255
    # fill holes (players, line gaps) so lines on the floor stay inside
    cs, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    filled = np.zeros_like(m)
    cv2.drawContours(filled, cs, -1, 255, -1)
    return cv2.dilate(filled, np.ones((7, 7), np.uint8))


# ---------------- hypotheses ----------------

def _lines(mask: np.ndarray):
    segs = cv2.HoughLinesP(mask, 1, np.pi / 360, threshold=60, minLineLength=60, maxLineGap=12)
    if segs is None:
        return [], []
    segs = segs.reshape(-1, 4).astype(np.float64)  # OpenCV 4: (N,1,4); OpenCV 5: (N,4)
    # merge collinear segments into infinite lines (rho, theta), weighted by length
    lines = []
    for x1, y1, x2, y2 in segs:
        theta = np.arctan2(x2 - x1, -(y2 - y1)) % np.pi  # normal angle
        rho = x1 * np.cos(theta) + y1 * np.sin(theta)
        ln = np.hypot(x2 - x1, y2 - y1)
        for l in lines:
            dth = min(abs(l[1] - theta), np.pi - abs(l[1] - theta))
            if dth < np.radians(2.0) and abs(l[0] - rho * (1 if abs(l[1] - theta) < np.pi / 2 else -1)) < 6:
                l[2] += ln
                break
        else:
            lines.append([rho, theta, ln])
    lines = [l for l in lines if l[2] > 120]
    # crosswise (near-horizontal in image) vs lengthwise (converging, steeper)
    horiz = [l for l in lines if abs(np.degrees(l[1]) - 90) < 12]
    other = [l for l in lines if abs(np.degrees(l[1]) - 90) >= 12]
    horiz.sort(key=lambda l: -l[2])
    other.sort(key=lambda l: -l[2])
    return horiz[:8], other[:8]


def _intersect(a, b):
    A = np.array([[np.cos(a[1]), np.sin(a[1])], [np.cos(b[1]), np.sin(b[1])]])
    if abs(np.linalg.det(A)) < 1e-6:
        return None
    return np.linalg.solve(A, np.array([a[0], b[0]]))


def _model_image(H, shape, thick=5):
    img = np.zeros(shape, np.uint8)
    for x0, y0, x1, y1 in MODEL_SEGMENTS:
        a, b = cv2.perspectiveTransform(np.array([[(x0, y0)], [(x1, y1)]], np.float32), H).reshape(-1, 2)
        if not (np.isfinite(a).all() and np.isfinite(b).all()):
            continue
        cv2.line(img, tuple(np.clip(a, -1e4, 1e4).astype(int)), tuple(np.clip(b, -1e4, 1e4).astype(int)), 255, thick)
    return img


def _score(H, mask_d, shape, evidence=None):
    """Precision (model lines on paint) x recall (long painted lines explained by the model)."""
    h, w = shape
    on = tot = 0
    for x0, y0, x1, y1 in MODEL_SEGMENTS:
        n = int(max(abs(x1 - x0), abs(y1 - y0)) * 40) + 2
        pts = np.stack([np.linspace(x0, x1, n), np.linspace(y0, y1, n)], 1).astype(np.float32)
        im = cv2.perspectiveTransform(pts.reshape(-1, 1, 2), H).reshape(-1, 2)
        ok = (im[:, 0] >= 0) & (im[:, 0] < w) & (im[:, 1] >= 0) & (im[:, 1] < h * 0.98)
        if not ok.any():
            continue
        xi, yi = im[ok, 0].astype(int), im[ok, 1].astype(int)
        on += mask_d[yi, xi].sum() / 255
        tot += ok.sum()
    prec = on / tot if tot > 200 else 0.0
    if evidence is None or prec == 0:
        return prec
    model = _model_image(H, shape)
    ev = evidence > 0
    rec = (model[ev] > 0).mean() if ev.any() else 0.0
    return prec * rec


def _plausible(H, w, h) -> bool:
    """Reject homographies no real broadcast/tripod view produces."""
    c = cv2.perspectiveTransform(np.array([[(0, 0)], [(W_D, 0)], [(0, NET_Y)], [(W_D, NET_Y)]], np.float32), H).reshape(-1, 2)
    fl, fr, nl, nr = c
    if not np.isfinite(c).all():
        return False
    far_w, net_w = fr[0] - fl[0], nr[0] - nl[0]
    if far_w < 0.20 * w or net_w < far_w * 0.98:            # far end narrower than the net line (perspective)
        return False
    if not (nl[1] > fl[1] + 0.04 * h and nr[1] > fr[1] + 0.04 * h):  # net is below the far baseline in the image
        return False
    if min(fl[1], fr[1]) < 0.15 * h or max(nl[1], nr[1]) > 1.6 * h:  # court sits in the frame, not on the overlay
        return False
    mid = (fl[0] + fr[0]) / 2
    return 0.1 * w < mid < 0.9 * w


def fit(img: np.ndarray, exclude: list[tuple[int, int, int, int]] | None = None) -> CourtFit | None:
    """exclude: screen regions to ignore (x, y, w, h), e.g. the score overlay found by the reader."""
    mask = cv2.bitwise_and(line_mask(img), floor_mask(img))
    for x, y, ww, hh in exclude or []:
        mask[max(0, y - 10):y + hh + 10, max(0, x - 10):x + ww + 10] = 0
    h, w = mask.shape
    mask_d = cv2.dilate(mask, np.ones((5, 5), np.uint8))
    horiz, other = _lines(mask)
    if len(horiz) < 2 or len(other) < 2:
        return None
    # evidence for recall: the detected long lines, drawn where the mask actually has paint
    evidence = np.zeros_like(mask)
    for rho, th, _ in horiz + other:
        c, s_ = np.cos(th), np.sin(th)
        p0 = np.array([c * rho, s_ * rho])
        d = np.array([-s_, c]) * 3000
        cv2.line(evidence, tuple((p0 - d).astype(int)), tuple((p0 + d).astype(int)), 255, 3)
    evidence = cv2.bitwise_and(evidence, mask)
    best = (0.0, None)
    ys, xs = list(Y_LINES.values()), list(X_LINES.values())
    for h1, h2 in itertools.combinations(horiz, 2):
        for o1, o2 in itertools.combinations(other, 2):
            # order image lines: crosswise top->bottom (far->near), lengthwise left->right
            hs = sorted([h1, h2], key=lambda l: _intersect(l, o1)[1] if _intersect(l, o1) is not None else 0)
            os_ = sorted([o1, o2], key=lambda l: _intersect(l, h1)[0] if _intersect(l, h1) is not None else 0)
            img_pts = [_intersect(a, b) for a in hs for b in os_]
            if any(p is None for p in img_pts):
                continue
            src_img = np.array(img_pts, np.float32)
            for ya, yb in itertools.combinations(ys, 2):
                for xa, xb in itertools.combinations(xs, 2):
                    if xb - xa < 1.0:
                        continue
                    dst = np.array([(xa, ya), (xb, ya), (xa, yb), (xb, yb)], np.float32)
                    H = cv2.getPerspectiveTransform(dst, src_img)
                    if not _plausible(H, w, h):
                        continue
                    sc = _score(H, mask_d, (h, w), evidence)
                    if sc > best[0]:
                        best = (sc, H)
    if best[1] is None:
        return None
    H = _refine(best[1], mask, (h, w))
    vis = {}
    for name, (x0, y0, x1, y1) in zip([f"seg{i}" for i in range(len(MODEL_SEGMENTS))], MODEL_SEGMENTS):
        im = cv2.perspectiveTransform(np.array([[(x0, y0)], [(x1, y1)]], np.float32), H).reshape(-1, 2)
        vis[name] = bool(((im[:, 1] >= 0) & (im[:, 1] < h)).any())
    ys_, xs_ = np.nonzero(mask)
    pts = np.stack([xs_, ys_], 1).astype(np.float32)
    dist = _model_distance(H, pts)
    inl = float(np.median(dist[dist < 8])) if (dist < 8).any() else 99.0
    return CourtFit(H=H, Hinv=np.linalg.inv(H), score=round(best[0], 3), inlier_px=round(inl, 2), visible=vis)


def _refine(H0, mask, shape, iters=3):
    """Least squares on point-to-line distance: every paint pixel near a model line pulls that line."""
    from scipy.optimize import least_squares
    ys_, xs_ = np.nonzero(mask)
    pts = np.stack([xs_, ys_], 1).astype(np.float64)
    if len(pts) > 20000:
        pts = pts[np.random.default_rng(0).choice(len(pts), 20000, replace=False)]
    segs = np.array(MODEL_SEGMENTS, np.float64)
    H = H0 / H0[2, 2]
    for tol in (10, 6, 4)[:iters]:
        d, idx = _nearest_segment(H, pts, segs)
        sel = d < tol
        if sel.sum() < 200:
            break
        P, S = pts[sel], segs[idx[sel]]

        def resid(h8):
            Hh = np.append(h8, 1.0).reshape(3, 3)
            a = _proj(Hh, S[:, :2]); b = _proj(Hh, S[:, 2:])
            ab = b - a
            n = np.stack([-ab[:, 1], ab[:, 0]], 1)
            n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9)
            return np.sum((P - a) * n, axis=1)

        r = least_squares(resid, H.ravel()[:8], loss="soft_l1", f_scale=2.0)
        H = np.append(r.x, 1.0).reshape(3, 3)
    return H


def _proj(H, xy):
    p = np.c_[xy, np.ones(len(xy))] @ H.T
    return p[:, :2] / p[:, 2:3]


def _nearest_segment(H, pts, segs):
    a = _proj(H, segs[:, :2]); b = _proj(H, segs[:, 2:])
    best_d = np.full(len(pts), np.inf); best_i = np.zeros(len(pts), int)
    for i in range(len(segs)):
        ab = b[i] - a[i]
        t = np.clip(((pts - a[i]) @ ab) / max(ab @ ab, 1e-9), 0, 1)
        dd = np.linalg.norm(pts - (a[i] + t[:, None] * ab), axis=1)
        m = dd < best_d
        best_d[m], best_i[m] = dd[m], i
    return best_d, best_i


def _model_distance(H, pts):
    """Pixel distance from each line pixel to the nearest projected model line."""
    d = np.full(len(pts), 1e9)
    for x0, y0, x1, y1 in MODEL_SEGMENTS:
        a, b = cv2.perspectiveTransform(np.array([[(x0, y0)], [(x1, y1)]], np.float32), H).reshape(-1, 2)
        ab = b - a
        t = np.clip(((pts - a) @ ab) / max(ab @ ab, 1e-9), 0, 1)
        proj = a + t[:, None] * ab
        d = np.minimum(d, np.linalg.norm(pts - proj, axis=1))
    return d


def draw(img: np.ndarray, fit_: CourtFit, colour=(0, 255, 255)) -> np.ndarray:
    out = img.copy()
    for x0, y0, x1, y1 in MODEL_SEGMENTS:
        a, b = fit_.to_image([(x0, y0), (x1, y1)])
        cv2.line(out, tuple(np.int32(a)), tuple(np.int32(b)), colour, 1, cv2.LINE_AA)
    a, b = fit_.to_image([(0, NET_Y), (W_D, NET_Y)])
    cv2.line(out, tuple(np.int32(a)), tuple(np.int32(b)), (0, 0, 255), 1, cv2.LINE_AA)
    return out


def view_agreement(frame: np.ndarray, fit_: CourtFit, mask_d_cache: dict | None = None) -> float:
    """How well this frame's paint matches the fitted court (0..1): share of the projected
    crosswise + centre lines that land on paint. Drops when the broadcast cuts away, zooms,
    or shrinks the picture for an advert. Players hide some paint, so ~0.4+ is normal play."""
    m = cv2.dilate(line_mask(frame), np.ones((5, 5), np.uint8))
    return _score(fit_.H, m, m.shape)
