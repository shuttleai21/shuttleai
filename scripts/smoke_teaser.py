"""End-to-end smoke test from your Mac: upload a video to R2, run the RunPod teaser, save the report.
Standard library only. Keys come from your environment (never from files or chat):

    read -s R2_SECRET_ACCESS_KEY && export R2_SECRET_ACCESS_KEY
    export R2_ACCOUNT_ID=... R2_ACCESS_KEY_ID=... R2_BUCKET=shuttleai-uploads
    export RUNPOD_API_KEY=... RUNPOD_ENDPOINT_ID=qmb7beluvdxqdu
    python3 scripts/smoke_teaser.py ~/shuttleAI/test-videos/u11-sf.mp4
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
e = os.environ
r2 = R2(e["R2_ACCOUNT_ID"], e["R2_ACCESS_KEY_ID"], e["R2_SECRET_ACCESS_KEY"], e.get("R2_BUCKET", "shuttleai-uploads"))
rp = RunPod(e["RUNPOD_API_KEY"], e.get("RUNPOD_ENDPOINT_ID", "qmb7beluvdxqdu"))
key = f"smoke/{int(time.time())}-{video.name}"

print(f"1/4 upload {video.stat().st_size / 1e6:.0f} MB -> R2 {key}")
t = time.time()
with open(video, "rb") as f:
    req = urllib.request.Request(r2.url("PUT", key, 3600), data=f, method="PUT",
                                 headers={"Content-Length": str(video.stat().st_size), "Content-Type": "video/mp4"})
    urllib.request.urlopen(req, timeout=1800).read()
print(f"    done in {time.time() - t:.0f}s; R2 reports {r2.head_size(key)} bytes")

print("2/4 submit teaser to RunPod")
payload = {"mode": "teaser", "job_id": "smoke", "source": {"kind": "url", "ref": r2.url("GET", key, 3 * 3600)},
           "object_key": key,
           "format": {"discipline": "doubles", "points_per_game": 15, "cap": 17, "games_to_win": 2},
           "teams": {"T": {"label": "Teal pair", "colour": "teal", "players": [{"id": "T1", "label": "T1"}, {"id": "T2", "label": "T2"}]},
                     "O": {"label": "Red pair", "colour": "red", "players": [{"id": "O1", "label": "O1"}, {"id": "O2", "label": "O2"}]}},
           "coached": "T", "our_row": "top", "user_finals": {"3": {"T": 15, "O": 17}}}
rid = rp.submit(payload)
print(f"    run id {rid}")

print("3/4 waiting", end="", flush=True)
t = time.time()
while True:
    st = rp.status(rid)
    if st["status"] in ("COMPLETED", "FAILED", "CANCELLED", "TIMED_OUT"):
        break
    print(".", end="", flush=True)
    time.sleep(5)
print(f" {st['status']} after {time.time() - t:.0f}s (delay {st.get('delayTime', 0) / 1000:.0f}s, "
      f"exec {st.get('executionTime', 0) / 1000:.0f}s)")

out = st.get("output") or {}
if st.get("error"):
    out["runpod_error"] = st["error"]
dest = Path(__file__).resolve().parents[1] / "eval" / "smoke_teaser_report.json"
dest.write_text(json.dumps(out, indent=1))
print(f"4/4 saved {dest}")
if "report" in out:
    s = out["report"]["score"]
    print("    games:", [(g["T"], g["O"]) for g in s["games"]], "winner:", s["winner"], "points:", len(s["points"]))
    print("    insights:", [i["title"] for i in out["report"]["insights"]])
else:
    print("    failure:", out.get("failure"))
    print("    runpod error:", str(out.get("runpod_error", ""))[:1500])
