# FAFL GM Dashboard

A separate GM suite for Football Analytics Fantasy Lab. The first module is Playoff Picture.

## Rebuild

Python 3.12+:

```
pip install -r requirements.txt
python -m unittest discover -s tests
python scripts/build.py --status reported
```

MFL league 22686 supplies current scores and lineups. See [weekly rollover](#weekly-rollover) for collection times and publication checks.

## Model

Two separate regressions predict remaining actual and potential PPG from current Potential PPG, the returning GM's prior All-Play percentage in Weeks 9-17, and prior Potential PPG in Weeks 12-14. Earlier completed seasons train each forecast. Missing history uses training-sample means. Public predecessor tables contain franchise IDs only; no owner contact data is stored.

Four division winners and three wildcards qualify per conference. Seeds follow All-Play, actual points and Potential Points. Division H2H uses a mini-league of the tied teams. All-Play covers all 32 teams. Potential Points break bonus-game ties after All-Play and actual points.

Historical scores retain their original scoring rules. This is the user-approved historical model, not a historical rescore under 2026 rules. Current 2026 inputs come directly from MFL. See docs/model.html for performance and limitations.

## Annual rollover

The repository targets 2026. Before changing SEASON and the workflow year, add the completed season to historical_weekly.csv, match returning GMs privately, export only the new ID mapping, and rerun validation. Do not match GM history merely by retaining the franchise ID.

## Deployment

The weekly workflow builds the dashboard under `docs/` for GitHub Pages. Official corrections can replace a weekly snapshot. Check the published run ID to verify deployment.

## Weekly rollover

### Preliminary score readiness

All times are Eastern (`America/New_York`). The [readiness checker](scripts/score_readiness.py) accepts scheduled checks from **Monday 11:15 p.m. through Tuesday 11:59 p.m.** for scoring weeks 1–17. Apps Script is the primary five-minute trigger. The [GitHub workflow](.github/workflows/poll_preliminary_scores.yml) also schedules Tuesday backups at 6:30, 7:00, 8:00 and 9:00 a.m. Actual starts can be delayed.

Use the **completed scoring week**. For example, rollover to Week 15 checks Week 14. Each of the 32 franchises must have 31 × 14 = 434 all-play results, with balanced wins, losses and ties across the league. Through Week 12, the checker also validates head-to-head totals with an allowance for Bonus Games. It checks weekly results, player scores, lineups and potential points before dispatch.

A successful poll can mean the feeds are still pending. Inspect the production run’s **Check MFL and dispatch once** step for the decision. When ready, the checker requests the [weekly worker](.github/workflows/refresh.yml) with `ready_week` and unofficial score status. Active workers and prior successful runs can suppress dispatch. Recent failures on identical inputs can defer retries.

Check [preliminary completion](data/preliminary_refresh_complete.json) for the season and scoring week, then compare the run and process in the [site status file](docs/weekly-refresh-status.json) with the deployed site. A later correction can supersede the preliminary run. Game of the Week proposal delivery and MFL banner publication are separate checks.

Manual test: dispatch the polling workflow with `dry_run=true` and a target `week` to inspect readiness without triggering updates. With `dry_run=false`, a ready week dispatches the worker unless already completed. A failed worker can also be rerun manually after resolving its underlying error. Manual refreshes remain available independently.

### Thursday score corrections

The [correction checker](scripts/score_corrections.py) uses **Thursday 4:00 a.m. through 11:59 p.m.** Eastern. Apps Script targets five-minute intervals. The [GitHub workflow](.github/workflows/poll_score_corrections.yml) schedules backups at 4:00, 4:05, 4:10, 6:30 and 7:00 a.m. and 1:30 and 8:30 p.m. Eastern.

The checker compares player scores, including bench players, with [processed scores](data/processed_player_scores.json). Unchanged scores can still require work if official completion or MFL Bonus Games verification is missing. A missing baseline requires a refresh. Before dispatch, the checker requires readiness and a matching observation at least five minutes later. An active worker or recent failure on the same revision can defer dispatch. Later changes, including reversions, can trigger another official refresh.

Manual test: dispatch `poll_score_corrections.yml` with `dry_run=true` and `week` set to the completed scoring week. It reports changes without publishing.

### Completion reporting

Both GM repositories request the combined report from the Commissioner workflow when their weekly worker finishes. The reporting workflow has a manual `dry_run` option. Check the published run IDs and score snapshots for each league when investigating a missing report.

### Payouts in the weekly refresh

The GM Dashboard publishes Awards and Money under `docs/payouts/`. The official
refresh builds the site snapshot with `scripts/build_payouts.py --league FAFL`,
using the validated completed-week scores and, from Week 12, the current
playoff bracket. Before Week 12, verified mathematical clinches from this
week's Playoff Picture populate and earn Playoff Participant prizes immediately.
Within each conference, participants are ordered by completed regular-season
all-play record, then points and potential points. Dashboard Payouts no longer requires workbook write access or
an Apps Script logo acknowledgement. The original workbook remains the
migration source and historical reference.

The season's team alignment, prize schedule, league pay-in, hosting fee and signed manual
adjustments are in `config/payouts.json`, imported from the 2026 workbook after
reconciling the award grid, all 36 prize rows and all 32 team balances. Update
season rules, approved adjustments and their public notes there. Use the existing official
refresh to publish changes. For a local read-only check, run
`python scripts/build_payouts.py --league FAFL --check`.

Each awarded amount is divided evenly across tied recipients. The builder
reconciles the full precision of prize allocations before it writes the
snapshot and the weekly completion receipt in `data/payouts_sync_metadata.json`.
The browser rounds displayed dollar amounts to cents. Earned prizes and
adjustments are displayed separately and pending prizes stay blank.

### Elo chart range

After each successful Google Elo synchronization, the weekly worker checks all 32
latest unrounded ratings against Readout and applies the smallest symmetric
1500 +/- x window, where x is a positive multiple of 50. NFC and AFC share one
range within a league; leagues may use different ranges. The all-1500 edge case
uses +/-50 so the chart has a nonzero height. The weekly worker performs this check during [rollover](#weekly-rollover).

`scripts/elo_chart_range.py` captures rendered styling from an authenticated XLSX
export before changes. The existing five-minute Apps Script bridge uses
`EloChartRange.gs` to preserve imported team colors and text styling while
setting the bounds and 50-point grid spacing. Payouts Reference!Z14:Z15 holds the
request and receipt. A range-check failure fails the existing Elo publication
step; no extra score scrape is introduced. Before/after chart settings are kept
in the workflow artifact. Readout cells and formulas are never written.

The manual **Check Elo chart range** workflow previews by default; choose apply
to update only chart ranges. It shares the weekly worker's concurrency group.


## Bonus Games dashboard

`python scripts/bonus_module.py --league FAFL --root . --out docs/bonus-games --simulations 12000` builds the selected production model, all five races, mean midpoint APW win/tie cutoffs, team records and completed-week outlooks. The shared weekly refresh builds this module after its validated source and playoff metadata succeed; its outcome is recorded independently and required for weekly completion. No extra MFL scrape is used.

ADL uses the 2018-onward PPG + Potential PPG regression with independent normal weekly noise and week-specific persistent strength uncertainty. FAFL imports its existing native PPG, weekly SD and strength uncertainty, replacing only independent weekly normal noise with variance-standardized Student-t df 5. It does not change playoff forecasts or official Bonus Games awards. Historical outlooks are reconstructed using scores through the selected week, corrected as of the current source. Unstarted quarters have identical marginal probabilities. Q1 preseason is unavailable.

`data/bonus_history.csv` is ADL’s reconciled 2018–2025 weekly scoring/Potential history. Future completed seasons should be appended during annual rollover. FAFL reuses its native historical data and predecessor mappings. See `docs/bonus-games/snapshots.json` for per-week model parameters, training years and cutoffs.

### Post-correction scoring details

The correction refresh re-reads MFL's weekly IDP files for completed weeks and
compares them with league playerScores. The live files can stop updating before
Elias publishes corrections. The dashboard reads the season's MFL Site News
and applies a change only when the player's identity is unique, the original
stat counts match and the recalculated total agrees with the official score.
Special teams tackles and assists roll into the combined scoring categories.
The breakdown retains the original subtotal and the published changes in
`siteNews`. Unconfirmed changes never alter official scores, lineups or payouts.
The correction receipt includes a separate fresh event audit for the target week.

### Independent Thursday reconciliation

[Audit Thursday stat corrections](.github/workflows/audit_thursday_scores.yml) runs
at 8:45 a.m. and 3:45 p.m. Thursday and 8:45 a.m. Friday Eastern for the
completed league week, even if the 4 a.m. correction poll sees no score change.
Dispatch it manually with a week number to recheck an earlier week.

The read-only audit compares MFL Site News with nflverse weekly player
statistics and nflfastR play-by-play for tackle splits. These are secondary
sources. It recalculates every MFL player score from events and league rules,
checks the processed snapshot, dashboard histories and matchup details,
and checks starters, bench scores and all 32 team totals against weeklyResults.
Missing or unsupported evidence, including a missing correction bulletin or
historical snapshot, requires review. A failed scheduled run enters Commissioner
failure monitoring. Inspect the Actions summary and correction-audit.json artifact,
then rerun after the feeds or dashboard catch up. Only the existing correction
refresh publishes score changes. The audit never modifies MFL or historical receipts.
