# api — build block after web
FastAPI on Render. Endpoints:
- POST /jobs                     create job → signed R2 upload URL (or accept a link), Turnstile + per-IP limit + daily cap
- GET  /jobs/{id}                status + teaser/full document (72 h TTL in Render Key Value)
- POST /jobs/{id}/order          Razorpay order for the full report (price is a variable setting)
- POST /webhooks/razorpay        verify signature → start full run (idempotent)
- POST /webhooks/runpod          stage results → store document; failed paid run → auto-refund
