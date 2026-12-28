"""F3 shuttle tracking: TrackNetV3 (ONNX) on every frame.

Preprocessing matches TrackNetV3's own (dataset.py / predict.py): RGB, resized to 512x288,
scaled to 0..1, the match's median background first, then 8 consecutive frames (27 channels).
Output per frame: heatmap > 0.5 -> centre of the largest blob (their predict_location), plus
the heatmap peak as a confidence. Windows don't overlap (stride 8): 1 inference per 8 frames.
Gaps are filled later by InpaintNet / physics and marked inferred.
"""
from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

MODELS = Path(os.environ.get("SHUTTLEAI_MODELS", "/models"))
TW, TH, SEQ = 512, 288, 8


@dataclass
class ShuttleTrack:
    fps: float
    t0: float
    xy: np.ndarray      # (N, 2) image pixels (nan when not seen)
    conf: np.ndarray    # (N,) heatmap peak 0..1 (0 when not seen)

    def visible(self) -> np.ndarray:
        return ~np.isnan(self.xy[:, 0])

    def to_json(self) -> dict:
        return {"fps": self.fps, "t0": self.t0,
                "xy": [[None, None] if np.isnan(p[0]) else [round(float(p[0]), 1), round(float(p[1]), 1)] for p in self.xy],
                "conf": [round(float(c), 3) for c in self.conf]}


def providers() -> list[str]:
    """CUDA then CPU. Not TensorRT: it is listed first on RunPod images but builds engines for
    minutes on first use, which a serverless cold start can't afford."""
    import onnxruntime as ort
    have = ort.get_available_providers()
    return [p for p in ("CUDAExecutionProvider", "CPUExecutionProvider") if p in have]


def _session(name: str, providers_=None):
    import onnxruntime as ort
    p = MODELS / "tracknetv3" / name
    return ort.InferenceSession(str(p), providers=providers_ or providers())


def frames_rgb(path: str, t0: float, dur: float | None, size=(TW, TH)):
    """Yield RGB uint8 frames (size) from t0 for dur seconds, decoded once by ffmpeg."""
    w, h = size
    cmd = ["ffmpeg", "-loglevel", "error", "-ss", f"{t0:.3f}", "-i", path]
    if dur:
        cmd += ["-t", f"{dur:.3f}"]
    cmd += ["-vf", f"scale={w}:{h}:flags=bilinear", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    n = w * h * 3
    while True:
        b = proc.stdout.read(n)
        if len(b) < n:
            break
        yield np.frombuffer(b, np.uint8).reshape(h, w, 3)
    proc.wait()


def median_background(path: str, duration_s: float, n: int = 61) -> np.ndarray:
    """Match median at model resolution (RGB). Same idea as TrackNetV3's __gen_median__."""
    frames = []
    for i in range(n):
        t = duration_s * (i + 0.5) / n
        frames += list(frames_rgb(path, t, 1 / 30, (TW, TH)))[:1]
    return np.median(np.stack(frames), axis=0).astype(np.uint8)


def _locate(hm: np.ndarray):
    """Largest blob above 0.5 -> bbox centre (TrackNetV3 predict_location)."""
    m = (hm > 0.5).astype(np.uint8)
    if not m.any():
        return None, float(hm.max())
    cs, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    c = max(cs, key=cv2.contourArea)
    x, y, w, h = cv2.boundingRect(c)
    return (x + w / 2, y + h / 2), float(hm.max())


def track(path: str, meta: dict, t0: float = 0.0, dur: float | None = None, median: np.ndarray | None = None,
          batch: int = 4, session=None) -> ShuttleTrack:
    sess = session or _session("tracknet.onnx")
    median = median if median is not None else median_background(path, meta["duration_s"])
    med = np.moveaxis(median, -1, 0).astype(np.float32) / 255.0            # (3, H, W)
    sx, sy = meta["width"] / TW, meta["height"] / TH
    xy, conf, buf, windows = [], [], [], []

    def flush():
        if not windows:
            return
        x = np.stack(windows).astype(np.float32)                              # (B, 27, H, W)
        hms = sess.run(None, {"frames": x})[0]                                # (B, 8, H, W)
        for w_hm, n_real in zip(hms, counts):
            for k in range(n_real):
                p, c = _locate(w_hm[k])
                xy.append((p[0] * sx, p[1] * sy) if p else (np.nan, np.nan))
                conf.append(c if p else 0.0)
        windows.clear()
        counts.clear()

    counts: list[int] = []
    for f in frames_rgb(path, t0, dur):
        buf.append(np.moveaxis(f, -1, 0).astype(np.float32) / 255.0)
        if len(buf) == SEQ:
            windows.append(np.concatenate([med] + buf, 0)); counts.append(SEQ); buf = []
            if len(windows) == batch:
                flush()
    if buf:  # pad the tail by repeating the last frame; only the real frames are kept
        n_real = len(buf)
        buf += [buf[-1]] * (SEQ - n_real)
        windows.append(np.concatenate([med] + buf, 0)); counts.append(n_real)
    flush()
    return ShuttleTrack(fps=meta["fps"], t0=t0, xy=np.array(xy, np.float64).reshape(-1, 2), conf=np.array(conf))


def model_meta() -> dict:
    return json.loads((MODELS / "tracknetv3" / "tracknet_meta.json").read_text())
