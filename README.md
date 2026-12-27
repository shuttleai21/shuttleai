# shuttleAI

Upload a badminton match → get a coach-grade analysis. Public, no login. Two products on one pipeline:

| Tier | For | Output |
|---|---|---|
| **Coach Report** | Coaches, serious players | Free teaser (scoreboard insights + 1 rally clip) → paid full report (16 items) |
| **Match Card** | Friends, office tournaments | Movement stats, rally stats, highlight clips, awards |

Nothing about users is stored. Jobs and reports expire after 72 h; uploaded video after 24 h.

## Layout
```
contract/   match_analysis.schema.json — the single source of truth for the report
worker/     RunPod GPU worker (Python): stages → MatchAnalysis document
api/        FastAPI on Render: jobs, uploads, Razorpay, RunPod webhook, limits
web/        React app on Render: upload → teaser → pay → report
eval/       scores worker output against golden/ ; fails on regression
golden/     labelled matches (labels only, never video)
samples/    the U11 semi-final used for every test
```

## Rules
- A section whose stage fails its quality gate is `null` in the contract and hidden in the UI. Never filled with guesses.
- Every insight carries evidence (observed / inferred / interpretation / rec), a confidence level and video timestamps.
- Golden labels are provisional (Claude-generated) until SMEs review them; every eval report says so.

## Test
```bash
cd worker && python -m pytest -q          # analytics regression on the real U11 match
python eval/run_sample.py                 # metrics vs golden + baseline gate
```
