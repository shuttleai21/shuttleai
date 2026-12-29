"""API flow with fake R2/RunPod (no network). Minimal ASGI client: no httpx needed."""
import asyncio
import json
import os

os.environ["SHUTTLEAI_API_AUTOSTART"] = "0"

import app as appmod  # noqa: E402
from analytics import Analytics  # noqa: E402
from store import MemoryStore  # noqa: E402


def call(app, method, path, body=None, ip="1.2.3.4", headers=None):
    raw = json.dumps(body).encode() if body is not None else b""
    path, _, qs = path.partition("?")
    hdrs = [(b"content-type", b"application/json"), (b"x-forwarded-for", ip.encode()), (b"user-agent", b"test")]
    hdrs += [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    scope = {"type": "http", "method": method, "path": path, "raw_path": path.encode(), "query_string": qs.encode(),
             "headers": hdrs,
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
    return out["status"], json.loads(out.get("body") or b"null")


class FakeR2:
    def __init__(self):
        self.objects, self.json = {}, {}

    def url(self, method, key, expires):
        return f"https://r2.test/{method}/{key}?exp={expires}"

    def head_size(self, key):
        return self.objects.get(key)

    # server-side JSON objects (analytics/feedback), kept in memory
    def put_json(self, key, obj):
        self.json[key] = json.loads(json.dumps(obj))

    def get_json(self, key):
        return self.json.get(key)

    def delete(self, key):
        self.json.pop(key, None)

    def list(self, prefix, limit=10000):
        return sorted(k for k in self.json if k.startswith(prefix))[:limit]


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
    app = appmod.create_app(s, store, r2, rp, turnstile=lambda *a: True, analytics=Analytics(r2, store, "k", sync=True))
    app.state.test_store = store
    return app, r2, rp


NEW = {"filename": "m.mp4", "size_bytes": 1000, "content_type": "video/mp4", "consent": True}
START = {"format": {"discipline": "doubles", "points_per_game": 15, "cap": 17, "games_to_win": 2},
         "ours": {"label": "Teal pair", "colour": "teal"}, "theirs": {"label": "Red pair", "colour": "red"},
         "our_row": "top", "user_finals": {"3": {"ours": 15, "theirs": 17}}, "our_tap": {"t": 400.0, "x": 640, "y": 330}}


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
    assert payload["our_tap"] == {"t": 400.0, "x": 640.0, "y": 330.0}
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


def _ready_job(app, r2, rp):
    jid = call(app, "POST", "/jobs", NEW)[1]["job_id"]
    r2.objects[_job_key(app, jid)] = 1000
    call(app, "POST", f"/jobs/{jid}/start", START)
    rp.state["rp-1"] = {"id": "rp-1", "status": "COMPLETED", "output": {"report": {"schema_version": "2.0"}}}
    assert call(app, "GET", f"/jobs/{jid}")[1]["status"] == "teaser_ready"
    return jid


def test_coupon_unlock_runs_full_with_same_params():
    app, r2, rp = make(coupons={"TESTER": 2})
    jid = _ready_job(app, r2, rp)
    assert call(app, "POST", f"/jobs/{jid}/unlock", {"coupon": "nope"})[0] == 400
    st, j = call(app, "POST", f"/jobs/{jid}/unlock", {"coupon": " tester "})
    assert st == 202 and j["unlocked"] == {"via": "coupon"} and j["full_status"] == "queued"
    full, hook = rp.submitted[-1]
    teaser = rp.submitted[0][0]
    assert full["mode"] == "full" and full["source"]["ref"].startswith("https://r2.test/GET/")
    assert {k: full[k] for k in ("format", "teams", "our_row", "user_finals")} == {k: teaser[k] for k in ("format", "teams", "our_row", "user_finals")}
    assert call(app, "POST", f"/jobs/{jid}/unlock", {"coupon": "TESTER"})[0] == 200  # idempotent
    assert len(rp.submitted) == 2
    rp.state["rp-2"] = {"id": "rp-2", "status": "COMPLETED", "output": {"report": {"schema_version": "2.0", "job": {"stage": "full"}}}}
    j = call(app, "GET", f"/jobs/{jid}")[1]
    assert j["full_status"] == "ready" and j["full_report"]["job"]["stage"] == "full"
    assert "coupon" not in j  # the code itself never comes back
    assert full["overlay_put_url"].startswith(f"https://r2.test/PUT/overlays/{jid}.json")
    st, _ = call(app, "GET", f"/jobs/{jid}/overlay")
    assert st == 307


def test_coupon_cap_and_refund_when_full_not_available():
    app, r2, rp = make(coupons={"ONE": 1})
    a = _ready_job(app, r2, rp)
    assert call(app, "POST", f"/jobs/{a}/unlock", {"coupon": "ONE"})[0] == 202
    # worker has no full mode yet -> unavailable, coupon use refunded
    rp.state["rp-2"] = {"id": "rp-2", "status": "COMPLETED", "output": {"failure": {"code": "unknown_mode", "detail": ""}}}
    j = call(app, "GET", f"/jobs/{a}")[1]
    assert j["full_status"] == "unavailable" and "development" in j["full_error"]["message"] and "unlocked" not in j
    # refunded: the single-use coupon works again (here, on the same job)
    assert call(app, "POST", f"/jobs/{a}/unlock", {"coupon": "ONE"})[0] == 202
    # now used up for anyone else
    app2_job = a
    rp.state["rp-3"] = {"id": "rp-3", "status": "IN_PROGRESS"}
    assert call(app, "GET", f"/jobs/{app2_job}")[1]["full_status"] == "running"


def test_overlay_hidden_until_full_ready():
    app, r2, rp = make(coupons={"Z": 1})
    jid = _ready_job(app, r2, rp)
    assert call(app, "GET", f"/jobs/{jid}/overlay")[0] == 404
    call(app, "POST", f"/jobs/{jid}/unlock", {"coupon": "Z"})
    assert call(app, "GET", f"/jobs/{jid}/overlay")[0] == 404


def test_coupon_needs_ready_teaser_and_limits_guessing():
    app, r2, rp = make(coupons={"X1": 5})
    jid = call(app, "POST", "/jobs", NEW)[1]["job_id"]
    assert call(app, "POST", f"/jobs/{jid}/unlock", {"coupon": "X1"})[0] == 409
    ready = _ready_job(app, r2, rp)
    codes = [call(app, "POST", f"/jobs/{ready}/unlock", {"coupon": f"GUESS{i}"}, ip="7.7.7.7")[0] for i in range(11)]
    assert codes[:10] == [400] * 10 and codes[10] == 429


def test_parse_coupons():
    assert appmod._parse_coupons("a:3, B2 :1,bad,c:x,") == {"A": 3, "B2": 1}


def test_teaser_on_cpu_endpoint_full_on_gpu_with_teaser_reused():
    s = appmod.Settings(webhook_secret="hook", public_api_url="https://api.test", coupons={"TESTER": 5})
    r2, gpu, cpu, store = FakeR2(), FakeRunPod(), FakeRunPod(), MemoryStore()
    app = appmod.create_app(s, store, r2, gpu, turnstile=lambda *a: True, runpod_teaser=cpu,
                            analytics=Analytics(r2, store, "k", sync=True))
    app.state.test_store = store
    jid = call(app, "POST", "/jobs", NEW)[1]["job_id"]
    r2.objects[_job_key(app, jid)] = 1000
    assert call(app, "POST", f"/jobs/{jid}/start", START)[0] == 202
    assert len(cpu.submitted) == 1 and not gpu.submitted          # teaser -> CPU endpoint
    doc = {"schema_version": "2.0", "score": {"points": [{"i": 1}]}}
    cpu.state["rp-1"] = {"id": "rp-1", "status": "COMPLETED", "output": {"report": doc}}
    assert call(app, "GET", f"/jobs/{jid}")[1]["status"] == "teaser_ready"   # polled on the CPU endpoint
    assert call(app, "POST", f"/jobs/{jid}/unlock", {"coupon": "tester"})[0] == 202
    payload, _ = gpu.submitted[0]                                  # full -> GPU endpoint
    assert payload["mode"] == "full" and payload["teaser_report"] == doc
    assert len(cpu.submitted) == 1
    gpu.state["rp-1"] = {"id": "rp-1", "status": "IN_PROGRESS"}
    assert call(app, "GET", f"/jobs/{jid}")[1]["full_status"] == "running"
