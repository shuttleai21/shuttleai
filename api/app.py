"""shuttleAI public API (no login). Render web service.

Flow:  POST /jobs                 -> presigned PUT; the browser uploads straight to R2
       POST /jobs/{id}/start      -> checks the upload, sends a presigned GET to RunPod (teaser)
       GET  /jobs/{id}            -> status, then the teaser document (polls RunPod if needed)
       POST /webhooks/runpod/{s}  -> RunPod pushes the result (polling is the fallback)
Payments (Razorpay) and the full report come in the next block.

Guardrails: consent checkbox required, Turnstile, per-IP and global daily caps (the GPU
spend cap), 72 h job TTL, uploads auto-deleted by the bucket's 1-day lifecycle rule.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from pydantic import BaseModel, Field, ValidationError, field_validator
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from analytics import FEEDBACK_PURPOSES, JOB_EVENTS, PRE_JOB_EVENTS, Analytics, clean, summarise

TTL = 72 * 3600
DAY = 24 * 3600
VIDEO_EXT = {"video/mp4": "mp4", "video/quicktime": "mov", "video/webm": "webm", "video/x-matroska": "mkv",
             "video/3gpp": "3gp", "video/x-msvideo": "avi"}


@dataclass
class Settings:
    app_env: str = "dev"
    max_upload_mb: int = 2048
    jobs_per_ip_per_day: int = 5
    jobs_per_day: int = 200
    allowed_origins: list[str] = field(default_factory=lambda: ["http://localhost:5173"])
    public_api_url: str | None = None
    webhook_secret: str | None = None
    turnstile_secret: str | None = None
    coupons: dict[str, int] = field(default_factory=dict)  # CODE -> max uses (testers; Razorpay later)
    coupon_tries_per_ip_per_day: int = 10
    admin_token: str | None = None
    analytics_secret: str = ""
    gpu_rate_per_s: float = 0.000208   # RunPod 24 GB flex ~ $0.75/h; override in Render
    cpu_rate_per_s: float = 0.0        # set CPU_RATE_PER_S from the RunPod CPU pricing page

    @classmethod
    def from_env(cls) -> "Settings":
        e = os.environ
        s = cls(
            app_env=e.get("APP_ENV", "dev"),
            max_upload_mb=int(e.get("MAX_UPLOAD_MB", 2048)),
            jobs_per_ip_per_day=int(e.get("JOBS_PER_IP_PER_DAY", 5)),
            jobs_per_day=int(e.get("JOBS_PER_DAY", 200)),
            allowed_origins=[o.strip() for o in e.get("ALLOWED_ORIGINS", "http://localhost:5173").split(",") if o.strip()],
            public_api_url=e.get("PUBLIC_API_URL"),
            webhook_secret=e.get("WEBHOOK_SECRET"),
            turnstile_secret=e.get("TURNSTILE_SECRET"),
            coupons=_parse_coupons(e.get("COUPONS", "")),
            admin_token=e.get("ADMIN_TOKEN") or None,
            analytics_secret=e.get("ANALYTICS_SECRET") or e.get("WEBHOOK_SECRET") or "",
            gpu_rate_per_s=float(e.get("GPU_RATE_PER_S", 0.000208)),
            cpu_rate_per_s=float(e.get("CPU_RATE_PER_S", 0.0)),
        )
        if s.app_env == "prod":
            missing = [k for k in ("REDIS_URL", "TURNSTILE_SECRET", "WEBHOOK_SECRET", "PUBLIC_API_URL",
                                   "R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET",
                                   "RUNPOD_API_KEY", "RUNPOD_ENDPOINT_ID") if not e.get(k)]
            if missing:
                raise RuntimeError(f"prod config missing: {', '.join(missing)}")
        return s


# ---------- request bodies ----------

class CreateJob(BaseModel):
    filename: str = Field(max_length=200)
    size_bytes: int = Field(gt=0)
    content_type: str
    consent: bool
    turnstile_token: str | None = None


class Feedback(BaseModel):
    purpose: str
    message: str = Field(min_length=3, max_length=4000)
    email: str | None = Field(default=None, max_length=200)
    job_id: str | None = Field(default=None, max_length=40)
    section: str | None = Field(default=None, max_length=60)
    context: dict | None = None
    turnstile_token: str | None = None

    @field_validator("purpose")
    @classmethod
    def _purpose(cls, v):
        if v not in FEEDBACK_PURPOSES:
            raise ValueError("unknown purpose")
        return v

    @field_validator("email")
    @classmethod
    def _email(cls, v):
        if v and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", v.strip()):
            raise ValueError("that email address doesn't look right")
        return v.strip() if v else None


class Unlock(BaseModel):
    coupon: str = Field(min_length=3, max_length=40)


class Team(BaseModel):
    label: str = Field(min_length=1, max_length=30)
    colour: str = Field(default="", max_length=20)


class FormatIn(BaseModel):
    discipline: str = Field(pattern="^(singles|doubles)$")
    points_per_game: int = Field(ge=5, le=30)
    cap: int = Field(ge=5, le=40)
    games_to_win: int = Field(ge=1, le=3)


class Tap(BaseModel):
    t: float = Field(ge=0)
    x: float = Field(ge=0, le=8000)
    y: float = Field(ge=0, le=8000)


class StartJob(BaseModel):
    format: FormatIn
    ours: Team = Team(label="Our team")
    theirs: Team = Team(label="Opponent")
    our_row: str = Field(default="top", pattern="^(top|bottom)$")
    our_tap: Tap | None = None  # one of our players, tapped on a frame: pins which shirts are ours
    user_finals: dict[int, dict[str, int]] | None = None  # {3: {"ours": 15, "theirs": 17}}

    @field_validator("user_finals")
    @classmethod
    def _finals(cls, v):
        if v is None:
            return v
        for g, s in v.items():
            if not (1 <= g <= 5) or set(s) != {"ours", "theirs"} or any(not 0 <= x <= 40 for x in s.values()):
                raise ValueError("user_finals: {game: {'ours': n, 'theirs': n}}")
        return v


# ---------- app ----------

def create_app(settings: Settings, store, r2, runpod, turnstile=None, runpod_teaser=None, analytics=None) -> Starlette:
    """runpod = GPU endpoint (full report). runpod_teaser = CPU endpoint for teasers; when it isn't
    configured, teasers go to the GPU endpoint as before."""
    turnstile = turnstile or _turnstile_verify
    A = analytics or Analytics(r2, store, settings.analytics_secret)
    rp_teaser = runpod_teaser or runpod

    def teaser_rp(job: dict):
        # Poll a teaser on the endpoint it was sent to (jobs started before the switch used the GPU one).
        return rp_teaser if job.get("teaser_endpoint", "gpu") == "cpu" else runpod

    def now():
        return datetime.now(timezone.utc)

    def err(code: str, status: int, msg: str = ""):
        return JSONResponse({"error": code, "message": msg}, status_code=status)

    def client_ip(req: Request) -> str:
        fwd = req.headers.get("x-forwarded-for", "")
        return fwd.split(",")[0].strip() or (req.client.host if req.client else "unknown")

    async def body(req: Request, model):
        try:
            return model.model_validate(await req.json()), None
        except (ValidationError, ValueError) as e:
            msg = e.errors()[0]["msg"] if isinstance(e, ValidationError) else "invalid JSON"
            return None, err("bad_request", 400, msg)

    def public(job: dict) -> dict:
        keep = ("id", "status", "created_at", "expires_at", "report", "error", "unlocked",
                "full_status", "full_report", "full_error")
        return {k: job[k] for k in keep if k in job}

    async def health(req):
        return JSONResponse({"ok": True})

    async def create_job(req: Request):
        data, bad = await body(req, CreateJob)
        if bad:
            return bad
        if not data.consent:
            return err("consent_required", 400, "Confirm you have the right to upload this video.")
        ext = VIDEO_EXT.get(data.content_type.lower())
        if not ext:
            return err("unsupported_type", 415, "Upload a video file (MP4, MOV, WebM, MKV).")
        if data.size_bytes > settings.max_upload_mb * 1024 * 1024:
            return err("too_large", 413, f"Max {settings.max_upload_mb} MB.")
        ip = client_ip(req)
        if settings.turnstile_secret and not turnstile(settings.turnstile_secret, data.turnstile_token, ip):
            return err("bot_check_failed", 403)
        day = now().strftime("%Y%m%d")
        if store.incr(f"rl:ip:{ip}:{day}", DAY) > settings.jobs_per_ip_per_day:
            return err("rate_limited", 429, "Daily limit for this network reached. Try again tomorrow.")
        job_id = secrets.token_urlsafe(12)
        key = f"uploads/{day}/{job_id}.{ext}"
        t = now()
        job = {"id": job_id, "status": "awaiting_upload", "object_key": key, "size_bytes": data.size_bytes,
               "created_at": t.isoformat(), "expires_at": (t + timedelta(seconds=TTL)).isoformat()}
        A.job_event(job, "created", {"size_mb": round(data.size_bytes / 1e6, 1), "type": ext}, section="upload")
        store.set(f"job:{job_id}", job, TTL)
        return JSONResponse({"job_id": job_id, "upload_url": r2.url("PUT", key, 3600), "upload_method": "PUT",
                             "upload_expires_s": 3600}, status_code=201)

    async def start_job(req: Request):
        job = store.get(f"job:{req.path_params['job_id']}")
        if not job:
            return err("not_found", 404)
        if job["status"] != "awaiting_upload":
            return JSONResponse(public(job))  # idempotent: second start is a no-op
        data, bad = await body(req, StartJob)
        if bad:
            return bad
        size = r2.head_size(job["object_key"])
        if size is None:
            return err("upload_missing", 409, "Upload not finished yet.")
        if size > settings.max_upload_mb * 1024 * 1024:
            return err("too_large", 413)
        day = now().strftime("%Y%m%d")
        if store.incr(f"cap:{day}", DAY) > settings.jobs_per_day:  # GPU spend cap
            return err("busy", 503, "We've hit today's analysis limit. Please try again tomorrow.")
        payload = teaser_payload(job, data, r2.url("GET", job["object_key"], 3 * 3600))
        try:
            run_id = rp_teaser.submit(payload, webhook=hook_url())
        except Exception:  # noqa: BLE001
            return err("worker_unavailable", 502, "Analysis service unavailable, try again shortly.")
        A.job_event(job, "started", {"discipline": data.format.discipline, "points_per_game": data.format.points_per_game,
                                     "tap": data.our_tap is not None, "finals": bool(data.user_finals),
                                     "endpoint": "cpu" if runpod_teaser else "gpu"}, section="start")
        job.update(status="queued", runpod_id=run_id, last_poll=0, teaser_endpoint="cpu" if runpod_teaser else "gpu",
                   params={k: v for k, v in payload.items() if k not in ("source", "mode")})
        store.set(f"job:{job['id']}", job, TTL)
        store.set(f"rp:{run_id}", {"job_id": job["id"], "kind": "teaser"}, TTL)
        return JSONResponse(public(job), status_code=202)

    async def unlock_job(req: Request):
        job = store.get(f"job:{req.path_params['job_id']}")
        if not job:
            return err("not_found", 404)
        if job.get("unlocked"):
            return JSONResponse(public(job))  # idempotent
        if job["status"] != "teaser_ready":
            return err("not_ready", 409, "The preview has to finish first.")
        data, bad = await body(req, Unlock)
        if bad:
            return bad
        day = now().strftime("%Y%m%d")
        if store.incr(f"rl:coupon:{client_ip(req)}:{day}", DAY) > settings.coupon_tries_per_ip_per_day:
            return err("rate_limited", 429, "Too many coupon attempts today.")
        code = data.coupon.strip().upper()
        cap = settings.coupons.get(code)
        if not cap:
            A.count("coupon_invalid")
            return err("invalid_coupon", 400, "That coupon code isn't valid.")
        if store.incr(f"coupon:{code}:used", 365 * DAY) > cap:
            store.incr(f"coupon:{code}:used", 365 * DAY, by=-1)
            A.count("coupon_used_up")
            return err("coupon_used_up", 410, "That coupon has been fully used.")
        overlay_key = f"overlays/{job['id']}.json"
        payload = {**job["params"], "mode": "full", "source": {"kind": "url", "ref": r2.url("GET", job["object_key"], 3 * 3600)},
                   "overlay_put_url": r2.url("PUT", overlay_key, 3 * 3600),
                   "teaser_report": job.get("report")}  # the GPU skips re-reading the scoreboard
        try:
            run_id = runpod.submit(payload, webhook=hook_url())
        except Exception:  # noqa: BLE001
            store.incr(f"coupon:{code}:used", 365 * DAY, by=-1)
            return err("worker_unavailable", 502, "Analysis service unavailable, try again shortly. Your coupon wasn't used.")
        job.update(unlocked={"via": "coupon"}, coupon=code, full_status="queued", full_runpod_id=run_id, full_last_poll=0,
                   overlay_key=overlay_key)
        A.job_event(job, "unlocked", {"via": "coupon"}, section="unlock")
        store.set(f"job:{job['id']}", job, TTL)
        store.set(f"rp:{run_id}", {"job_id": job["id"], "kind": "full"}, TTL)
        return JSONResponse(public(job), status_code=202)

    def apply_full(job: dict, st: dict) -> dict:
        s = st.get("status")
        if s == "IN_QUEUE":
            job["full_status"] = "queued"
        elif s == "IN_PROGRESS":
            job["full_status"] = "running"
        elif s == "COMPLETED" and "report" in (st.get("output") or {}):
            rep = st["output"]["report"]
            job.update(full_status="ready", full_report=rep)
            stages = (rep.get("quality") or {}).get("stages", {})
            A.job_event(job, "full_ready", {**_run_times(st), "worker": st["output"].get("worker_version"),
                                            "stage_s": {k: v.get("seconds") for k, v in stages.items()},
                                            "gated": [k for k, v in stages.items() if v.get("status") == "gated"],
                                            "coverage": (stages.get("shuttle") or {}).get("metric"),
                                            "rallies": len(rep.get("rallies") or [])}, section="full")
        elif s in ("COMPLETED", "FAILED", "CANCELLED", "TIMED_OUT"):
            code = ((st.get("output") or {}).get("failure") or {}).get("code", "worker_failed" if s == "FAILED" else s.lower())
            job.update(full_status="unavailable" if code == "unknown_mode" else "failed", full_error=_full_error(code))
            A.job_event(job, "full_failed", {**_run_times(st), "failure": code}, section="full")
            if job.get("coupon"):  # nothing delivered: give the coupon use back
                store.incr(f"coupon:{job['coupon']}:used", 365 * DAY, by=-1)
                job["coupon_refunded"] = True
                job.pop("unlocked", None)
                A.job_event(job, "refunded")
        return job

    def hook_url():
        return (f"{settings.public_api_url.rstrip('/')}/webhooks/runpod/{settings.webhook_secret}"
                if settings.public_api_url and settings.webhook_secret else None)

    def apply_result(job: dict, st: dict) -> dict:
        s = st.get("status")
        if s in ("IN_QUEUE",):
            job["status"] = "queued"
        elif s == "IN_PROGRESS":
            job["status"] = "running"
        elif s == "COMPLETED":
            out = st.get("output") or {}
            if "report" in out:
                rep = out["report"]
                job.update(status="teaser_ready", report=rep)
                notes = " ".join((rep.get("coverage") or {}).get("notes") or [])
                A.job_event(job, "teaser_ready", {**_run_times(st), "worker": out.get("worker_version"),
                                                  "points": len((rep.get("score") or {}).get("points") or []),
                                                  "insights": len(rep.get("insights") or []),
                                                  "finals_filled": ("from your final" in notes) if (job.get("params") or {}).get("user_finals") else None},
                            section="teaser")
            else:
                code = (out.get("failure") or {}).get("code", "unknown")
                job.update(status="failed", error=_user_error(code))
                A.job_event(job, "teaser_failed", {**_run_times(st), "failure": code}, section="teaser")
        elif s in ("FAILED", "CANCELLED", "TIMED_OUT"):  # crashed or timed out (not a handled failure)
            job.update(status="failed", error=_user_error("worker_failed"))
            A.job_event(job, "teaser_failed", {**_run_times(st), "failure": s.lower()}, section="teaser")
        return job

    async def get_job(req: Request):
        job = store.get(f"job:{req.path_params['job_id']}")
        if not job:
            return err("not_found", 404, "Job not found or expired (jobs are kept 72 hours).")
        if job["status"] in ("queued", "running") and time.time() - job.get("last_poll", 0) > 3:
            try:
                job = apply_result(job, teaser_rp(job).status(job["runpod_id"]))
            except Exception:  # noqa: BLE001 - keep serving the last known state
                pass
            job["last_poll"] = time.time()
            store.set(f"job:{job['id']}", job, TTL)
        if job.get("full_status") in ("queued", "running") and time.time() - job.get("full_last_poll", 0) > 3:
            try:
                job = apply_full(job, runpod.status(job["full_runpod_id"]))
            except Exception:  # noqa: BLE001
                pass
            job["full_last_poll"] = time.time()
            store.set(f"job:{job['id']}", job, TTL)
        return JSONResponse(public(job))

    async def overlay(req: Request):
        """Player boxes + shuttle path for the overlay player; short-lived link, full report only."""
        job = store.get(f"job:{req.path_params['job_id']}")
        if not job or job.get("full_status") != "ready" or not job.get("overlay_key"):
            return err("not_found", 404)
        from starlette.responses import RedirectResponse
        return RedirectResponse(r2.url("GET", job["overlay_key"], 600), status_code=307)

    async def runpod_webhook(req: Request):
        if not settings.webhook_secret or not secrets.compare_digest(req.path_params["secret"], settings.webhook_secret):
            return err("forbidden", 403)
        st = await req.json()
        ref = store.get(f"rp:{st.get('id')}")
        if not ref:
            return JSONResponse({"ok": True})  # unknown or expired: ack so RunPod stops retrying
        job = store.get(f"job:{ref['job_id']}")
        if job and ref.get("kind") == "full" and job.get("full_status") in ("queued", "running"):
            store.set(f"job:{job['id']}", apply_full(job, st), TTL)
        elif job and ref.get("kind", "teaser") == "teaser" and job["status"] in ("queued", "running"):
            store.set(f"job:{job['id']}", apply_result(job, st), TTL)
        return JSONResponse({"ok": True})

    # ---- analytics events from the browser (text/plain body: no CORS preflight, works with keepalive) ----
    async def events(req: Request):
        try:
            ev = json.loads((await req.body())[:8000] or b"{}")
        except ValueError:
            return Response(status_code=204)
        typ, ip = str(ev.get("type", ""))[:40], client_ip(req)
        day = now().strftime("%Y%m%d")
        if store.incr(f"rl:ev:{ip}:{day}", DAY) > 2000:
            return Response(status_code=204)
        data = clean(ev.get("data") or {})
        if typ in PRE_JOB_EVENTS:
            A.count(typ)
            if typ == "visit":
                A.visitor(ip, req.headers.get("user-agent", ""))
                A.count("device:" + ("phone" if data.get("mobile") else "desktop"))
        elif typ in JOB_EVENTS and ev.get("job_id"):
            job = store.get(f"job:{str(ev['job_id'])[:40]}")
            if job:
                if typ == "insight_vote":
                    A.job_event(job, typ, {k: data.get(k) for k in ("insight", "vote", "comment", "stage")}, section="votes", append=True)
                    A.count(f"vote:{data.get('vote')}")
                elif typ in ("cold_start",):
                    A.job_event(job, typ, {"cold_start_ms": data.get("ms")}, section="client")
                elif typ in ("upload_done", "upload_failed"):
                    A.job_event(job, typ, data, section="upload")
                elif typ == "teaser_scroll":
                    pct = max(float(data.get("pct") or 0), float(((job.get("a") or {}).get("engage") or {}).get("max_scroll_pct") or 0))
                    A.job_event(job, typ, {"max_scroll_pct": round(pct)}, section="engage")
                elif typ in ("fold_open", "overlay_play", "timeline_click", "feedback_link"):
                    A.job_event(job, typ, data, section="engage_log", append=True)
                else:
                    A.job_event(job, typ, data or None, section="engage" if data else None)
                store.set(f"job:{job['id']}", job, TTL)
        return Response(status_code=204)

    async def feedback(req: Request):
        data, bad = await body(req, Feedback)
        if bad:
            return bad
        ip = client_ip(req)
        if settings.turnstile_secret and not turnstile(settings.turnstile_secret, data.turnstile_token, ip):
            return err("bot_check_failed", 403, "The bot check failed. Reload the page and try again.")
        if store.incr(f"rl:fb:{ip}:{now().strftime('%Y%m%d')}", DAY) > 10:
            return err("rate_limited", 429, "Too many messages today. Please try again tomorrow.")
        fid = A.feedback(data.purpose, data.message, data.email, data.job_id, data.section, data.context)
        if data.job_id and (job := store.get(f"job:{data.job_id}")):
            A.job_event(job, "feedback_sent", {"purpose": data.purpose}, section="feedback", append=True)
            store.set(f"job:{job['id']}", job, TTL)
        return JSONResponse({"ok": True, "id": fid}, status_code=201)

    # ---- admin (ADMIN_TOKEN in Render; 404 when unset) ----
    def admin_ok(req: Request) -> bool:
        tok = req.headers.get("authorization", "").removeprefix("Bearer ").strip()
        return bool(settings.admin_token) and secrets.compare_digest(tok, settings.admin_token)

    async def admin_stats(req: Request):
        if not admin_ok(req):
            return err("not_found", 404)
        days = max(1, min(90, int(req.query_params.get("days", 7))))
        data = await asyncio.to_thread(A.load, days)
        ret = await asyncio.to_thread(A.retention)
        A.maybe_housekeep()
        recent = sorted(data["jobs"], key=lambda j: j.get("first", {}).get("created", ""), reverse=True)[:40]
        return JSONResponse({"days": days, "summary": summarise(data, settings.gpu_rate_per_s, settings.cpu_rate_per_s),
                             "retention": ret, "jobs": recent, "feedback": data["feedback"][:200]})

    async def admin_export(req: Request):
        if not admin_ok(req):
            return err("not_found", 404)
        days = max(1, min(180, int(req.query_params.get("days", 90))))
        archive = req.query_params.get("archive") == "1"
        return JSONResponse(await asyncio.to_thread(A.load, days, archive))

    async def admin_feedback_status(req: Request):
        if not admin_ok(req):
            return err("not_found", 404)
        status = (await req.json()).get("status")
        if status not in ("new", "replied", "closed"):
            return err("bad_request", 400, "status: new | replied | closed")
        key = f"analytics/feedback/{req.path_params['day']}/{req.path_params['fid']}.json"
        doc = await asyncio.to_thread(r2.get_json, key)
        if not doc:
            return err("not_found", 404)
        doc["status"] = status
        await asyncio.to_thread(r2.put_json, key, doc)
        return JSONResponse({"ok": True})

    routes = [
        Route("/health", health),
        Route("/events", events, methods=["POST"]),
        Route("/feedback", feedback, methods=["POST"]),
        Route("/admin/stats", admin_stats),
        Route("/admin/export", admin_export),
        Route("/admin/feedback/{day}/{fid}", admin_feedback_status, methods=["POST"]),
        Route("/jobs", create_job, methods=["POST"]),
        Route("/jobs/{job_id}", get_job),
        Route("/jobs/{job_id}/start", start_job, methods=["POST"]),
        Route("/jobs/{job_id}/unlock", unlock_job, methods=["POST"]),
        Route("/jobs/{job_id}/overlay", overlay),
        Route("/webhooks/runpod/{secret}", runpod_webhook, methods=["POST"]),
    ]
    mw = [Middleware(CORSMiddleware, allow_origins=settings.allowed_origins, allow_methods=["GET", "POST"],
                     allow_headers=["content-type", "authorization"]),
          Middleware(Timing, analytics=A)]
    return Starlette(routes=routes, middleware=mw)


class Timing:
    """Render-side latency per route (daily sum + count), for the admin timings table."""
    SKIP = ("/admin", "/webhooks", "/events")

    def __init__(self, app, analytics):
        self.app, self.A = app, analytics

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"].startswith(self.SKIP) or scope["method"] == "OPTIONS":
            return await self.app(scope, receive, send)
        t = time.monotonic()
        try:
            await self.app(scope, receive, send)
        finally:
            route = scope["method"] + " " + re.sub(r"/jobs/[^/]+", "/jobs/{id}", scope["path"])
            try:
                self.A.latency(route, (time.monotonic() - t) * 1000)
            except Exception:  # noqa: BLE001
                pass


def _run_times(st: dict) -> dict:
    """RunPod's own numbers: queue wait (delayTime) and execution (executionTime), in seconds."""
    return {"queue_s": round(st["delayTime"] / 1000, 1) if st.get("delayTime") is not None else None,
            "exec_s": round(st["executionTime"] / 1000, 1) if st.get("executionTime") is not None else None}


def teaser_payload(job: dict, data: StartJob, get_url: str) -> dict:
    n = 2 if data.format.discipline == "doubles" else 1
    teams = {
        "T": {"label": data.ours.label, "colour": data.ours.colour,
              "players": [{"id": f"T{i + 1}", "label": f"T{i + 1}"} for i in range(n)]},
        "O": {"label": data.theirs.label, "colour": data.theirs.colour,
              "players": [{"id": f"O{i + 1}", "label": f"O{i + 1}"} for i in range(n)]},
    }
    finals = ({str(g): {"T": s["ours"], "O": s["theirs"]} for g, s in data.user_finals.items()}
              if data.user_finals else None)
    return {"mode": "teaser", "job_id": job["id"], "source": {"kind": "url", "ref": get_url},
            "object_key": job["object_key"], "format": data.format.model_dump(), "teams": teams,
            "coached": "T", "our_row": data.our_row, "user_finals": finals,
            "our_tap": data.our_tap.model_dump() if data.our_tap else None}


def _user_error(code: str) -> dict:
    msg = {
        "no_scoreboard": "We couldn't find an on-screen scoreboard in this video, so the free preview "
                         "isn't available for it yet.",
        "quality_gate": "The video is too dark, blurry, short or shaky to analyse reliably.",
        "fetch_failed": "We couldn't read the uploaded file. Try re-uploading it.",
    }.get(code, "Analysis failed. You were not charged.")
    return {"code": code, "message": msg}


def _full_error(code: str) -> dict:
    if code == "unknown_mode":
        return {"code": code, "message": "The full report is still in development. Your coupon wasn't used; "
                                         "try again once it's live."}
    return {"code": code, "message": "The full analysis failed. Your coupon wasn't used."}


def _parse_coupons(raw: str) -> dict[str, int]:
    """COUPONS="TESTER10:10,COACH:3" -> {"TESTER10": 10, "COACH": 3}. Set in Render, never in git."""
    out = {}
    for part in raw.split(","):
        if ":" in part:
            code, n = part.rsplit(":", 1)
            if code.strip() and n.strip().isdigit():
                out[code.strip().upper()] = int(n)
    return out


def _turnstile_verify(secret: str, token: str | None, ip: str) -> bool:
    if not token:
        return False
    data = urllib.parse.urlencode({"secret": secret, "response": token, "remoteip": ip}).encode()
    try:
        with urllib.request.urlopen("https://challenges.cloudflare.com/turnstile/v0/siteverify", data, timeout=10) as r:
            return bool(json.loads(r.read()).get("success"))
    except Exception:  # noqa: BLE001
        return False


def _prod_app():
    from r2 import R2
    from runpod_client import RunPod
    from store import MemoryStore, RedisStore
    s = Settings.from_env()
    e = os.environ
    store = RedisStore(e["REDIS_URL"]) if e.get("REDIS_URL") else MemoryStore()
    return create_app(s, store,
                      R2(e.get("R2_ACCOUNT_ID", ""), e.get("R2_ACCESS_KEY_ID", ""), e.get("R2_SECRET_ACCESS_KEY", ""),
                         e.get("R2_BUCKET", "shuttleai-uploads")),
                      RunPod(e.get("RUNPOD_API_KEY", ""), e.get("RUNPOD_ENDPOINT_ID", "")),
                      runpod_teaser=(RunPod(e.get("RUNPOD_API_KEY", ""), e["RUNPOD_TEASER_ENDPOINT_ID"])
                                     if e.get("RUNPOD_TEASER_ENDPOINT_ID") else None))


app = _prod_app() if os.environ.get("SHUTTLEAI_API_AUTOSTART", "1") == "1" else None
