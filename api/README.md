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
