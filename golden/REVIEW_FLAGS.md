# Golden set v0.1 — provisional (Claude-generated) · review flags

Status key: ✅ filled by Claude (needs SME confirm) · 🟡 partial / low confidence · ⬜ not yet labelled

## tn-u11-bd-sf-2026 (TN U11 BD semi-final, YouTube 8Us-c0BX_ZQ)
| Item | Status | Flags for SME |
|---|---|---|
| match.json (format 15/cap 17, teams, finals 15–12, 6–15, 15–17) | ✅ | coached team = Teal is an assumption; consent pending; sha256 needs the local file |
| points.jsonl (78 points, winner, score, time seen) | ✅ | 3 two-point gaps (order assumed), 5 points hidden behind overlays (time unknown), 1 operator correction, 1 detector miss |
| points: t_rally_end | ⬜ | every point — scoreboard lags the rally end by a few seconds |
| points: server_team | 🟡 | derivable from rally-point rule; confirm at game starts and after corrections |
| rallies.jsonl (start/end, end_reason, error_by) | ⬜ | needs video viewing per rally |
| court.json (16 keypoints, t≈1835 s) | ⬜ | near baseline is out of frame: mark those points as not visible |
| frames/players.jsonl (50 frames) | ⬜ | partner identity (T1 vs T2) is the key check |
| frames/shuttle.jsonl (~300 frames) | ⬜ | include blurred frames and top-of-frame exits |
| shots.jsonl (10 rallies, ~80 hits) | ⬜ | hit frame ±3, hitter, shot type, zones |
| observations.jsonl (coach view) | ⬜ | SME only |

## Parked: additional matches (scope depends on SME availability and the gaps v0 reveals)
| # | Match | Why it's needed | Status |
|---|---|---|---|
| 1 | Different venue / lighting | Detector and shuttle robustness | ⬜ link pending |
| 2 | Higher camera, full court visible | Near-baseline zones, court calibration | ⬜ link pending |
| 3 | Singles | Hitter attribution without partners | ⬜ link pending |
| 4 | Senior / faster play at 30 fps | Shuttle blur limits | ⬜ link pending |
| 5 | Phone video, no scoreboard (casual tier) | Rally detection without overlay | ⬜ link pending |
Each new match gets the same item list as above.
