"""Why isn't my RunPod job being picked up?  python3 scripts/runpod_status.py [run_id]

Prints the endpoint's worker counts by state and queue, with a plain-language reading.
Needs RUNPOD_API_KEY (and optionally RUNPOD_ENDPOINT_ID) in the environment, like smoke_teaser.py.
"""
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "api"))
from runpod_client import RunPod  # noqa: E402

eid = os.environ["RUNPOD_TEASER_ENDPOINT_ID"] if "--cpu" in sys.argv else os.environ.get("RUNPOD_ENDPOINT_ID", "qmb7beluvdxqdu")
sys.argv = [a for a in sys.argv if a != "--cpu"]
rp = RunPod(os.environ["RUNPOD_API_KEY"], eid)
h = rp.health()
w, j = h.get("workers", {}), h.get("jobs", {})
print("workers:", json.dumps(w))
print("jobs:   ", json.dumps(j))
if w.get("throttled") and not (w.get("idle") or w.get("running") or w.get("ready")):
    print("-> Throttled: RunPod has no free GPU of the types you picked. Add more GPU types to the endpoint.")
elif w.get("initializing") and not (w.get("idle") or w.get("running")):
    print("-> Workers are starting (image pull + model load). After a new build this takes 2-5 min.")
elif w.get("unhealthy"):
    print("-> Unhealthy workers: they fail on start. Open a worker's Logs in RunPod.")
elif not any(w.values()):
    print("-> No workers. Check Max workers > 0 and that the latest build finished.")
else:
    print("-> Workers available.")
if len(sys.argv) > 1:
    print("run:", json.dumps(rp.status(sys.argv[1]))[:400])
