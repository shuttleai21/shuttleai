"""API flow with fake R2/RunPod (no network). Minimal ASGI client: no httpx needed."""
import asyncio
import json
import os

os.environ["SHUTTLEAI_API_AUTOSTART"] = "0"

import app as appmod  # noqa: E402
from store import MemoryStore  # noqa: E402


def call(app, method, path, body=None, ip="1.2.3.4"):
    raw = json.dumps(body).encode() if body is not None else b""
    scope = {"type": "http", "method": method, "path": path, "raw_path": path.encode(), "query_string": b"",
             "headers": [(b"content-type", b"application/json"), (b"x-forwarded-for", ip.encode())],
             "client": (ip, 1), "server": ("t", 80), "scheme": "http", "http_version": "1.1", "root_path": ""}
    sent, out = [False], {}

    async def receive():
        if sent[0]:
            return {"type": "http.disconnect"}
        sent[0] = True
        return {"type": "http.request", "body": raw, "more_body": False}

    async def send(msg):
        if msg["type"] == "http.response.start":
            out["status"] = msg["status"]
        elif msg["type"] == "http.response.body":
            out["body"] = out.get("body", b"") + msg.get("body", b"")

    asyncio.run(app(scope, receive, send))
    return out["status"], json.loads(out["body"] or b"null")


class FakeR2:
    def __init__(self):
        self.objects = {}

    def url(self, method, key, expires):
        return f"https://r2.test/{method}/{key}?exp={expires}"

    def head_size(self, key):
        return self.objects.get(key)


class FakeRunPod:
    def __init__(self):
        self.submitted, self.state = [], {}

    def submit(self, payload, webhook=None):
        rid = f"rp-{len(self.submitted) + 1}"
        self.submitted.append((payload, webhook))
        self.state[rid] = {"id": rid, "status": "IN_QUEUE"}
        return rid

    def status(self, rid):
        return self.state[rid]


def make(**kw):
    s = appmod.Settings(webhook_secret="hook", public_api_url="https://api.test", **kw)
    r2, rp, store = FakeR2(), FakeRunPod(), MemoryStore()
    app = appmod.create_app(s, store, r2, rp, turnstile=lambda *a: True)
    app.state.test_store = store
    return app, r2, rp


NEW = {"filename": "m.mp4", "size_bytes": 1000, "content_type": "video/mp4", "consent": True}
START = {"format": {"discipline": "doubles", "points_per_game": 15, "cap": 17, "games_to_win": 2},
         "ours": {"label": "Teal pair", "colour": "teal"}, "theirs": {"label": "Red pair", "colour": "red"},
         "our_row": "top", "user_finals": {"3": {"ours": 15, "theirs": 17}}}


def test_full_teaser_flow_with_polling():
    app, r2, rp = make()
    st, j = call(app, "POST", "/jobs", NEW)
    assert st == 201 and j["upload_url"].startswith("https://r2.test/PUT/uploads/")
    jid = j["job_id"]
    st, j = call(app, "POST", f"/jobs/{jid}/start", START)
    assert st == 409  # not uploaded yet
    r2.objects[_job_key(app, jid)] = 1000
    st, j = call(app, "POST", f"/jobs/{jid}/start", START)
    assert st == 202 and j["status"] == "queued"
    payload, hook = rp.submitted[0]
    assert payload["mode"] == "teaser" and payload["source"]["ref"].startswith("https://r2.test/GET/")
    assert payload["teams"]["T"]["players"] == [{"id": "T1", "label": "T1"}, {"id": "T2", "label": "T2"}]
    assert payload["user_finals"] == {"3": {"T": 15, "O": 17}}
    assert hook == "https://api.test/webhooks/runpod/hook"
    assert call(app, "POST", f"/jobs/{jid}/start", START)[0] == 200  # idempotent, no second run
    assert len(rp.submitted) == 1
    rp.state["rp-1"] = {"id": "rp-1", "status": "COMPLETED", "output": {"report": {"schema_version": "2.0"}}}
    st, j = call(app, "GET", f"/jobs/{jid}")
    assert j["status"] == "teaser_ready" and j["report"] == {"schema_version": "2.0"}
    assert "object_key" not in j and "runpod_id" not in j  # internals never leave the API


def test_webhook_delivers_result_and_checks_secret():
    app, r2, rp = make()
    jid = call(app, "POST", "/jobs", NEW)[1]["job_id"]
    r2.objects[_job_key(app, jid)] = 1000
    call(app, "POST", f"/jobs/{jid}/start", START)
    done = {"id": "rp-1", "status": "COMPLETED", "output": {"failure": {"code": "no_scoreboard", "detail": "x"}}}
    assert call(app, "POST", "/webhooks/runpod/wrong", done)[0] == 403
    assert call(app, "POST", "/webhooks/runpod/hook", done)[0] == 200
    j = call(app, "GET", f"/jobs/{jid}")[1]
    assert j["status"] == "failed" and j["error"]["code"] == "no_scoreboard" and "scoreboard" in j["error"]["message"]


def test_guards():
    app, _, _ = make(jobs_per_ip_per_day=2)
    assert call(app, "POST", "/jobs", {**NEW, "consent": False})[0] == 400
    assert call(app, "POST", "/jobs", {**NEW, "content_type": "application/pdf"})[0] == 415
    assert call(app, "POST", "/jobs", {**NEW, "size_bytes": 3 * 1024 ** 3})[0] == 413
    assert call(app, "POST", "/jobs", NEW, ip="9.9.9.9")[0] == 201
    assert call(app, "POST", "/jobs", NEW, ip="9.9.9.9")[0] == 201
    assert call(app, "POST", "/jobs", NEW, ip="9.9.9.9")[0] == 429
    assert call(app, "GET", "/jobs/nope")[0] == 404


def test_daily_gpu_cap():
    app, r2, rp = make(jobs_per_day=1)
    ids = [call(app, "POST", "/jobs", NEW, ip=f"5.5.5.{i}")[1]["job_id"] for i in range(2)]
    for jid in ids:
        r2.objects[_job_key(app, jid)] = 10
    assert call(app, "POST", f"/jobs/{ids[0]}/start", START)[0] == 202
    assert call(app, "POST", f"/jobs/{ids[1]}/start", START)[0] == 503
    assert len(rp.submitted) == 1


def test_bad_finals_rejected():
    app, r2, _ = make()
    jid = call(app, "POST", "/jobs", NEW)[1]["job_id"]
    r2.objects[_job_key(app, jid)] = 10
    assert call(app, "POST", f"/jobs/{jid}/start", {**START, "user_finals": {"9": {"ours": 1, "theirs": 2}}})[0] == 400


def _job_key(app, jid):
    return app.state.test_store.get(f"job:{jid}")["object_key"]


def test_crash_reports_generic_failure():
    app, r2, rp = make()
    jid = call(app, "POST", "/jobs", NEW)[1]["job_id"]
    r2.objects[_job_key(app, jid)] = 1000
    call(app, "POST", f"/jobs/{jid}/start", START)
    rp.state["rp-1"] = {"id": "rp-1", "status": "FAILED", "error": "Traceback ..."}
    j = call(app, "GET", f"/jobs/{jid}")[1]
    assert j["status"] == "failed" and j["error"]["code"] == "worker_failed"
    assert "Traceback" not in json.dumps(j)  # internals never reach the user
