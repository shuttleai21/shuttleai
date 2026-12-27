# worker
Stages (each runnable and tested alone): ingest → quality → scoreboard → reconcile → [teaser]
→ court → players → shuttle → hits → rallies → analytics → report.
Done: `shuttleai/analytics/scoreboard.py` (teaser analytics, verified on the U11 match), `report.py` (contract assembly + validation).
Next: ingest/quality/scoreboard reader on video, then Stage 1–2 CV. Weights come from the project's Hugging Face repo at image build.
