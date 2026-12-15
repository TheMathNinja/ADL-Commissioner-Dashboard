# ADL and FAFL season transitions

The candidate uses the league year through January 31 Eastern. February 1 starts the new configuration year. For 2026 the calendar was checked against all 17 league weeks in MFL. From 2027 the scheduler and polling scripts read the season's MFL full NFL schedule. They use the first Thursday after each week's last scheduled kickoff in Eastern time. A missing, overlapping or invalid week stops date selection. The schedule determines when to check. Verified scores and official refresh controls still determine whether to enter results.

| Completed week | Recurring behavior |
|---|---|
| 1–12 | Poll preliminary results and Thursday corrections. Use each league's own scores and franchise identities. |
| 3, 6, 9 | Reconcile due quarters using all-play wins plus half ties, then points and potential points. Award 15 wins, 2 ties and 15 losses. |
| 12 | Combine Q4 and the regular season in one adjustment per franchise. Retain all earlier awards. Use the league's existing qualification and seeding code to build Week 13. |
| 13–16 | Freeze regular-season bonus races. Continue all-play score checks, use the current bracket, reconcile completed three-team results on official corrections and verify next week's schedule. |
| 17 | Reconcile the final results. Do not dispatch a Week 18 slate. |

Keep existing write authorization, previous-bracket checks and readbacks. Use the GitHub bridge as the bonus writer. Do not reinstall the legacy updateElo trigger.

## Before activating a new year

The first weekly job of a new season runs the prior-year archive before the score refresh. It requires the Week 17 corrections receipt, verified bonuses and payouts, final source status, and all 544 franchise-week rows. It appends the 12 ADL regular-season weeks or all 17 FAFL weeks and preserves existing historical records. Incomplete existing archives stop validation for review. Verify each new MFL league, Elo workbook headers, Week 0 seed, active team identities, and payout settings. Use confirmed FAFL predecessor mappings. Do not infer GM identity from franchise IDs. The candidate inherits the last reviewed Elo parameters unless replaced. Review changes to scoring rules separately, including the historical performance modules with 2026 reconstruction checks.

Run scripts/check_season_inputs.py with the league name and CURRENT_SEASON in each GM repository. Run contracts/check_season_rollover.py with both GM repository paths. Run the four-repository publication gate and R tests before release. Compare the Apps Script sources against the active deployment, preserve unrelated handlers, then verify one scheduler, zero legacy triggers and a successful preview for each league. The live audit only sees triggers visible to the executing account.

## Shared Apps Script project

The December 2026 account check found one active runCloudLeagueScheduler and one active refreshGithubPayoutBridgeScheduled_ in the shared 2026 ADL and FAFL League Automation project. No active updateElo or separate bonus timer appeared. Disabled entries are excluded. Completion flags must include season, process, repository and week.

The editor copies of CloudPolling.gs and PayoutsGithubBridge.gs differ from GitHub. Merge the calendar helpers, season-specific completion keys and trigger counts into the current project without replacing unrelated handlers. The online Code.gs has legacy fixed dates and Elo sheet names. Payouts.gs checks the sheet's year against 2026. Preserve historical image identifiers. Review and update the active web app version separately from the Head triggers.

## Annual inputs

The weekly job checks data/current_gms_YEAR.json, data/elo_seed_YEAR.csv, config/payouts.json, prior-year weekly history, matching historical scoring signatures and FAFL data/predecessors_YEAR.csv. ADL needs 12 weeks of bonus history and FAFL needs 17 weekly snapshots. A different scoring signature requires reconstruction. Prior-year scores and management assignments must never be relabeled as new-year inputs.


## Calendar and validation

ADL exports the MFL Thursday calendar for the R scorer and the hosted extension calculator. The published season controls the app through January. Its bye weeks come from the annual NFL schedule file. FAFL uses the published MFL weeks for automatic and manual completed-week selection. The early Thursday cutoff remains 04:00 Eastern for score finalization.

The 2027 inputs still require verified roster and manager data, opening Elo values, reviewed payouts, updated historical scoring data, FAFL predecessor mappings and ADL starter floors. The absence of these inputs must not cause silent reuse of 2026 values. Run the archive tests in each project with `python -m unittest discover -s tests -p test_archive_weekly.py`. Run the ADL calendar and pending-status tests after changes to the score calendar.
