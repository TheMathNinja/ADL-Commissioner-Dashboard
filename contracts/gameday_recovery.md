# GameDay recovery contract

Both GM repositories share the implementation in scripts/GameDayRecovery.gs.
The JavaScript file in each dashboard appends a web worker entry point.
When both Watch files stall, a visible GameDay tab can use a single fresh
MFL lineup, roster, score and clock sample. The worker uses the conditional
remaining mean and variance with ESPN score margins when available, otherwise
a neutral margin. It interpolates NIG shapes on a 16-point log time grid
from live-nig.json. Rebuild both tables using build_settled_table.py.
The estimates stay in the tab. Closing it stops this backup and does not write
any archive records. The Google trigger remains a separate between-game tool.
The recovery file is separate from live.json, gameday.json and archive records.
A match requires the same league, season, week, source publication, starter IDs,
scores and a recent check. A currently running game or an unknown player stops
the between-game simulation. Official Watch simulations remain authoritative.
The independent 20,000-draw sampler uses the same fitted pregame NIG quantiles
and shared player and game effects. It uses a different random sequence.
Do not use those estimates for calibration or replace official archive evidence.

## Install

In the existing Google Apps Script scheduler project add GameDayRecovery.gs
and GameDayWatch.gs from scripts. The existing GITHUB_WORKFLOW_TOKEN script
property must permit contents access to both GM repositories. Do not grant
additional access automatically. Run installGameDayWatch once. Verify a single
five-minute time trigger for runGameDayWatch and inspect GameDayHealth_ADL
and GameDayHealth_FAFL in Script Properties. A live game can return unavailable
until Watch publishes fresh evidence. This monitor does not invoke Vercel,
GitHub Actions, paid storage or email. It uses the existing MFL relay and
writes only changed estimates to recovery.json with [skip ci]. To stop it
remove only the runGameDayWatch trigger.

## Release checks

From the four-repository working directory run
`node commissioner/tests/test_gameday_recovery.cjs` plus the complete
league audit. Each GM checkout provides `node checks/verify-gameday.cjs`
for production and the same command with a saved Watch JSON and matching
relay JSON for outage replay. Set PUBLIC=1 for replay against published assets.
Run in a local Playwright environment with CHROMIUM pointing to the browser.
These checks are intentionally outside billable Actions.

Regenerate each seed via `python scripts/build_forecast_seed.py gameday.json`
on a verified publication after weekly rollover. Rebuild the NIG lookup with
`python scripts/build_settled_table.py` after changing model shapes. Old seeds
are skipped on version, week or correction changes. Deployment seeds never
substitute historical scores for live scoring evidence.

## Corrected opponents and new roster copies

The direct MFL feed supplies current opponent IDs. The browser relay supplies
lineups and scores only, so its simulation follows the corrected matchup page.
On opponent changes, discard old probabilities and recalculate every pairing.
Reject stored patches with different opponents or unverified starters.
For newly rostered copies, require confirmation on that franchise's active
roster before using matching same-week pregame inputs from another franchise.
The simulated lineup always comes from the fresh starter list.
