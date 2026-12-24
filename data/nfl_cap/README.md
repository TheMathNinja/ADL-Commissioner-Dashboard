# Weekly NFL salary cap research

[View the archive](https://themathninja.github.io/ADL-Commissioner-Dashboard/nfl-cap.html) · [Check collection runs](https://github.com/TheMathNinja/ADL-Commissioner-Dashboard/actions/workflows/nfl-cap-snapshots.yml)

The collector first ran on Thursday, December 24, 2026. The archive groups captures into Tuesday–Monday cycles in US Eastern time. Actual capture dates are never backdated. Each Tuesday the collector is scheduled at 19:43 UTC. Wednesday through Friday at the same time it checks the archive and only contacts providers if that cycle is missing. Manual runs on main use the same check. No MFL access, Google credentials, changes to ADL limits or commissioner emails are involved.

## Reading a snapshot

Each folder is keyed by NFLPA league year and Eastern capture date. The index lists all captures newest first. The dashboard reads the committed research files directly so it can update independently of a Pages rebuild.

* **teams.csv** contains one row per NFL club, in US dollars. Carryover is included in league accounting. Never add it to the reported adjusted limit a second time. A team’s adjusted limit is its reported team charge plus cap room. When the NFLPA lists two rows with the same limit, both charge and room pairs are preserved. The larger charge is shown by convention, without assuming what the second basis represents.
* **players.csv** holds a row per rostered player, including reserves, practice squads and unpriced players. NFL team codes follow the ADL identity contract. Cap hits come from the player’s season history in millions converted to dollars. Match on league year, club and GSIS player ID. Repeated copies of the same contract season are counted once. A blank is unknown, distinct from a reported zero.
* **unmatched_contracts.csv** preserves season charges that did not match one roster entry. They can include former players, recent transactions and players with missing IDs. Do not add them to the roster or classify them as dead money without verification.
* **manifest.json** records the capture time, source URLs, release timestamps when supplied, checksums, coverage and warnings. The original NFLPA report and complete third-party downloads are not republished.

Use one observation per cycle. Charges are annual figures, so average comparable observations rather than summing them. Annual offseason rosters, byes, postseason lists and in-season rosters differ. September through January uses the latest available weekly roster per team, even if that club is on a bye. September uses the annual file until a weekly release exists. Other months use the season roster. Check each club's roster week and each feed’s publication date. The NFLPA report controls the year, including January and the March league-year change.

## ADL interpretation

A priced player belongs to exactly one group, in order of precedence — practice squad, long snapper, offensive line, unclassified or ADL eligible. Reserves are also shown separately and overlap these groups. PS costs cover currently listed players. This cannot recover every dollar previously paid to departed practice-squad players.

The unreconciled amount is the NFLPA charge less matched roster charges. It can include dead money, missing contracts, different reporting cutoffs, adjustments and status changes. Neither source provides a complete dead-money split by position. A precise ADL multiplier also requires verified OL and LS dead charges and any omitted squad costs. The page makes no automatic recommendation. To trace movement, compare the same club and GSIS ID across successive player files. A disappearance alone cannot establish the dead charge.

## Sources and operations

[NFLPA public salary cap report](https://nflpa.com/reports/public-salary-cap-report) · [nflverse weekly rosters](https://github.com/nflverse/nflverse-data/releases/tag/weekly_rosters) · [season rosters](https://github.com/nflverse/nflverse-data/releases/tag/rosters) · [contract histories](https://github.com/nflverse/nflverse-data/releases/tag/contracts) · [nflverse team names](https://github.com/nflverse/nflverse-pbp/blob/master/teams_colors_logos.csv)

nflverse data is adapted under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Contract data is attributed to Over The Cap via nflverse. This collector does not crawl Over The Cap. The weekly research series begins with the first live collection. Earlier partial historical observations are outside this series.

Run the NFL salary cap snapshots workflow manually for a missed current cycle. Outside GitHub Actions, use Python 3.12 with the workflow’s duckdb and openpyxl versions and run the following from the repository root.

```sh
python -m unittest discover -s tests -p test_nfl_cap_snapshot.py -v
python scripts/nfl_cap_snapshot.py --check
python scripts/nfl_cap_snapshot.py
```

A mismatched report, missing club, failed download or insufficient roster coverage fails the run before publication. The workflow will not replace a verified capture. The dashboard flags a latest capture older than eight days. Inspect failed runs and source timestamps before interpreting a movement as a real transaction.
