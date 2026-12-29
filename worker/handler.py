"""RunPod Serverless entry point.

Modes (input.mode):
  health  - GPU, CUDA providers, ffmpeg, baked model files. Costs ~1-2 s.
  probe   - fetch source (optionally first N seconds), ffprobe, quality gate.
            {"mode":"probe","source":{"kind":"youtube","ref":"8Us-c0BX_ZQ"},"section_s":120}
            This doubles as the YouTube-download gate test from a datacenter IP.
  teaser  - fetch, quality gate, scoreboard reader -> {"report": <validated teaser document>}.
            CPU only (~70 s for a 31-min 720p match).
            {"mode":"teaser","job_id":"...","source":{"kind":"url","ref":"<presigned GET>"},
             "object_key":"uploads/...","format":{...},"teams":{...},"coached":"T",
             "our_row":"top","user_finals":{"3":{"T":15,"O":17}}}
  bench   - ~1-2 min diagnostic: court fit + one 60 s tracking window -> ms/frame per part and the
            execution providers each model actually uses. {"mode":"bench","source":{...}}
  full    - teaser + court + players + shuttle + rallies -> {"report": <full document>} (GPU).
            Same input as teaser, plus "overlay_put_url" (presigned R2 PUT for the overlay tracks).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from shuttleai import media, teaser  # full_report (ONNX models) is imported only by GPU modes

MODELS = Path(os.environ.get("SHUTTLEAI_MODELS", "/models"))
# "cpu" in the slim teaser image (Dockerfile.cpu): no torch, ONNX Runtime or model weights.
RUNTIME = os.environ.get("SHUTTLEAI_RUNTIME", "gpu")
GPU_MODES = ("full", "bench")
def _version() -> str:
    """Single source of truth: the repo's VERSION file (copied into the image at /app/VERSION).
    Bump it with scripts/bump_version.py in the same commit as any worker change; every result
    reports it, so a health call shows which build RunPod is actually running."""
    for p in (Path(__file__).resolve().parents[1] / "VERSION", Path("/app/VERSION")):
        if p.exists():
            return p.read_text().strip()
    return "unknown"


WORKER_VERSION = _version()


def health() -> dict:
    info: dict = {"runtime": RUNTIME}
    if RUNTIME == "cpu":
        import cv2
        import numpy
        info.update(cv2=cv2.__version__, numpy=numpy.__version__, cpus=os.cpu_count())
        ff = shutil.which("ffmpeg")
        info["ffmpeg"] = subprocess.run([ff, "-version"], capture_output=True, text=True).stdout.split("\n")[0] if ff else None
        tpl = Path(__file__).resolve().parent / "shuttleai" / "digit_templates.npz"
        info["digit_templates"] = tpl.exists()
        info["ok"] = bool(info["ffmpeg"] and info["digit_templates"])
        return info
    try:
        import torch
        info["torch"] = torch.__version__
        info["cuda"] = torch.cuda.is_available()
        info["gpu"] = torch.cuda.get_device_name(0) if info["cuda"] else None
        if info["cuda"]:
            # is_available() can be True on a GPU this torch build has no kernels for; run one.
            info["torch_kernel_ok"] = float((torch.ones(4, device="cuda") * 2).sum()) == 8.0
            info["compute_capability"] = ".".join(map(str, torch.cuda.get_device_capability(0)))
    except Exception as e:  # noqa: BLE001
        info["cuda"], info["torch_kernel_ok"], info["torch_error"] = info.get("cuda", False), False, repr(e)
    try:
        from shuttleai import shuttle as _sh
        ort = _sh.ort_module()
        info["ort"] = ort.__version__
        info["ort_providers"] = ort.get_available_providers()   # what it *could* use
        # what a real session *does* use: the only check that catches a silent CPU fallback
        sess = _sh._session("tracknet.onnx")
        info["ort_session_providers"] = sess.get_providers()
        if "CUDAExecutionProvider" not in info["ort_session_providers"]:
            info["cuda_diag"] = _cuda_diag(ort)
    except Exception as e:  # noqa: BLE001
        info.setdefault("ort_providers", [])
        info["ort_session_providers"], info["ort_error"] = [], repr(e)
    ff = shutil.which("ffmpeg")
    info["ffmpeg"] = subprocess.run([ff, "-version"], capture_output=True, text=True).stdout.split("\n")[0] if ff else None
    info["yt_dlp"] = subprocess.run(["yt-dlp", "--version"], capture_output=True, text=True).stdout.strip() if shutil.which("yt-dlp") else None
    info["models"] = sorted(
        {str(p.relative_to(MODELS)): p.stat().st_size for p in MODELS.rglob("*") if p.is_file()}.items()
    ) if MODELS.exists() else []
    info["ok"] = bool(info["cuda"] and info.get("torch_kernel_ok") and "CUDAExecutionProvider" in info["ort_session_providers"]
                      and info["models"] and info["ffmpeg"])
    return info


def _cuda_diag(ort) -> dict:
    """Why ORT's CUDA provider didn't load: the dlopen error and the libraries ldd can't find."""
    import ctypes
    import glob
    out: dict = {}
    libs = glob.glob(os.path.join(os.path.dirname(ort.__file__), "capi", "libonnxruntime_providers_cuda.so"))
    if not libs:
        return {"error": "libonnxruntime_providers_cuda.so not in the onnxruntime package"}
    try:
        ctypes.CDLL(libs[0], mode=ctypes.RTLD_GLOBAL)
        out["dlopen"] = "ok"
    except OSError as e:
        out["dlopen"] = str(e)[:300]
    try:
        ldd = subprocess.run(["ldd", libs[0]], capture_output=True, text=True, timeout=10).stdout
        out["missing"] = [l.split()[0] for l in ldd.splitlines() if "not found" in l]
        out["cuda_libs"] = sorted({l.split()[0] for l in ldd.splitlines()
                                   if any(k in l for k in ("libcudart", "libcublas", "libcudnn", "libcufft", "libcurand"))})
    except Exception as e:  # noqa: BLE001
        out["ldd_error"] = repr(e)
    return out


def probe(inp: dict) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        got = media.fetch(inp["source"], Path(tmp), section_s=inp.get("section_s"))
        meta = media.probe(got["path"])
        gate = media.quality_gate(got["path"], meta)
    return {"fetch": {k: got[k] for k in ("seconds", "bytes")}, "meta": meta, "quality": gate}


def run_teaser(inp: dict) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        got = media.fetch(inp["source"], Path(tmp))
        meta = media.probe(got["path"])
        gate = media.quality_gate(got["path"], meta)
        if not gate["pass"]:
            return {"error": "quality_gate", "quality": gate, "meta": meta}
        checks = [{"id": c["id"], "status": {"ok": "pass"}.get(c["status"], c["status"]), "note": str(c["value"])}
                  for c in gate["checks"]]
        source = {"kind": "upload", "ref": inp.get("object_key") or "upload", "duration_s": meta["duration_s"],
                  "fps": meta["fps"], "width": meta["width"], "height": meta["height"]}
        finals = {int(k): v for k, v in (inp.get("user_finals") or {}).items()} or None
        doc = teaser.run_teaser(video_path=got["path"], job_id=inp["job_id"], source=source, fmt=inp["format"],
                                teams=inp["teams"], coached=inp.get("coached", "T"), our_row=inp.get("our_row", "top"),
                                user_finals=finals, quality_checks=checks, meta=meta)
    return doc if "error" in doc else {"report": doc}


def run_bench(inp: dict) -> dict:
    from shuttleai import full_report
    with tempfile.TemporaryDirectory() as tmp:
        got = media.fetch(inp["source"], Path(tmp))
        meta = media.probe(got["path"])
        return {"bench": full_report.bench(video_path=got["path"], meta=meta, t0=inp.get("t0"), dur=float(inp.get("dur", 60)))}


def run_full(inp: dict) -> dict:
    from shuttleai import full_report
    with tempfile.TemporaryDirectory() as tmp:
        got = media.fetch(inp["source"], Path(tmp))
        meta = media.probe(got["path"])
        gate = media.quality_gate(got["path"], meta)
        if not gate["pass"]:
            return {"error": "quality_gate", "quality": gate, "meta": meta}
        checks = [{"id": c["id"], "status": {"ok": "pass"}.get(c["status"], c["status"]), "note": str(c["value"])}
                  for c in gate["checks"]]
        doc = full_report.run_full(video_path=got["path"], inp=inp, meta=meta, quality_checks=checks,
                                   our_tap=inp.get("our_tap"))
    return doc if "error" in doc else {"report": doc}


def handle(job: dict) -> dict:
    inp = job.get("input") or {}
    mode = inp.get("mode", "health")
    t0 = time.monotonic()
    try:
        if mode in GPU_MODES and RUNTIME == "cpu":
            out = {"error": "wrong_endpoint", "detail": f"mode {mode!r} needs the GPU endpoint; this is the CPU teaser worker"}
        elif mode == "health":
            out = health()
        elif mode == "probe":
            out = probe(inp)
        elif mode == "teaser":
            out = run_teaser(inp)
        elif mode == "full":
            out = run_full(inp)
        elif mode == "bench":
            out = run_bench(inp)
        else:
            out = {"error": "unknown_mode", "detail": f"mode {mode!r} is not built yet"}
    except media.FetchError as e:
        out = {"error": "fetch_failed", "detail": str(e)}
    except Exception as e:  # noqa: BLE001 - log it, return a clean failure the API can show
        import traceback
        traceback.print_exc()
        out = {"error": "internal", "detail": f"{type(e).__name__}: {e}"}
    if "error" in out:
        # RunPod's SDK marks any result with a top-level "error" key as FAILED and moves the
        # message out of "output". Handled failures are results, so nest them.
        err = out.pop("error")
        out["failure"] = {"code": err, "detail": str(out.pop("detail", ""))[:500]}
    out["mode"] = mode
    out["worker_version"] = WORKER_VERSION
    out["elapsed_s"] = round(time.monotonic() - t0, 2)
    return out


if __name__ == "__main__":
    import runpod

    runpod.serverless.start({"handler": handle})
