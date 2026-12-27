"""Stage 0: read the broadcast score overlay from the video itself (CPU only).

Pipeline
  1. locate   - find small high-contrast "score boxes" on ~30 sampled frames; keep
                positions that recur and pair up (two teams, same column).
  2. sample   - crop the overlay region once per second via ffmpeg (any codec,
                AV1 included; OpenCV's bundled decoder cannot do AV1).
  3. glyphs   - split each box into digit glyphs; cluster identical glyph shapes
                across the whole video (an overlay uses one font).
  4. learn    - name the clusters from the score sequence itself: within a box the
                units digit steps d -> d+1, so the most common successor of each
                cluster gives the digit cycle; the tens glyph of two-digit scores
                anchors it at 1. A font-template k-NN is only the fallback.
  5. decode   - per second, (game column, top, bottom) or hidden; debounce; emit
                score changes. Columns: overlays that keep finished games on screen
                add a column per game; others reset to 0-0 (both handled).

Only digits are read. Player names on the overlay are never OCR'd or stored.
"""
from __future__ import annotations

import subprocess
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

TEMPLATES = Path(__file__).with_name("digit_templates.npz")
GW, GH = 16, 24  # normalised glyph size


# ---------- frames ----------

def _frame(path: str, t: float, w: int, h: int) -> np.ndarray | None:
    b = subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", path, "-frames:v", "1",
         "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], capture_output=True).stdout
    return np.frombuffer(b, np.uint8).reshape(h, w, 3) if len(b) == w * h * 3 else None


def _crops_1fps(path: str, roi: tuple[int, int, int, int], duration: float):
    """Yield (t, crop) at 1 fps for the ROI, decoding once with ffmpeg."""
    x, y, w, h = roi
    proc = subprocess.Popen(
        ["ffmpeg", "-loglevel", "error", "-i", path, "-vf", f"fps=1,crop={w}:{h}:{x}:{y}",
         "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], stdout=subprocess.PIPE)
    n = w * h * 3
    t = 0
    while True:
        b = proc.stdout.read(n)
        if len(b) < n:
            break
        yield t, np.frombuffer(b, np.uint8).reshape(h, w, 3)
        t += 1
    proc.wait()


# ---------- boxes ----------

def _find_boxes(f: np.ndarray):
    g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
    H = g.shape[0]
    out = []
    for dark in (True, False):
        m = cv2.threshold(g, 60, 255, cv2.THRESH_BINARY_INV)[1] if dark else cv2.threshold(g, 200, 255, cv2.THRESH_BINARY)[1]
        cs, _ = cv2.findContours(m, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        for c in cs:
            x, y, w, h = cv2.boundingRect(c)
            if not (0.022 * H <= h <= 0.09 * H and 0.6 < w / h < 1.8):
                continue
            if cv2.contourArea(c) / (w * h) < 0.75:
                continue
            inner = g[y + 2:y + h - 2, x + 2:x + w - 2]
            ink = (inner > 150).mean() if dark else (inner < 100).mean()
            if 0.05 < ink < 0.6:
                out.append((x, y, w, h, dark))
    return out


@dataclass
class Layout:
    columns: list[tuple[tuple[int, int, int, int], tuple[int, int, int, int]]]  # (top box, bottom box) per column, left->right
    roi: tuple[int, int, int, int]
    seen_frac: float


def locate(path: str, meta: dict, samples: int = 31) -> Layout | None:
    w, h, dur = meta["width"], meta["height"], meta["duration_s"]
    q = 4
    seen = Counter()
    size: dict = {}
    frames_ok = 0
    for i in range(samples):
        f = _frame(path, dur * (i + 0.5) / samples, w, h)
        if f is None:
            continue
        frames_ok += 1
        for (x, y, bw, bh, dark) in _find_boxes(f):
            k = (round(x / q) * q, round(y / q) * q, dark)
            seen[k] += 1
            size[k] = (x, y, bw, bh)
    keep = [k for k, n in seen.items() if n >= max(3, 0.15 * frames_ok)]
    # pair boxes sharing a column (same x, same polarity), stacked vertically
    pairs = []
    for a in keep:
        for b in keep:
            if a is b or a[2] != b[2] or abs(a[0] - b[0]) > q or b[1] <= a[1]:
                continue
            ax, ay, aw, ah = size[a]
            bx, by, bw, bh = size[b]
            if 0.9 * ah < by - ay < 4 * ah and abs(ah - bh) <= 3:
                pairs.append((size[a], size[b], min(seen[a], seen[b])))
    if not pairs:
        return None
    # one row-pair geometry: keep pairs with the modal top-y
    top_y = Counter(round(p[0][1] / q) for p in pairs).most_common(1)[0][0]
    cols = sorted([p for p in pairs if round(p[0][1] / q) == top_y], key=lambda p: p[0][0])
    columns = [(p[0], p[1]) for p in cols]
    xs = [b[0] for c in columns for b in c]
    ys = [b[1] for c in columns for b in c]
    x2 = [b[0] + b[2] for c in columns for b in c]
    y2 = [b[1] + b[3] for c in columns for b in c]
    pad = 4
    # even offsets and sizes: ffmpeg rounds yuv420 crops to even, which would
    # silently misalign every raw frame after the first.
    x0, y0 = max(0, min(xs) - pad) // 2 * 2, max(0, min(ys) - pad) // 2 * 2
    cw = (min(w, max(x2) + pad) - x0 + 1) // 2 * 2
    ch = (min(h, max(y2) + pad) - y0 + 1) // 2 * 2
    roi = (x0, y0, min(cw, w - x0), min(ch, h - y0))
    return Layout(columns, roi, max(p[2] for p in cols) / max(1, frames_ok))


# ---------- glyphs ----------

def _glyphs(box: np.ndarray, dark: bool = True):
    g = cv2.cvtColor(box, cv2.COLOR_BGR2GRAY)
    if np.median(g) < 128:
        g = 255 - g
    b = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
    h, w = b.shape
    n, lab, st, _ = cv2.connectedComponentsWithStats(255 - b)
    out = []
    for i in range(1, n):
        x, y, ww, hh, a = st[i]
        if hh < 0.35 * h or hh > 0.9 * h or a < 12 or x == 0 or y == 0 or x + ww >= w or y + hh >= h:
            continue
        out.append((x, _norm(lab[y:y + hh, x:x + ww] == i)))
    return [v for _, v in sorted(out, key=lambda t: t[0]) if v is not None]


def _norm(ink: np.ndarray):
    ys, xs = np.where(ink)
    if len(xs) < 5:
        return None
    ink = ink[ys.min():ys.max() + 1, xs.min():xs.max() + 1].astype(np.float32)
    h, w = ink.shape
    nw = max(1, min(GW, int(round(w * GH / h))))
    r = cv2.resize(ink, (nw, GH), interpolation=cv2.INTER_AREA)
    out = np.zeros((GH, GW), np.float32)
    x0 = (GW - nw) // 2
    out[:, x0:x0 + nw] = r
    v = out.ravel() - out.mean()
    n = np.linalg.norm(v)
    return v / n if n else None


def _bank():
    B = np.load(TEMPLATES)
    return B["X"], B["Y"]


def _digit_scores(G: np.ndarray, T: list[np.ndarray]) -> np.ndarray:
    """G: (n, D) glyph vectors; T[d]: (k_d, D) templates. Returns (n, 10) max cosine."""
    out = np.full((len(G), 10), -1.0, np.float32)
    for d in range(10):
        if len(T[d]):
            out[:, d] = (G @ T[d].T).max(axis=1)
    return out


def _centroids(X: np.ndarray, k: int = 2, iters: int = 8) -> np.ndarray:
    def unit(M):
        return M / np.maximum(np.linalg.norm(M, axis=1, keepdims=True), 1e-6)
    C = unit(X[np.linspace(0, len(X) - 1, k).astype(int)].copy())
    for _ in range(iters):
        lab = (X @ C.T).argmax(axis=1)
        C = unit(np.stack([X[lab == j].mean(axis=0) if (lab == j).any() else C[j] for j in range(k)]))
    keep = [j for j in range(k) if ((X @ C.T).argmax(axis=1) == j).mean() >= 0.1]
    return C[keep]


MAXV = 30
_VALS = [str(v) for v in range(MAXV + 1)]


def _viterbi(obs: list, S: np.ndarray, beta: float = 12.0) -> list[int | None]:
    """obs[t] = None (box hidden) or list of glyph row indices into S.
    Score per box is non-decreasing: stay (free), +1 (small cost), +k after gaps,
    decreases only with strong evidence (umpire corrections)."""
    n, V = len(obs), MAXV + 1
    emit = np.zeros((n, V), np.float32)
    for t, g in enumerate(obs):
        if g is None:
            continue
        for v, txt in enumerate(_VALS):
            if len(txt) != len(g):
                emit[t, v] = -beta * 2
            else:
                emit[t, v] = beta * sum(S[gi, int(ch)] - 1.0 for gi, ch in zip(g, txt))
    trans = np.full((V, V), -30.0, np.float32)
    for a in range(V):
        trans[a, a] = 0.0
        if a + 1 < V:
            trans[a, a + 1] = -3.0
        for b in range(a + 2, V):
            trans[a, b] = -3.0 - 4.0 * (b - a - 1)
    score = emit[0].copy()
    back = np.zeros((n, V), np.int16)
    for t in range(1, n):
        cand = score[:, None] + trans  # from a to b
        back[t] = cand.argmax(axis=0)
        score = cand.max(axis=0) + emit[t]
    path = [int(score.argmax())]
    for t in range(n - 1, 0, -1):
        path.append(int(back[t, path[-1]]))
    path.reverse()
    return path


# ---------- main ----------

def read(path: str, meta: dict) -> dict:
    """Returns {"found", "readings": [(t, col, top, bottom, all_cols) | (t, None)], ...}."""
    lay = locate(path, meta)
    if lay is None:
        return {"found": False, "reason": "no score boxes found"}
    rx, ry, _, _ = lay.roi
    nb = len(lay.columns) * 2
    glyph_vecs: list[np.ndarray] = []
    obs: list[list] = [[] for _ in range(nb)]  # per box, per second: None | [glyph idx]
    for t, crop in _crops_1fps(path, lay.roi, meta["duration_s"]):
        for ci, (top, bot) in enumerate(lay.columns):
            for side, (x, y, w, h) in enumerate((top, bot)):
                box = crop[y - ry:y - ry + h, x - rx:x - rx + w]
                g = cv2.cvtColor(box, cv2.COLOR_BGR2GRAY)
                present = (g < 70).mean() > 0.45 or (g > 190).mean() > 0.45
                vs = _glyphs(box) if present else []
                if not vs:
                    obs[ci * 2 + side].append(None)
                    continue
                idx = []
                for v in vs:
                    glyph_vecs.append(v)
                    idx.append(len(glyph_vecs) - 1)
                obs[ci * 2 + side].append(idx)
    if not glyph_vecs:
        return {"found": False, "reason": "score boxes never readable"}
    G = np.stack(glyph_vecs)
    TX, TY = _bank()
    T = [TX[TY == d] for d in range(10)]
    paths = []
    for it in range(3):  # decode, then adapt templates to this video's font, twice
        S = _digit_scores(G, T)
        paths = [_viterbi(o, S) for o in obs]
        assigned: dict[int, list[int]] = defaultdict(list)
        for o, path in zip(obs, paths):
            for g, v in zip(o, path):
                if g is not None and len(g) == len(str(v)):
                    for gi, ch in zip(g, str(v)):
                        assigned[int(ch)].append(gi)
        # Averaged per-digit templates (k=2 centroids: score boxes in different rows can
        # render one font slightly differently). Averages let the majority outvote the
        # few mis-decoded seconds; using raw glyphs as templates would let an error
        # match itself exactly and lock in.
        T = [_centroids(G[assigned[d]]) if len(assigned[d]) >= 5 else TX[TY == d] for d in range(10)]
    # agreement of glyphs with their decoded digit = reading confidence
    S = _digit_scores(G, T)
    readings = []
    n = len(obs[0])
    for t in range(n):
        live = []
        for ci in range(len(lay.columns)):
            a, b = obs[ci * 2][t], obs[ci * 2 + 1][t]
            if a is not None and b is not None:
                live.append((ci, paths[ci * 2][t], paths[ci * 2 + 1][t]))
        if not live:
            readings.append((t, None))
            continue
        ci, va, vb = live[-1]
        readings.append((t, ci, va, vb, {l[0]: (l[1], l[2]) for l in live}))
    fit = []
    for o, path in zip(obs, paths):
        for g, v in zip(o, path):
            if g is not None and len(g) == len(str(v)):
                fit.append(min(S[gi, int(ch)] for gi, ch in zip(g, str(v))))
    return {
        "found": True,
        "layout": {"columns": lay.columns, "roi": lay.roi, "seen_frac": round(lay.seen_frac, 2)},
        "glyph_fit_p10": round(float(np.percentile(fit, 10)), 3) if fit else None,
        "readings": readings,
    }


def to_points(readings: list, top_team: str = "T") -> tuple[list[dict], dict[int, dict], dict]:
    """Score changes -> points. A +1 on one side is a point seen live (t = first second it
    shows). Bigger jumps happened while the overlay was hidden: their points are added
    with flag "hidden" and t=None (order unknown). Earlier game columns that later show
    a higher frozen score contribute their missing final points the same way.
    Returns (points, finals_by_game, coverage)."""
    bot_team = "O" if top_team == "T" else "T"
    last: dict[int, tuple[int, int]] = {}
    last_t: dict[int, int] = {}
    game_of: dict[int, int] = {}
    points: list[dict] = []
    first = None
    for r in readings:
        if r[1] is None:
            continue
        t, cols = r[0], r[4]
        for ci in sorted(cols):
            a, b = cols[ci]
            if ci not in last:
                game_of[ci] = ci + 1
                last[ci], last_t[ci] = (a, b), t
                if first is None:
                    first = {"game": ci + 1, "score": {top_team: a, bot_team: b}, "t": t}
                continue
            la, lb = last[ci]
            if (a, b) == (la, lb):
                last_t[ci] = t
                continue
            if (a + b == la + lb) and abs(a - la) == 1:
                # operator gave the last point to the wrong side, then fixed it
                for q in reversed(points):
                    if q["game"] == game_of[ci]:
                        q["winner"] = top_team if a > la else bot_team
                        q["score_after"] = {top_team: a, bot_team: b}
                        q["flags"] = q["flags"] + ["correction"]
                        break
                last[ci], last_t[ci] = (a, b), t
                continue
            if a < la or b < lb:
                if a + b <= 1:  # overlay reset to 0-0 in the same box: next game
                    game_of[ci] += 1
                    la, lb = 0, 0
                else:
                    points.append({"game": game_of[ci], "winner": None, "score_after": {top_team: a, bot_team: b},
                                   "t": t, "flags": ["correction"]})
                    last[ci], last_t[ci] = (a, b), t
                    continue
            da, db = a - la, b - lb
            gap = t - last_t[ci]
            live = da + db == 1 and gap <= 3
            sa, sb = la, lb
            seq = [top_team] * da + [bot_team] * db
            for w in seq:
                sa, sb = (sa + 1, sb) if w == top_team else (sa, sb + 1)
                points.append({"game": game_of[ci], "winner": w, "score_after": {top_team: sa, bot_team: sb},
                               "t": t if live or da + db == 1 else None,
                               "flags": [] if live else (["merged"] if gap <= 3 else ["hidden"])})
            last[ci], last_t[ci] = (a, b), t
    finals = {}
    for ci, (a, b) in last.items():
        finals[game_of[ci]] = {top_team: a, bot_team: b}
    points.sort(key=lambda p: (p["game"], p["score_after"][top_team] + p["score_after"][bot_team]))
    for i, p in enumerate(points):
        p["idx"] = i
    return points, finals, {"first_seen": first}
