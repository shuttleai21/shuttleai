"""Analytics files, events, feedback, admin and retention, with fake R2 / RunPod (no network)."""
from datetime import datetime, timedelta, timezone

import app as appmod
from analytics import Analytics, summarise
from store import MemoryStore
from tests.test_api import NEW, START, FakeR2, FakeRunPod, _job_key, call

TOKEN = {"Authorization": "Bearer adm1n"}


def make():
    s = appmod.Settings(webhook_secret="hook", public_api_url="https://api.test", coupons={"TESTER": 5},
                        admin_token="adm1n", cpu_rate_per_s=0.0001)
    r2, gpu, cpu, store = FakeR2(), FakeRunPod(), FakeRunPod(), MemoryStore()
    A = Analytics(r2, store, "k", sync=True)
    app = appmod.create_app(s, store, r2, gpu, turnstile=lambda *a: True, runpod_teaser=cpu, analytics=A)
    app.state.test_store = store
    return app, r2, gpu, cpu, store, A


def test_job_lifecycle_lands_in_one_file_per_job():
    app, r2, gpu, cpu, store, A = make()
    call(app, "POST", "/events", {"type": "visit", "data": {"mobile": True}})
    call(app, "POST", "/events", {"type": "file_chosen"})
    jid = call(app, "POST", "/jobs", NEW)[1]["job_id"]
    r2.objects[_job_key(app, jid)] = 1000
    call(app, "POST", f"/jobs/{jid}/start", START)
    call(app, "POST", "/events", {"type": "cold_start", "job_id": jid, "data": {"ms": 13181}})
    call(app, "POST", "/events", {"type": "upload_done", "job_id": jid, "data": {"upload_s": 36, "mbps": 39.8, "height": 720}})
    doc = {"schema_version": "2.0", "score": {"points": [1, 2]}, "insights": [{"id": "closing"}],
           "coverage": {"notes": ["Game 3: 1 final point(s) not shown; added from your final score."]}}
    cpu.state["rp-1"] = {"id": "rp-1", "status": "COMPLETED", "delayTime": 3000, "executionTime": 42000,
                         "output": {"report": doc, "worker_version": "0.4.1"}}
    call(app, "GET", f"/jobs/{jid}")
    call(app, "POST", "/events", {"type": "teaser_view", "job_id": jid})
    call(app, "POST", "/events", {"type": "insight_vote", "job_id": jid, "data": {"insight": "closing", "vote": "down", "comment": "wrong game"}})
    call(app, "POST", f"/jobs/{jid}/unlock", {"coupon": "tester"})
    full = {"schema_version": "2.0", "rallies": [{}, {}], "quality": {"stages": {
        "court": {"status": "ok", "seconds": 30}, "shuttle": {"status": "ok", "seconds": 200, "metric": "tracked 70 of 77"},
        "rallies": {"status": "gated", "seconds": 0}}}}
    gpu.state["rp-1"] = {"id": "rp-1", "status": "COMPLETED", "delayTime": 90000, "executionTime": 600000,
                         "output": {"report": full, "worker_version": "0.4.1"}}
    call(app, "GET", f"/jobs/{jid}")
    files = [k for k in r2.json if k.startswith("analytics/jobs/")]
    assert len(files) == 1 and files[0].endswith(f"/{jid}.json")
    a = r2.json[files[0]]
    assert a["teaser"] == {"queue_s": 3.0, "exec_s": 42.0, "worker": "0.4.1", "points": 2, "insights": 1, "finals_filled": True}
    assert a["full"]["coverage"] == "tracked 70 of 77" and a["full"]["gated"] == ["rallies"] and a["full"]["exec_s"] == 600.0
    assert a["client"]["cold_start_ms"] == 13181 and a["upload"]["mbps"] == 39.8 and a["start"]["tap"] is True
    assert a["votes"][0]["insight"] == "closing" and a["votes"][0]["comment"] == "wrong game"
    assert "label" not in str(a) and "Teal" not in str(a)                  # no team labels stored
    st, j = call(app, "GET", "/admin/stats?days=7", headers=TOKEN)
    assert st == 200
    f = {x["step"]: x["n"] for x in j["summary"]["funnel"]}
    assert f["visit"] == 1 and f["file_chosen"] == 1 and f["created"] == 1 and f["teaser_ready"] == 1 and f["full_ready"] == 1
    assert j["summary"]["timings"]["teaser_exec_s"] == 42.0 and j["summary"]["votes"]["closing"]["down"] == 1
    assert j["summary"]["devices"] == {"phone": 1} and j["summary"]["cost"]["teaser_usd"] == 0.004
    assert any(k.startswith("GET /jobs/{id}") for k in j["summary"]["timings"]["api_ms_by_route"])


def test_admin_needs_token():
    app, *_ = make()
    assert call(app, "GET", "/admin/stats")[0] == 404
    assert call(app, "GET", "/admin/stats", headers={"Authorization": "Bearer nope"})[0] == 404


def test_feedback_stored_and_status_change():
    app, r2, *_ = make()
    assert call(app, "POST", "/feedback", {"purpose": "nope", "message": "hello"})[0] == 400
    assert call(app, "POST", "/feedback", {"purpose": "other", "message": "hi there", "email": "bad"})[0] == 400
    st, j = call(app, "POST", "/feedback", {"purpose": "privacy", "message": "please delete my data", "email": "a@b.co"})
    assert st == 201
    key = next(k for k in r2.json if k.startswith("analytics/feedback/"))
    assert r2.json[key]["email"] == "a@b.co" and r2.json[key]["status"] == "new"
    day, fid = key.split("/")[2], key.split("/")[3][:-5]
    _, s = call(app, "GET", "/admin/stats", headers=TOKEN)
    assert s["summary"]["feedback"]["privacy_requests"] == 1
    assert call(app, "POST", f"/admin/feedback/{day}/{fid}", {"status": "closed"}, headers=TOKEN)[0] == 200
    assert r2.json[key]["status"] == "closed"


def test_events_ignore_unknown_and_unknown_job():
    app, r2, *_ = make()
    assert call(app, "POST", "/events", {"type": "rm -rf", "data": {"x": 1}})[0] == 204
    assert call(app, "POST", "/events", {"type": "teaser_view", "job_id": "nope"})[0] == 204
    assert not [k for k in r2.json if k.startswith("analytics/jobs/")]


def test_retention_warns_and_moves_to_archive_after_90_days():
    r2, store = FakeR2(), MemoryStore()
    now = datetime(2027, 4, 10, tzinfo=timezone.utc)
    A = Analytics(r2, store, "k", sync=True, now=lambda: now)
    old, warn, fresh = [(now - timedelta(days=d)).strftime("%Y%m%d") for d in (95, 85, 1)]
    for d in (old, warn, fresh):
        r2.put_json(f"analytics/jobs/{d}/j{d}.json", {"job_id": d})
    r2.put_json(f"analytics/daily/{old}.json", {"counters": {}})
    ret = A.retention()
    assert ret["oldest"] == old and ret["warn"] is True
    assert A.housekeep() == 2
    assert f"archive/analytics/jobs/{old}/j{old}.json" in r2.json and f"archive/analytics/daily/{old}.json" in r2.json
    assert f"analytics/jobs/{old}/j{old}.json" not in r2.json and f"analytics/jobs/{warn}/j{warn}.json" in r2.json
    assert A.retention()["warn"] is True and A.retention()["oldest"] == warn


def test_visitors_are_unique_per_day_only():
    r2, store = FakeR2(), MemoryStore()
    t = [datetime(2027, 1, 1, tzinfo=timezone.utc)]
    A = Analytics(r2, store, "k", sync=True, now=lambda: t[0])
    assert A.visitor("1.1.1.1", "ua") and not A.visitor("1.1.1.1", "ua")
    t[0] += timedelta(days=1)
    assert A.visitor("1.1.1.1", "ua")      # new day, new salt: not linkable to yesterday


def test_summarise_empty():
    s = summarise({"jobs": [], "daily": [], "feedback": []})
    assert s["funnel"][0]["n"] == 0 and s["cost"]["full_usd"] is None
