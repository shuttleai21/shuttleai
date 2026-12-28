# api — public job API (Render web service, Starlette)
No login, no user table. Jobs live 72 h in Render Key Value; uploads go straight from the
browser to R2 and are deleted by the bucket's 1-day lifecycle rule.

| Endpoint | What it does |
|---|---|
| `POST /jobs` | consent + type/size checks, Turnstile, per-IP daily limit → job id + presigned PUT URL |
| `POST /jobs/{id}/start` | upload present? daily GPU cap → RunPod `teaser` with a presigned GET (idempotent) |
| `GET /jobs/{id}` | `awaiting_upload → queued → running → teaser_ready \| failed`; polls RunPod if needed |
| `POST /webhooks/runpod/{secret}` | RunPod pushes the result (polling is the fallback) |
| next block | `POST /jobs/{id}/order`, `POST /webhooks/razorpay`, full run |

Run locally: `pip install -r requirements.txt && uvicorn app:app --reload` (memory store, dev mode).
Tests: `python -m pytest -q` (fake R2/RunPod; the R2 signer is checked against AWS's published example).
Smoke test against real R2 + RunPod: `python3 scripts/smoke_teaser.py <video>` (see the script header).

## Render setup (created by hand, not in render.yaml)
- **shuttleai-jobs** — Key Value, Singapore, Free, `allkeys-lru`.
- **shuttleai-api** — Web Service, Singapore, repo root dir `api`, build `pip install -r requirements.txt`,
  start `uvicorn app:app --host 0.0.0.0 --port $PORT --proxy-headers --forwarded-allow-ips='*'`, health `/health`.
  Env: `APP_ENV=prod`, `PYTHON_VERSION=3.12.7`, `REDIS_URL` (internal Key Value URL), `WEBHOOK_SECRET`,
  `PUBLIC_API_URL=https://shuttleai-api.onrender.com`, `TURNSTILE_SECRET`, `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`,
  `R2_SECRET_ACCESS_KEY`, `R2_BUCKET=shuttleai-uploads`, `RUNPOD_API_KEY`, `RUNPOD_ENDPOINT_ID`,
  `ALLOWED_ORIGINS=https://shuttleai-workspace.onrender.com,http://localhost:5173`, `JOBS_PER_IP_PER_DAY=5`,
  `JOBS_PER_DAY=200`, `MAX_UPLOAD_MB=2048`.
- The web app (`shuttleai-workspace`) is the only service in `render.yaml`.
