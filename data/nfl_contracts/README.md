# NFL contract activity

[Open Contract Activity](https://themathninja.github.io/ADL-Commissioner-Dashboard/nfl-contracts.html) from the NFL Realism Report. Enter an ADL count for the same decision and calendar year to display the difference. Browser inputs are temporary. This research does not read or write MFL rosters, evaluate compliance or alter bylaws.

## What a count means

The published measure counts distinct players on a team for a decision in a calendar year. For example, a January 2025 reserve/future deal counts in 2025. A tender and its signing are separate. Repeated reports of the same decision collapse even if reported on different dates. Two separate transactions of the same type for one player and franchise in a year also collapse. See the underlying evidence for dates. Compare years with similar source coverage. Avoid interpreting a missing report as zero or an ADL excess over the observed count as proof of a rules problem.

* ERFA history uses the original NFL.com signings scrape and nflverse FA03 rows, first observed in 1993. The 2,712 historical scrape entries all have a matching league record after normalizing Mike Jackson's name. The initial scrape covers the 1965–2025 search window. Its first reported transaction is from 1966. The original export is kept outside this repository. The archive contains only relevant NFL facts, source row identifiers and provider names.
* nflverse releases by league season. The collector groups by the actual transaction date. It never treats an ordinary January signing as a reserve/future contract or converts FS01 to a tender. The NFL.com and nflverse reports have substantial overlap.
* Club transaction logs start in 2021, matching the ADL historical report window. The collector checks all 32 official sites. Dallas has no readable table at the shared URL pattern. Even a readable table can omit classes of transactions. Each club's coverage and player reporting can vary by year. No category has verified league-wide completeness.
* Only explicit club wording supplies reserve/future signings, designations, extensions and options. Contract extensions include announced agreements. Tender types are classified separately from signatures. Unspecified tender offers, activations, unrecognized names and ambiguous reports can appear in the review queue. A recognized subset of a group can count while its remaining names await review.
* The name lookup uses nflverse players and supplemental spellings from club reports. The key removes accents, punctuation and generational suffixes. Name changes and homonyms can cause misses or collisions. Join to ESB or GSIS when available. Current MFL franchise codes apply to older seasons. The scrape's raw nicknames are resolved with unambiguous player/date joins at import.

## Storage and refresh

The compressed [SQLite archive](../../docs/downloads/nfl-contracts.sqlite.gz) is both the published download and the input to the next cycle. Decompress it before opening in SQLite. The report embeds its data for offline use. It links to source pages, which can change. The database retains the matched club clauses and reported dates.

* `sources` tracks input size, URL, last read and status. `stale` keeps the previous successful records. `unavailable` has no usable snapshot.
* `evidence` preserves individual observations. `events`, `annual` and `team_year` are deduplicated SQL views. `review` holds excerpts needing interpretation.
* The [workflow](../../.github/workflows/nfl-contract-activity.yml) runs at 13:23 UTC on the second of each month or by manual dispatch. It refreshes the current and prior calendar years of club logs and the two latest applicable league files. The new season file enters the scheduled import in April. Previously imported years remain in the database. A full backfill also picks up older corrections.
* A failed club read keeps prior evidence. Significant source shrinkage, widespread failures, an unreadable league file, or failed validation prevents publishing the affected snapshot. Use the Actions run log to diagnose a failed refresh. Historical versions remain in Git.

From the repository root with Python 3.12, run the following commands as needed.

```sh
python -m pip install beautifulsoup4==4.15.0
python -m unittest discover -s tests -p test_nfl_contract_events.py
python scripts/nfl_contract_events.py --render
python scripts/nfl_contract_events.py
```

For a full historical refresh, use `--backfill`. To initialize an empty archive, also supply `--original /path/to/transactions_1965_2025_final.rds` with pyreadr installed, or a CSV with the same columns. For offline tests, `--cache DIR` reads YEAR.csv, players.csv.gz and TEAM-YEAR.html files from the specified directory. Keep input files outside the public checkout.
