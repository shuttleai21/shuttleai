"""End-to-end smoke test from your Mac: upload a video to R2, run the RunPod teaser, save the report.
Standard library only. Keys come from your environment (never from files or chat):

    read -s R2_SECRET_ACCESS_KEY && export R2_SECRET_ACCESS_KEY
    export R2_ACCOUNT_ID=... R2_ACCESS_KEY_ID=... R2_BUCKET=shuttleai-uploads
    export RUNPOD_API_KEY=... RUNPOD_ENDPOINT_ID=qmb7beluvdxqdu
    python3 scripts/smoke_teaser.py ~/shuttleAI/test-videos/u11-sf.mp4
    python3 scripts/smoke_teaser.py ~/shuttleAI/test-videos/u11-sf.mp4 --full   # full report on the GPU
"""
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "api"))
from r2 import R2  # noqa: E402
from runpod_client import RunPod  # noqa: E402

video = Path(sys.argv[1]).expanduser()
FULL = "--full" in sys.argv
BENCH = "--bench" in sys.argv   # ~2 min: where does the time go, and is CUDA really used?
e = os.environ
r2 = R2(e["R2_ACCOUNT_ID"], e["R2_ACCESS_KEY_ID"], e["R2_SECRET_ACCESS_KEY"], e.get("R2_BUCKET", "shuttleai-uploads"))
CPU = "--cpu" in sys.argv   # teaser on the CPU endpoint (needs RUNPOD_TEASER_ENDPOINT_ID)
rp = RunPod(e["RUNPOD_API_KEY"], e["RUNPOD_TEASER_ENDPOINT_ID"] if CPU else e.get("RUNPOD_ENDPOINT_ID", "qmb7beluvdxqdu"))
key = f"smoke/{int(time.time())}-{video.name}"

print(f"1/4 upload {video.stat().st_size / 1e6:.0f} MB -> R2 {key}")
t = time.time()
with open(video, "rb") as f:
    req = urllib.request.Request(r2.url("PUT", key, 3600), data=f, method="PUT",
                                 headers={"Content-Length": str(video.stat().st_size), "Content-Type": "video/mp4"})
    urllib.request.urlopen(req, timeout=1800).read()
print(f"    done in {time.time() - t:.0f}s; R2 reports {r2.head_size(key)} bytes")

LOCAL_VERSION = (Path(__file__).resolve().parents[1] / "VERSION").read_text().strip()
print(f"2/4 submit {'BENCH' if BENCH else 'FULL report' if FULL else 'teaser'} to RunPod")
payload = {"mode": "teaser", "job_id": "smoke", "source": {"kind": "url", "ref": r2.url("GET", key, 3 * 3600)},
           "object_key": key,
           "format": {"discipline": "doubles", "points_per_game": 15, "cap": 17, "games_to_win": 2},
           "teams": {"T": {"label": "Teal pair", "colour": "teal", "players": [{"id": "T1", "label": "T1"}, {"id": "T2", "label": "T2"}]},
                     "O": {"label": "Red pair", "colour": "red", "players": [{"id": "O1", "label": "O1"}, {"id": "O2", "label": "O2"}]}},
           "coached": "T", "our_row": "top", "user_finals": {"3": {"T": 15, "O": 17}},
           # one teal (our) player on the far side at 400 s, as the web app's tap would send it
           "our_tap": {"t": 400.0, "x": 640, "y": 330}}
if BENCH:
    payload = {"mode": "bench", "source": payload["source"], "t0": 398.0, "dur": 60}
elif FULL:
    payload["mode"] = "full"
    payload["overlay_put_url"] = r2.url("PUT", key + ".overlay.json", 3 * 3600)
rid = rp.submit(payload)
print(f"    run id {rid}")

print("3/4 waiting  (every 20 s: job status | RunPod workers by state)", flush=True)
t = time.time()
last = ""


def why_waiting(w: dict, j: dict) -> str:
    """Plain-language reason a queued job isn't picked up, from the endpoint's worker counts."""
    if w.get("running", 0) or w.get("idle", 0) or w.get("ready", 0):
        return "a worker is up; it should take the job within seconds"
    if w.get("initializing", 0):
        return "worker starting: pulling the image / loading (first start after a new build takes 2-5 min)"
    if w.get("throttled", 0):
        return "workers THROTTLED: no GPU of the chosen types is free right now. Add more GPU types or wait"
    if w.get("unhealthy", 0):
        return "workers UNHEALTHY: they crash on start. Open a worker's Logs in RunPod"
    return "NO workers at all: check Max workers > 0 and that the latest build finished"


while True:
    st = rp.status(rid)
    if st["status"] in ("COMPLETED", "FAILED", "CANCELLED", "TIMED_OUT"):
        break
    el = time.time() - t
    if int(el) % 20 < 5:
        try:
            hl = rp.health()
            w, j = hl.get("workers", {}), hl.get("jobs", {})
            ws = " ".join(f"{k}={v}" for k, v in w.items() if v)
            line = f"    {el:4.0f}s {st['status']:<12} | workers: {ws or 'none'} | queue {j.get('inQueue', 0)}, running {j.get('inProgress', 0)}"
            if st["status"] == "IN_QUEUE":
                line += f"\n           -> {why_waiting(w, j)}"
            if line != last:
                print(line, flush=True); last = line
        except Exception as ex:  # health is diagnostics only; never stop the run for it
            print(f"    (health unavailable: {ex})", flush=True)
    time.sleep(5)
print("   ", end="")
print(f" {st['status']} after {time.time() - t:.0f}s (delay {st.get('delayTime', 0) / 1000:.0f}s, "
      f"exec {st.get('executionTime', 0) / 1000:.0f}s)")

out = st.get("output") or {}
live = out.get("worker_version")
if live and live != LOCAL_VERSION:
    print(f"    WARNING: RunPod ran worker {live}, your checkout is {LOCAL_VERSION}. The new build isn't live yet "
          "(check the Builds tab, then terminate old workers).")
elif live:
    print(f"    worker {live} (matches your checkout)")
if st.get("error"):
    out["runpod_error"] = st["error"]
dest = Path(__file__).resolve().parents[1] / "eval" / ("smoke_full_report.json" if FULL else "smoke_teaser_report.json")
dest.write_text(json.dumps(out, indent=1))
print(f"4/4 saved {dest}")
if "bench" in out:
    b = out["bench"]
    print("    providers:", b.get("providers"))
    print("    ms per frame:", b.get("ms_per_frame"), "| tracknet infer", b.get("tracknet_infer_ms_per_frame"))
    print(f"    {b.get('frames')} frames in {b.get('wall_s')}s -> {b.get('realtime_factor')}x real time; "
          f"court {b.get('court_s')}s, background {b.get('background_s')}s, shuttle seen {b.get('shuttle_seen_pct')}%")
    if b.get("realtime_factor"):
        est = 1700 / b["realtime_factor"] / 60
        print(f"    estimated full-match tracking: ~{est:.0f} min (+~2 min teaser/court)")
elif "report" in out:
    s = out["report"]["score"]
    print("    games:", [(g["T"], g["O"]) for g in s["games"]], "winner:", s["winner"], "points:", len(s["points"]))
    print("    insights:", [i["title"] for i in out["report"]["insights"]])
    if FULL:
        rep = out["report"]
        print("    stages:", {k: (v["status"], v.get("seconds"), v.get("metric")) for k, v in rep["quality"]["stages"].items()})
        rs = rep.get("rallies") or []
        print("    rallies:", len(rs), "tracked:", sum(1 for r in rs if not r["excluded"]),
              "players:", [(p["id"], p["distance_m"], p["top_speed_kmh"], p["shots"]) for p in rep.get("players") or []])
        print("    overlay object:", key + ".overlay.json", r2.head_size(key + ".overlay.json"), "bytes")
else:
    print("    failure:", out.get("failure"))
    print("    runpod error:", str(out.get("runpod_error", ""))[:1500])
