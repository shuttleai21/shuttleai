"""Integration E2E: the real API (in-memory store + R2, fake RunPod) + the real web pages in Chromium.
Seeds one job through the API, then the browser: opens the report, votes, scrolls, sends feedback,
logs into /admin.html and checks the funnel, votes and inbox.  python3 scripts/admin_e2e.py"""
import json, os, subprocess, sys, threading, time, urllib.request
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "api"), str(ROOT / "api" / "tests")]
os.environ["SHUTTLEAI_API_AUTOSTART"] = "0"
import uvicorn  # noqa: E402
import app as appmod  # noqa: E402
from analytics import Analytics  # noqa: E402
from store import MemoryStore  # noqa: E402
from test_api import FakeR2, FakeRunPod, NEW, START  # noqa: E402

s = appmod.Settings(webhook_secret="hook", public_api_url="http://localhost:8765", coupons={"TESTER": 5},
                    admin_token="adm1n", allowed_origins=["http://localhost:5174"], cpu_rate_per_s=0.0001)
r2, gpu, cpu, store = FakeR2(), FakeRunPod(), FakeRunPod(), MemoryStore()
api = appmod.create_app(s, store, r2, gpu, turnstile=lambda *a: True, runpod_teaser=cpu, analytics=Analytics(r2, store, "k", sync=True))
srv = uvicorn.Server(uvicorn.Config(api, port=8765, log_level="warning"))
threading.Thread(target=srv.run, daemon=True).start()
time.sleep(1.5)


def req(method, path, body=None):
    r = urllib.request.Request("http://localhost:8765" + path, method=method, data=json.dumps(body).encode() if body else None,
                               headers={"content-type": "application/json"})
    with urllib.request.urlopen(r) as x:
        return json.loads(x.read() or b"null")


jid = req("POST", "/jobs", NEW)["job_id"]
r2.objects[store.get(f"job:{jid}")["object_key"]] = 1000
req("POST", f"/jobs/{jid}/start", START)
teaser = json.loads((ROOT / "eval/fixtures/u11_teaser.json").read_text())
cpu.state["rp-1"] = {"id": "rp-1", "status": "COMPLETED", "delayTime": 3000, "executionTime": 42000,
                     "output": {"report": teaser, "worker_version": "0.4.1"}}
req("GET", f"/jobs/{jid}")
out = subprocess.run(["node", str(ROOT / "scripts/admin_e2e.js"), jid], capture_output=True, text=True, timeout=180)
print(out.stdout[-4000:], out.stderr[-3000:])
files = sorted(k for k in r2.json if k.startswith("analytics/"))
print("R2 FILES", files)
a = r2.json[f"analytics/jobs/{store.get(f'job:{jid}')['a']['day']}/{jid}.json"]
print("JOB FILE first-steps:", list(a["first"]), "| votes:", a.get("votes"), "| engage:", a.get("engage"))
