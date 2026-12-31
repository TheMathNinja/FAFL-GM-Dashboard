# Coordinated League Changes

## NFL Team Identity

Use MFL three-letter NFL teams internally; normalize aliases with config/nfl_teams.json and scripts/nfl_teams.py. External provider codes belong only at named API/asset boundaries. FA is a non-team sentinel. Do not add ad hoc maps or edit historical raw sources/franchise IDs. Shared dictionary changes require synchronized copies, all-32-team/provider round-trip tests, Commissioner's scripts/check_nfl_team_codes.py across all four checkouts, and the full pre-publication contract gate.

Shared probability labels and tie-display thresholds are owned by the
Commissioner repository's `contracts/live_display.json`. Follow its
`contracts/README.md`: update the versioned policy and reviewed examples, then
run `scripts/sync_live_display_contract.py` against BOTH GM repositories with
`--write`. Do not edit generated policy blocks or mirrored test fixtures by hand.

Keep presentation changes separate from scoring and Guardian lineup rules.
For other shared behaviors, declare the dependency and add a reviewed contract
to the cross-repository gate. Never weaken tests just to obtain a passing run.

Before a production push, run every validation command in the private Guardian
`.github/workflows/league-audit.yml` contracts job against all four candidate
checkouts, plus focused tests. Repeat after edits or rebases. Publish compatible
consumers before checkers that require their files. Record audited revisions
and distinguish local tests from actual production recovery.

During Gameday monitoring, check the existing Watch samples and score-only hover path for every nonzero starter and bench score. Verify scoringDetails week, player, event sum and total. Record persistent gaps in the private repair ledger even when team totals pass. Avoid additional provider calls.

## Game of the Week banners

Follow the [shared ADL and FAFL banner requirements](https://github.com/TheMathNinja/ADL-Commissioner-Dashboard/blob/main/docs/gotw-editorial.md)
for every new or revised banner. Before publishing, visually verify that all
banner text is in ALL CAPS, the two helmets face each other, and the fans
on each side wear the colors of the team on that side.
Use a realistic, full NFL stadium with deep tiers, dozens of rows per deck,
small distant fans, aisles and suites. Check crowd scale at newsletter width.
