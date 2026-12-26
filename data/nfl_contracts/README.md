# ADL and NFL contract activity

[Open Contract Activity](https://themathninja.github.io/ADL-Commissioner-Dashboard/nfl-contracts.html) from the NFL Realism Report. Select a year or decision to see ADL counts, observed NFL counts and ADL minus NFL. [Download all comparisons](../../docs/downloads/contract-comparisons.csv). This research does not read or write MFL rosters, evaluate compliance or alter bylaws.

## ADL sources and interpretation

The comparison starts in 2021. [ADL bylaws](https://docs.google.com/document/d/12l8eriNPrC1aY9LRgPlXQHJtNxSfOzmnfv0zJBUY1jU/edit) sections VIII and X explain why a few categories differ. The dashboard shows player decisions per team using 32 as the denominator for both leagues. Each separately owned conference copy can count. Raw ADL workbooks and transaction responses remain outside this repository. Missing counts and gaps are blank in the CSV.

| Decision | ADL measure |
| --- | --- |
| Reserve/future | MFL league 60206 opening spring auction wins, including zero-dollar awards. Deduplicate by franchise and player ID within the first 96 hours of March/April awards. Validate the $0–$100,000 budget and $1,000 increments. Later roster cuts and trades do not change the league count. Team participation reflects the initial award. |
| ERFA | Count each named Summary ERFA slot plus explicit ERFA markers in RFA slots. Tendering automatically assigns one year. The same action appears under both measures. |
| Franchise | Combine Summary with FT Auc by franchise. Include EFT and NEFT. Exclude TT. Some exclusive tags skipped auction and some later tags appear only on FT Auc. |
| RFA tender | Count the AFC and NFC RFA auction ledgers. The 2025 Summary lists one extra Cincinnati RRFA. The ledgers and MFL RFA auction both have 32, so the report uses 32. |
| RFA signing | Proxy for uncontested tender acceptance using retained players with the tendering franchise as high bidder. Excludes matched offers, transfers and missing high bidders. |
| Extensions | Standard EXT filings across both conferences, with separate oEXT and iEXT tabs in 2023. Use week zero for offseason. Exclude buyouts and market auction tags. Show mEXT designations separately because the player can transfer. |
| Options | Named 5YO declarations in Summary. There is no reliable decline ledger. An eligible player without a declaration is not counted as an explicit decline. |

The monthly job reads the current year's Google Sheet with the existing service account and the MFL transactions export through the shared request budget. In January through March it also finalizes the prior year. For new seasons it looks up the exact title `YYYY ADL Contract Admin` among sheets visible to that account. It needs read access to the new annual sheet. Incomplete reads, unrecognized layouts or large count regressions stop publication. Closed years remain frozen in `adl.json`. Its count arrays contain decisions and participating teams, in that order.

For an offline backfill, put private files named `YYYY-admin.json` (tab titles mapped to formatted rows of cells for Summary, FT Auc, AFC RFA, NFC RFA, EXT or oEXT and iEXT) and `YYYY-transactions.json` (MFL export) outside the repository. Run `python scripts/adl_contract_activity.py --archive PATH`, then `python scripts/nfl_contract_events.py --render`. The database stores ADL aggregates in `adl_annual`. The view `contract_comparison` joins them to NFL observations. Only the aggregate JSON, comparison CSV, SQLite archive and rendered page are updated by the scheduled job.

## NFL counting rules

The published measure counts distinct players on a team for a decision in a calendar year. For example, a January 2025 reserve/future deal counts in 2025. A tender and its signing are separate. Repeated reports of the same decision collapse even if reported on different dates. Two separate transactions of the same type for one player and franchise in a year also collapse. See the underlying evidence for dates. Compare years with similar source coverage. Avoid interpreting a missing report as zero or an ADL excess over the observed count as proof of a rules problem.

* ERFA history uses the original NFL.com signings scrape and nflverse FA03 rows, first observed in 1993. The 2,712 historical scrape entries all have a matching league record after normalizing Mike Jackson's name. The initial scrape covers the 1965–2025 search window. Its first reported transaction is from 1966. The original export is kept outside this repository. The scrape import contains only relevant NFL facts, source row identifiers and provider names.
* nflverse releases by league season. The collector groups by the actual transaction date. It never treats an ordinary January signing as a reserve/future contract or converts FS01 to a tender. The NFL.com and nflverse reports have substantial overlap.
* Club transaction logs start in 2021, matching the ADL historical report window. The collector checks all 32 official sites. Dallas has no readable table at the shared URL pattern. Even a readable table can omit classes of transactions. Each club's coverage and player reporting can vary by year. No category has verified league-wide completeness.
* Club reports supply reserve/future signings, franchise tags and extensions. The supplemental reports below also cover tender decisions and fifth-year options. Contract extensions include announced agreements. Tender types are classified separately from signatures. Unspecified tender offers, activations, unrecognized names and ambiguous reports can appear in the review queue. A recognized subset of a group can count while its remaining names await review.
* The name lookup uses nflverse players and supplemental spellings from club reports. The key removes accents, punctuation and generational suffixes. Name changes and homonyms can cause misses or collisions. Join to ESB or GSIS when available. Current MFL franchise codes apply to older seasons. The scrape's raw nicknames are resolved with unambiguous player/date joins at import.

## How to evaluate ERFA evidence

For 2021 onward, the dashboard and CSV separate the NFL total into three mutually exclusive groups. The SQLite view `erfa_audit` also identifies unmatched tenders by team and player. The sum of the first three groups must equal the published signing count.

| Basis | Evidence |
| --- | --- |
| League | A signing in the original NFL.com scrape or nflverse FA03. Overlapping records count once. |
| Additional direct report | A club announcement or a [Pro Football Rumors](https://www.profootballrumors.com/) report explicitly identifying the ERFA signing, absent from the league feeds. For example, the [February 21, 2025 report](https://www.profootballrumors.com/2025/02/minor-nfl-transactions-2-21-25) distinguishes two Patriots signatures from the prior day's offers. |
| Matched | A separate affirmative re-signing within 0–60 days after an ERFA offer, or an official re-signing within seven days of an explicit [ESPN ERFA signing](https://www.espn.com/nfl/team/transactions/_/name/buf/season/2025). Require the same team, player and calendar year, at least one club record and no recorded RFA conflict or known withdrawal. A paired record is less certain than an explicit announcement. See `candidates` for the underlying reports and `evidence` for the qualifying records. |
| Unresolved | A documented ERFA offer without sufficient signing evidence. Excluded. Other offers may never have been publicly reported. |
| Withdrawn | A documented offer with a separately verified withdrawal and no signing. Excluded. The [withdrawal list](withdrawals.csv) is manually sourced and incomplete. |

A team can re-sign an eligible player early without issuing a formal tender. Include explicit ERFA re-signings, including early ones. Exclude players mentioned only as prospective ERFAs, generic new deals alone, roster appearances, salaries and unsigned offers. A signing does not create a tender record. For a stricter comparison, use just the league and additional direct columns. The gap is sensitive to both missing reports and the league's automatic contract rule. An empty unresolved list cannot establish complete coverage.

The collector checks the [annual article index](https://www.profootballrumors.com/sitemap-posttype-post.2025.xml) for ERFA tender headlines, February–June minor transactions and annual fifth-year option trackers. It reads structured lists, not every article or paragraph. The option year is the calendar year of the decision. Tracker dates reflect article publication and can precede later updates. Pending options and extensions without explicit exercise or decline do not qualify. RFA labels that conflict with league ERFA records are sent to review. ESPN alone cannot add a signing. In 2023, for example, [Washington's log](https://www.commanders.com/team/transactions/2023) identifies Jeremy Reaves as an RFA despite an [ESPN ERFA label](https://www.espn.com/nfl/team/transactions/_/name/wsh/season/2023).

ESPN had no readable Washington table in 2021 at initial import. Clubs, news reports and league feeds may use the same underlying information. Agreement is useful for checking identity and classification, but source counts cannot estimate the share of missing players.

## Storage and refresh

The compressed [SQLite archive](../../docs/downloads/nfl-contracts.sqlite.gz) is both the published download and the input to the next cycle. Decompress it before opening in SQLite. The report embeds its data for offline use. It links to source pages, which can change. The database retains the matched club clauses and reported dates.

* `sources` tracks input size, URL, last read and status. `stale` keeps the previous successful records. `unavailable` has no usable snapshot.
* `evidence` preserves individual observations. `events`, `annual` and `team_year` are deduplicated SQL views. `review` holds excerpts needing interpretation.
* The [workflow](../../.github/workflows/nfl-contract-activity.yml) runs at 13:23 UTC on the second of each month or by manual dispatch. It refreshes the current and prior calendar years of club logs and the two latest applicable league files. It also refreshes ESPN team logs from the [calendar-year transactions feed](https://site.api.espn.com/apis/site/v2/sports/football/nfl/transactions?dates=20250101-20251231&limit=1000&page=1) after validating page and row counts, discovers new Pro Football Rumors articles for those years and revisits the current option tracker through June. Daily reports are retained as snapshots. The new season file enters the scheduled import in April. Previously imported years remain in the database. A full backfill also picks up older corrections.
* A failed club read keeps prior evidence. Significant source shrinkage, widespread failures, an unreadable league file, or failed validation prevents publishing the affected snapshot. Use the Actions run log to diagnose a failed refresh. Historical versions remain in Git.

From the repository root with Python 3.12, run the following commands as needed.

```sh
python -m pip install beautifulsoup4==4.15.0
python -m unittest discover -s tests -p test_nfl_contract_events.py
python scripts/nfl_contract_events.py --render
python scripts/nfl_contract_events.py
```

For a full historical refresh, use `--backfill`. To initialize an empty archive, also supply `--original /path/to/transactions_1965_2025_final.rds` with pyreadr installed, or a CSV with the same columns. For offline tests, `--cache DIR` reads YEAR.csv, players.csv.gz, teams.csv (nflverse teams_colors_logos), TEAM-YEAR.html, espn-YEAR-PAGE.json, pfYY (yearly sitemap) and rYYYY-SLUG (article) files from the specified directory. Keep input files outside the public checkout.
