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


_ORT = None


def ort_module():
    """onnxruntime, with the CUDA/cuDNN libraries loaded first.

    onnxruntime-gpu lists CUDAExecutionProvider as *available* even when it can't load
    libcudnn / libcublas, and then silently runs every session on the CPU (worker 0.4.1 bench:
    both models on CPU). In our image those libraries ship inside PyTorch's pip packages
    (site-packages/nvidia/*/lib), so: import torch (loads them into the process), then
    ort.preload_dlls() (ORT >= 1.21) for anything still missing."""
    global _ORT
    if _ORT is None:
        try:
            import torch  # noqa: F401
        except Exception:  # noqa: BLE001 - CPU image / dev box: no torch, CPU sessions are fine
            pass
        import onnxruntime as ort
        if hasattr(ort, "preload_dlls"):
            try:
                ort.preload_dlls()
            except Exception as e:  # noqa: BLE001
                print(f"[ort] preload_dlls failed: {e!r}", flush=True)
        _ORT = ort
    return _ORT


def providers() -> list[str]:
    """CUDA then CPU. Not TensorRT: it is listed first on RunPod images but builds engines for
    minutes on first use, which a serverless cold start can't afford."""
    have = ort_module().get_available_providers()
    return [p for p in ("CUDAExecutionProvider", "CPUExecutionProvider") if p in have]


def make_session(path, providers_=None):
    ort = ort_module()
    sess = ort.InferenceSession(str(path), providers=providers_ or providers())
    wanted = providers_ or providers()
    if "CUDAExecutionProvider" in wanted and "CUDAExecutionProvider" not in sess.get_providers():
        print(f"[ort] WARNING: {Path(path).name} fell back to CPU (CUDA libraries not loadable); "
              f"see the onnxruntime error above", flush=True)
    return sess


def _session(name: str, providers_=None):
    return make_session(MODELS / "tracknetv3" / name, providers_)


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


class ShuttleStream:
    """Feed frames one by one (RGB, model size); TrackNet runs per 8-frame window, batched.
    Lets one video decode pass serve both the shuttle and the player trackers."""

    def __init__(self, meta: dict, median: np.ndarray, t0: float, session=None, batch: int = 8):
        self.sess = session or _session("tracknet.onnx")
        self.med = np.moveaxis(median, -1, 0).astype(np.float32) / 255.0      # (3, H, W)
        self.sx, self.sy = meta["width"] / TW, meta["height"] / TH
        self.fps, self.t0, self.batch = meta["fps"], t0, batch
        self.xy, self.conf, self.buf, self.windows, self.counts = [], [], [], [], []
        self.infer_s = 0.0

    def push(self, rgb_small: np.ndarray) -> None:
        self.buf.append(np.moveaxis(rgb_small, -1, 0).astype(np.float32) / 255.0)
        if len(self.buf) == SEQ:
            self.windows.append(np.concatenate([self.med] + self.buf, 0)); self.counts.append(SEQ); self.buf = []
            if len(self.windows) == self.batch:
                self._flush()

    def _flush(self):
        if not self.windows:
            return
        import time
        t = time.monotonic()
        hms = self.sess.run(None, {"frames": np.stack(self.windows).astype(np.float32)})[0]   # (B, 8, H, W)
        self.infer_s += time.monotonic() - t
        for w_hm, n_real in zip(hms, self.counts):
            for k in range(n_real):
                p, c = _locate(w_hm[k])
                self.xy.append((p[0] * self.sx, p[1] * self.sy) if p else (np.nan, np.nan))
                self.conf.append(c if p else 0.0)
        self.windows.clear(); self.counts.clear()

    def finish(self) -> "ShuttleTrack":
        if self.buf:  # pad the tail by repeating the last frame; only the real frames are kept
            n_real = len(self.buf)
            self.buf += [self.buf[-1]] * (SEQ - n_real)
            self.windows.append(np.concatenate([self.med] + self.buf, 0)); self.counts.append(n_real); self.buf = []
        self._flush()
        return ShuttleTrack(fps=self.fps, t0=self.t0, xy=np.array(self.xy, np.float64).reshape(-1, 2), conf=np.array(self.conf))


def track(path: str, meta: dict, t0: float = 0.0, dur: float | None = None, median: np.ndarray | None = None,
          batch: int = 4, session=None) -> ShuttleTrack:
    median = median if median is not None else median_background(path, meta["duration_s"])
    st = ShuttleStream(meta, median, t0, session=session, batch=batch)
    for f in frames_rgb(path, t0, dur):
        st.push(f)
    return st.finish()


def session_providers(sess) -> list[str]:
    """What the session actually runs on (CUDA can be 'available' yet fall back to CPU)."""
    return list(sess.get_providers())


def model_meta() -> dict:
    return json.loads((MODELS / "tracknetv3" / "tracknet_meta.json").read_text())
