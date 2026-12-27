"""Stage -1/0 plumbing: fetch a source video, probe it, run the quality gate.

Everything here is CPU-side and deterministic. The quality gate is a heuristic
screen (is this video worth spending GPU on?), not a model; its thresholds are
provisional until the golden set covers more cameras.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path

MAX_HEIGHT = 720  # analysis resolution; higher only costs more GPU time


def fetch(source: dict, workdir: Path, section_s: int | None = None) -> dict:
    """Download the source into workdir. Returns {path, seconds, bytes}.

    source = {"kind": "youtube"|"url"|"file", "ref": str}
    section_s: only fetch the first N seconds (cheap gate test / teaser probe).
    """
    workdir.mkdir(parents=True, exist_ok=True)
    kind, ref = source["kind"], source["ref"]
    t0 = time.monotonic()
    if kind == "youtube":
        url = ref if ref.startswith("http") else f"https://www.youtube.com/watch?v={ref}"
        cmd = [
            "yt-dlp", "--no-playlist", "--no-progress", "-q",
            "-f", f"bv*[height<={MAX_HEIGHT}]+ba/b[height<={MAX_HEIGHT}]/b",
            "--merge-output-format", "mp4", "-o", str(workdir / "source.%(ext)s"),
        ]
        if section_s:
            cmd += ["--download-sections", f"*0-{int(section_s)}"]
        proc = subprocess.run(cmd + [url], capture_output=True, text=True, timeout=1500)
        if proc.returncode != 0:
            raise FetchError(_tail(proc.stderr) or "yt-dlp failed")
        path = next(workdir.glob("source.*"))
    elif kind == "url":  # presigned R2 URL from the upload flow
        path = workdir / "source.mp4"
        try:
            with urllib.request.urlopen(ref, timeout=60) as r, open(path, "wb") as f:
                shutil.copyfileobj(r, f, length=1 << 20)
        except OSError as e:  # URLError/HTTPError/timeouts: expired link, missing object, network
            raise FetchError(f"download failed: {e}") from e
    elif kind == "file":  # local testing only
        path = Path(ref)
    else:
        raise FetchError(f"unknown source kind {kind!r}")
    return {"path": str(path), "seconds": round(time.monotonic() - t0, 2), "bytes": path.stat().st_size}


def probe(path: str) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height,r_frame_rate,codec_name:format=duration",
         "-of", "json", path],
        capture_output=True, text=True, check=True,
    ).stdout
    d = json.loads(out)
    s = d["streams"][0]
    num, den = (int(x) for x in s["r_frame_rate"].split("/"))
    return {
        "width": s["width"], "height": s["height"], "codec": s["codec_name"],
        "fps": round(num / den, 3) if den else None,
        "duration_s": round(float(d["format"]["duration"]), 2),
    }


def quality_gate(path: str, meta: dict, samples: int = 24) -> dict:
    """Cheap screen before GPU work. Each check: ok | warn | fail, with the measured value."""
    import cv2
    import numpy as np

    # Decode with ffmpeg, not OpenCV: OpenCV's bundled decoder cannot read AV1
    # (what YouTube Studio and many phones now produce).
    bright, sharp, prev, motion = [], [], None, []
    dur = meta["duration_s"] or 1
    for i in range(samples):
        t = dur * (i + 0.5) / samples
        raw = subprocess.run(
            ["ffmpeg", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", path, "-frames:v", "1",
             "-vf", "scale=320:180", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
            capture_output=True).stdout
        if len(raw) != 320 * 180:
            continue
        g = np.frombuffer(raw, np.uint8).reshape(180, 320)
        bright.append(float(g.mean()))
        sharp.append(float(cv2.Laplacian(g, cv2.CV_64F).var()))
        if prev is not None:
            motion.append(float(np.abs(g.astype(np.int16) - prev).mean()))
        prev = g.astype(np.int16)
    if not bright:
        return {"pass": False, "checks": [{"id": "decode", "status": "fail", "value": 0}]}

    def check(id_, value, ok, warn):
        status = "ok" if ok(value) else ("warn" if warn(value) else "fail")
        return {"id": id_, "status": status, "value": round(value, 2)}

    med = lambda xs: float(np.median(xs)) if xs else 0.0
    checks = [
        check("fps", meta["fps"] or 0, lambda v: v >= 25, lambda v: v >= 20),
        check("height", meta["height"], lambda v: v >= 720, lambda v: v >= 480),
        check("duration_s", meta["duration_s"], lambda v: v >= 60, lambda v: v >= 20),
        check("brightness", med(bright), lambda v: 50 <= v <= 210, lambda v: 30 <= v <= 230),
        check("sharpness", med(sharp), lambda v: v >= 60, lambda v: v >= 25),
        # Static tripod: far-apart frames still look alike (court lines dominate).
        # Panning/broadcast cuts push this up. Provisional threshold.
        check("camera_static", med(motion), lambda v: v <= 18, lambda v: v <= 30),
    ]
    return {"pass": all(c["status"] != "fail" for c in checks), "checks": checks, "frames_sampled": len(bright)}


class FetchError(RuntimeError):
    pass


def _tail(s: str, n: int = 600) -> str:
    return s.strip()[-n:]
