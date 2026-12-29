"""Usage analytics, insight votes and feedback, stored as small JSON files in R2.

Decisions (project doc, 2026-12-29):
- One file per job: analytics/jobs/<YYYYMMDD>/<job_id>.json, rewritten whole at each lifecycle
  step. The doc rides along in the job record (job["a"]), so there is never a read-modify-write
  on R2 and two jobs never touch the same file.
- Visit / pre-upload counts: atomic counters in the job store, saved to analytics/daily/<day>.json
  at most every few minutes (the free Key Value store has no persistence; R2 is the record).
- Privacy: no cookies, no raw IPs (daily-salted hash only), no team labels or player names.
  The only personal data is an optional reply email in feedback.
- Retention: 90 days live, then moved to archive/ (the bucket deletes archive/ after 90 more).
"""
from __future__ import annotations

import hashlib
import hmac
import queue
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone

LIVE_DAYS = 90
ARCHIVE_DAYS = 90
WARN_DAYS = 80
DAILY_FLUSH_S = 300

# Browser events. Pre-job ones only bump a daily counter; job ones also land in the job file.
PRE_JOB_EVENTS = {"visit", "file_chosen", "tap_set", "finals_entered", "analyse_clicked",
                  "feedback_opened", "upload_abandoned"}
JOB_EVENTS = {"upload_done", "upload_failed", "cold_start", "teaser_view", "teaser_scroll", "locked_seen",
              "unlock_click", "fold_open", "download_png", "download_pdf", "full_view", "overlay_play",
              "timeline_click", "insight_vote", "feedback_link"}
FEEDBACK_PURPOSES = {"analysis_wrong": "Something's wrong with my analysis",
                     "feature_request": "I'd like a new analysis or view",
                     "payment": "Coupon or payment issue",
                     "complaint": "Complaint",
                     "privacy": "Delete my data / privacy request",
                     "other": "Other"}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def day_of(t: datetime) -> str:
    return t.strftime("%Y%m%d")


def clean(data, depth=0):
    """Keep browser-sent event data small and harmless: numbers, bools, short strings."""
    if depth > 2:
        return None
    if isinstance(data, bool) or data is None:
        return data
    if isinstance(data, (int, float)):
        return round(float(data), 3) if isinstance(data, float) else data
    if isinstance(data, str):
        return data[:300]
    if isinstance(data, dict):
        return {str(k)[:40]: clean(v, depth + 1) for k, v in list(data.items())[:20]}
    if isinstance(data, list):
        return [clean(v, depth + 1) for v in data[:20]]
    return None


class Analytics:
    def __init__(self, r2, store, secret: str = "", sync: bool = False, now=utcnow):
        self.r2, self.store, self.now = r2, store, now
        self.secret = (secret or secrets.token_hex(16)).encode()
        self.sync = sync
        self._q: queue.Queue = queue.Queue()
        self._last_flush: dict[str, float] = {}
        if not sync:
            threading.Thread(target=self._worker, daemon=True).start()

    # ---- background writer: one thread, so writes never block a request or race each other ----

    def _worker(self):
        while True:
            fn, args = self._q.get()
            try:
                fn(*args)
            except Exception as e:  # noqa: BLE001 - analytics must never break the product
                print(f"[analytics] {fn.__name__} failed: {e!r}", flush=True)

    def _run(self, fn, *args):
        if self.sync:
            fn(*args)
        else:
            self._q.put((fn, args))

    # ---- counters ----

    def count(self, name: str, by: int = 1, day: str | None = None) -> None:
        day = day or day_of(self.now())
        self.store.incr(f"c:{day}:{name}", 3 * 24 * 3600, by=by)
        names = self.store.get(f"cn:{day}") or {"names": []}
        if name not in names["names"]:
            names["names"].append(name)
            self.store.set(f"cn:{day}", names, 3 * 24 * 3600)
        self._maybe_flush(day)

    def counters(self, day: str) -> dict:
        names = (self.store.get(f"cn:{day}") or {"names": []})["names"]
        return {n: int(self.store.get(f"c:{day}:{n}") or 0) for n in names}

    def _maybe_flush(self, day: str, force: bool = False):
        if force or time.time() - self._last_flush.get(day, 0) > DAILY_FLUSH_S:
            self._last_flush[day] = time.time()
            self._run(self._flush_daily, day)

    def _flush_daily(self, day: str):
        self.r2.put_json(f"analytics/daily/{day}.json", {"day": day, "counters": self.counters(day),
                                                          "saved_at": self.now().isoformat()})

    def visitor(self, ip: str, ua: str) -> bool:
        """Count a unique visitor for today. The hash salt changes daily, so days can't be linked."""
        day = day_of(self.now())
        salt = hmac.new(self.secret, day.encode(), hashlib.sha256).digest()
        h = hashlib.sha256(salt + ip.encode() + ua[:200].encode()).hexdigest()[:20]
        first = self.store.incr(f"uv:{day}:{h}", 2 * 24 * 3600) == 1
        if first:
            self.count("visitors")
        return first

    def latency(self, route: str, ms: float) -> None:
        day = day_of(self.now())
        self.store.incr(f"c:{day}:lat_ms:{route}", 3 * 24 * 3600, by=int(ms))
        self.count(f"lat_n:{route}")
        names = self.store.get(f"cn:{day}") or {"names": []}
        if f"lat_ms:{route}" not in names["names"]:
            names["names"].append(f"lat_ms:{route}")
            self.store.set(f"cn:{day}", names, 3 * 24 * 3600)

    # ---- per-job file ----

    def job_event(self, job: dict, name: str, data: dict | None = None, section: str | None = None,
                  append: bool = False) -> dict:
        """Record a lifecycle step in job["a"] (caller saves the job) and queue the R2 write."""
        t = self.now()
        a = job.setdefault("a", {"v": 1, "job_id": job["id"], "day": job["created_at"][:10].replace("-", ""),
                                 "first": {}, "n": {}})
        a["first"].setdefault(name, t.isoformat())
        a["n"][name] = a["n"].get(name, 0) + 1
        if data:
            if append:
                a.setdefault(section or name, []).append({**data, "at": t.isoformat()})
                a[section or name] = a[section or name][-50:]
            else:
                a.setdefault(section or name, {}).update(data)
        self.count(name)
        self._run(self.r2.put_json, f"analytics/jobs/{a['day']}/{job['id']}.json", a)
        return job

    # ---- feedback ----

    def feedback(self, purpose: str, message: str, email: str | None, job_id: str | None,
                 section: str | None, context: dict | None) -> str:
        t = self.now()
        fid = secrets.token_urlsafe(8)
        doc = {"id": fid, "day": day_of(t), "at": t.isoformat(), "purpose": purpose, "message": message,
               "email": email or None, "job_id": job_id, "section": section, "context": clean(context or {}),
               "status": "new"}
        self.count("feedback")
        self.count(f"feedback:{purpose}")
        self._run(self.r2.put_json, f"analytics/feedback/{doc['day']}/{fid}.json", doc)
        return fid

    # ---- admin ----

    def _days(self, n: int) -> list[str]:
        today = self.now().date()
        return [(today - timedelta(days=i)).strftime("%Y%m%d") for i in range(n)]

    def load(self, days: int = 7, archive: bool = False) -> dict:
        """Read job files, daily counters and feedback for the last `days` days (R2 + live counters)."""
        root = "archive/analytics" if archive else "analytics"
        wanted = set(self._days(days))
        jobs, daily, fb = [], [], []
        for key in self.r2.list(f"{root}/jobs/"):
            if key.split("/")[-2] in wanted:
                d = self.r2.get_json(key)
                if d:
                    jobs.append(d)
        for day in sorted(wanted):
            live = self.counters(day) if not archive else {}
            saved = (self.r2.get_json(f"{root}/daily/{day}.json") or {}).get("counters", {})
            merged = {k: max(int(saved.get(k, 0)), int(live.get(k, 0))) for k in set(saved) | set(live)}
            if merged:
                daily.append({"day": day, "counters": merged})
        for key in self.r2.list(f"{root}/feedback/"):
            if key.split("/")[-2] in wanted:
                d = self.r2.get_json(key)
                if d:
                    fb.append(d)
        return {"jobs": jobs, "daily": daily, "feedback": sorted(fb, key=lambda f: f["at"], reverse=True)}

    def retention(self) -> dict:
        """Oldest live day, when it moves to the archive, and whether to show the warning banner."""
        days = sorted({k.split("/")[-2] for k in self.r2.list("analytics/jobs/")} |
                      {k.split("/")[-1][:8] for k in self.r2.list("analytics/daily/")})
        if not days:
            return {"oldest": None, "warn": False}
        oldest = datetime.strptime(days[0], "%Y%m%d").replace(tzinfo=timezone.utc)
        age = (self.now() - oldest).days
        moves = (oldest + timedelta(days=LIVE_DAYS)).date().isoformat()
        return {"oldest": days[0], "age_days": age, "moves_to_archive_on": moves, "warn": age >= WARN_DAYS}

    def housekeep(self) -> int:
        """Move live files older than 90 days to archive/ (the bucket deletes archive/ 90 days later)."""
        cutoff = day_of(self.now() - timedelta(days=LIVE_DAYS))
        moved = 0
        for key in self.r2.list("analytics/"):
            parts = key.split("/")
            day = parts[-2] if parts[1] in ("jobs", "feedback") else parts[-1][:8]
            if day < cutoff:
                doc = self.r2.get_json(key)
                if doc is not None:
                    self.r2.put_json("archive/" + key, doc)
                self.r2.delete(key)
                moved += 1
        return moved

    def maybe_housekeep(self) -> None:
        day = day_of(self.now())
        if self.store.incr(f"hk:{day}", 2 * 24 * 3600) == 1:   # at most once a day
            self._run(self.housekeep)


# ---- aggregation for the admin page (pure: tested on fixtures) ----

FUNNEL = [("visit", "Visits"), ("file_chosen", "Video chosen"), ("tap_set", "Player tapped"),
          ("analyse_clicked", "Analyse pressed"), ("created", "Upload started"), ("upload_done", "Upload done"),
          ("teaser_ready", "Teaser ready"), ("teaser_view", "Teaser viewed"), ("unlock_click", "Unlock clicked"),
          ("unlocked", "Unlocked"), ("full_ready", "Full report ready"), ("full_view", "Full report viewed")]


def _median(xs):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    m = len(xs) // 2
    return round(xs[m] if len(xs) % 2 else (xs[m - 1] + xs[m]) / 2, 1)


def summarise(data: dict, gpu_rate: float = 0.0, cpu_rate: float = 0.0) -> dict:
    jobs, daily = data["jobs"], data["daily"]
    tot: dict[str, int] = {}
    for d in daily:
        for k, v in d["counters"].items():
            tot[k] = tot.get(k, 0) + int(v)
    reached = lambda e: sum(1 for j in jobs if e in j.get("first", {}))  # noqa: E731
    funnel = []
    for key, label in FUNNEL:
        n = tot.get(key, 0) if key in PRE_JOB_EVENTS else reached(key)
        funnel.append({"step": key, "label": label, "n": n})

    def vals(section, field):
        return [(j.get(section) or {}).get(field) for j in jobs]

    fails: dict[str, int] = {}
    for j in jobs:
        for sec in ("teaser", "full"):
            code = (j.get(sec) or {}).get("failure")
            if code:
                fails[f"{sec}: {code}"] = fails.get(f"{sec}: {code}", 0) + 1
    votes: dict[str, dict] = {}
    for j in jobs:
        for v in j.get("votes", []):
            b = votes.setdefault(v.get("insight", "?"), {"up": 0, "down": 0, "comments": []})
            b["up" if v.get("vote") == "up" else "down"] += 1
            if v.get("comment"):
                b["comments"].append(v["comment"])
    gated: dict[str, int] = {}
    for j in jobs:
        for s in (j.get("full") or {}).get("gated", []):
            gated[s] = gated.get(s, 0) + 1
    t_exec = [x for x in vals("teaser", "exec_s") if x is not None]
    f_exec = [x for x in vals("full", "exec_s") if x is not None]
    finals_checked = [j["teaser"]["finals_filled"] for j in jobs if (j.get("teaser") or {}).get("finals_filled") is not None]
    lat = {k[len("lat_ms:"):]: round(v / max(1, tot.get("lat_n:" + k[len("lat_ms:"):], 1)))
           for k, v in tot.items() if k.startswith("lat_ms:")}
    return {
        "funnel": funnel,
        "daily": [{"day": d["day"], **{k: d["counters"].get(k, 0) for k in
                   ("visit", "visitors", "created", "teaser_ready", "unlocked", "full_ready", "feedback")}}
                  for d in sorted(daily, key=lambda d: d["day"])],
        "devices": {k[len("device:"):]: v for k, v in tot.items() if k.startswith("device:")},
        "timings": {
            "cold_start_ms": _median(vals("client", "cold_start_ms")),
            "upload_s": _median(vals("upload", "upload_s")),
            "upload_mbps": _median(vals("upload", "mbps")),
            "teaser_queue_s": _median(vals("teaser", "queue_s")), "teaser_exec_s": _median(t_exec),
            "full_queue_s": _median(vals("full", "queue_s")), "full_exec_s": _median(f_exec),
            "api_ms_by_route": lat,
        },
        "failures": fails,
        "quality": {"sections_hidden": gated,
                    "user_finals_needed": {"jobs_with_finals": len(finals_checked), "scoreboard_missed_end": sum(finals_checked)},
                    "full_coverage": [(j.get("full") or {}).get("coverage") for j in jobs if (j.get("full") or {}).get("coverage")][:20]},
        "votes": votes,
        "cost": {"teaser_usd": round(sum(t_exec) * cpu_rate, 3) if cpu_rate else None,
                 "full_usd": round(sum(f_exec) * gpu_rate, 3) if gpu_rate else None,
                 "per_full_usd": round(_median(f_exec) * gpu_rate, 3) if gpu_rate and f_exec else None,
                 "coupons_redeemed": reached("unlocked")},
        "inputs": {"video_min": _median(vals("upload", "duration_min")), "size_mb": _median(vals("upload", "size_mb")),
                   "heights": _hist(vals("upload", "height")), "tap_given": sum(1 for j in jobs if (j.get("start") or {}).get("tap")),
                   "finals_given": sum(1 for j in jobs if (j.get("start") or {}).get("finals"))},
        "engagement": {k: reached(k) for k in ("download_png", "download_pdf", "overlay_play", "timeline_click",
                                               "locked_seen", "fold_open", "feedback_link")} |
                      {"reopened_teaser": sum(1 for j in jobs if j.get("n", {}).get("teaser_view", 0) > 1)},
        "feedback": {"total": len(data["feedback"]), "new": sum(1 for f in data["feedback"] if f.get("status") == "new"),
                     "privacy_requests": sum(1 for f in data["feedback"] if f.get("purpose") == "privacy" and f.get("status") != "closed")},
    }


def _hist(xs):
    out: dict[str, int] = {}
    for x in xs:
        if x:
            out[str(x)] = out.get(str(x), 0) + 1
    return out
