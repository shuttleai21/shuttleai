"""Does the GPU worker really run the models on CUDA?  python3 scripts/runpod_health.py [--cpu]

Sends mode=health (~1-2 s of worker time) and prints what a real ONNX session uses.
Needs RUNPOD_API_KEY (and RUNPOD_ENDPOINT_ID / RUNPOD_TEASER_ENDPOINT_ID) in the environment."""
import json, os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "api"))
from runpod_client import RunPod  # noqa: E402

cpu = "--cpu" in sys.argv
rp = RunPod(os.environ["RUNPOD_API_KEY"], os.environ["RUNPOD_TEASER_ENDPOINT_ID"] if cpu else os.environ.get("RUNPOD_ENDPOINT_ID", "qmb7beluvdxqdu"))
rid = rp.submit({"mode": "health"})
t = time.time()
while (st := rp.status(rid))["status"] not in ("COMPLETED", "FAILED", "CANCELLED", "TIMED_OUT"):
    print(f"  {time.time() - t:4.0f}s {st['status']}", flush=True)
    time.sleep(5)
out = st.get("output") or {}
keys = ("worker_version", "runtime", "gpu", "torch", "ort", "ort_providers", "ort_session_providers", "cuda_diag", "ort_error", "ok")
print(json.dumps({k: out.get(k) for k in keys if k in out}, indent=1))
if not cpu:
    sp = out.get("ort_session_providers") or []
    print("->", "GPU OK: models run on CUDA" if "CUDAExecutionProvider" in sp else "PROBLEM: models run on CPU. Paste this output.")
