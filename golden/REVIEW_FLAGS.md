# Golden set v0.2 — provisional (Claude-generated) · review flags

Status key: ✅ filled by Claude (needs SME confirm) · 🟡 partial / low confidence · ⬜ not yet labelled

## tn-u11-bd-sf-2026 (TN U11 BD semi-final, YouTube 8Us-c0BX_ZQ)
| Item | Status | Flags for SME |
|---|---|---|
| match.json (format 15/cap 17, teams, finals 15–12, 6–15, 15–17) | ✅ | coached team = Teal is an assumption; consent pending; sha256 needs the local file |
| points.jsonl (78 points, winner, score, time seen) | ✅ | 3 two-point gaps (order assumed), 5 points hidden behind overlays (time unknown), 1 operator correction, 1 detector miss |
| points: t_rally_end | ⬜ | every point — scoreboard lags the rally end by a few seconds |
| points: server_team | 🟡 | derivable from rally-point rule; confirm at game starts and after corrections |
| rallies.jsonl (start/end, end_reason, error_by) | ⬜ | needs video viewing per rally |
| court.json (keypoints + 2 held-out net-post bases) | ✅ | fitted on the player-free background; post bases labelled by eye; near baseline out of frame. Fit error on held-out posts: 3.6 px / 0.4 px (labelled on an unmarked zoom) |
| frames/players.jsonl (50 frames) | ⬜ | partner identity (T1 vs T2) is the key check |
| frames/shuttle.jsonl (~300 frames) | ⬜ | include blurred frames and top-of-frame exits |
| shots.jsonl (10 rallies, ~80 hits) | 🟡 | `shots.prelabel.jsonl`: 11 rallies + their hits from the pipeline (windows 380–440 s, 1640–1805 s), all needs_sme. Correct hit times (±3 frames), hitter, type; add missed hits/serves. Corrections = the hit-accuracy measurement |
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

## v0.2 corrections (2026-12-28)
Found when the scoreboard reader disagreed with v0.1; each was settled by viewing the video
frames directly (not by trusting the reader), so the reader is not grading itself.
| Point | v0.1 | v0.2 | Frame evidence |
|---|---|---|---|
| Game 1, idx 19 | 13–8 (T) @407, order assumed | **12–9 (O) @392** | 400 s shows 12–9 |
| Game 1, idx 20 | 13–9 (O) @407 | **13–9 (T) @406** | follows from the above |
| Game 2, 1–9 | @849 | **@830** | 828 s shows 1–8, 831 s shows 1–9 |
| Game 3, 9–10 | @1557 | **@1540** | 1539 s shows 8–10, 1541 s shows 9–10 |
| Game 3, 15–16 | @1760 | **@1754** | 1753 s shows 15–15, 1755 s shows 15–16 |
Still open for SME: game 3 final point (15–17) is never on the overlay in this video
(hidden from 1803 s); the result comes from the tournament record.
