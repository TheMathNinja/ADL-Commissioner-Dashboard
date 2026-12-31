import gzip
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import nfl_contract_events as nfl


class ContractEvents(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.executescript(nfl.SCHEMA)
        self.addCleanup(self.db.close)

    def test_different_decisions(self):
        examples = {
            "Tendered exclusive rights free agent LB John Smith": "erfa_tender",
            "John Smith signed his exclusive rights tender.": "erfa_signed",
            "Tendered a qualifying offer to restricted free agent John Smith": "rfa_tender",
            "John Smith signed RFA tender": "rfa_signed",
            "Placed the non-exclusive franchise tag on John Smith": "franchise",
            "Signed franchise tag tender": None,
            "Exercised fifth-year option on John Smith": "option",
            "Declined his 5th year option": "option_declined",
            "Signed a deal with a fifth-year option": None,
            "Signed a four-year extension": "extension",
            "Activated from the reserve/futures list": None,
            "Traded for future considerations": None,
            "Released a player who signed a reserve/future deal": None,
            "Signed to future/reserve contracts": "future",
            "Signed to a reserve/future contract": "future",
            "Asked to Re-Sign": None,
            "Signed unrestricted free agent": None,
        }
        for line, kind in examples.items():
            with self.subTest(line=line):
                self.assertEqual(nfl.classify(line), kind)

    def test_group_and_unmatched_name(self):
        with tempfile.TemporaryDirectory() as root:
            file = Path(root) / "CHI-2025.html"
            file.write_text("""<select><option selected>2025</option></select>
            <table><tr><td class="nfl-c-transactions-report__date">01/06</td>
            <td>Signed WR John Smith and RB Adam Jones to reserve/future contracts.
            Released LB Tim Miles. Signed Jim Unknown to a future contract.</td></tr></table>""")
            players = {
                nfl.key(name): name
                for name in ["John Smith", "Adam Jones", "Tim Miles"]
            }
            for _ in range(2):
                nfl.club(self.db, "CHI", 2025, "2026-01-01", Path(root), players)
            self.assertEqual(
                self.db.execute("select observed,teams from annual").fetchall(),
                [(2, 1)],
            )
            self.assertEqual(
                self.db.execute("select count(*) from review").fetchone()[0], 1
            )
            file.write_text("<html>No transactions</html>")
            with self.assertRaises(ValueError):
                nfl.club(self.db, "CHI", 2025, "2026-01-02", Path(root), players)
            self.assertEqual(
                self.db.execute("select count(*) from events").fetchone()[0], 2
            )

    def test_distinct_decisions_and_reporting_dates(self):
        for sid, day in [
            ("scrape", "2025-03-13"),
            ("verse:2025", "2025-03-13"),
            ("club:DET:2025", "2025-03-11"),
        ]:
            nfl.add(self.db, sid, day, "DET", "erfa_signed", "A. Jones Jr.", "")
        nfl.add(
            self.db, "club:DET:2025", "2025-03-01", "DET", "erfa_tender", "A Jones", ""
        )
        self.assertEqual(
            self.db.execute("select count(*) from events").fetchone()[0], 2
        )
        self.assertEqual(
            self.db.execute("select count(*) from evidence").fetchone()[0], 4
        )

    def test_espn_pages(self):
        import json

        def page(number):
            return json.dumps(
                {
                    "status": "success",
                    "requestedYear": {"year": 2025},
                    "count": 2,
                    "pageCount": 2,
                    "pageIndex": number,
                    "transactions": [
                        {
                            "team": {"abbreviation": "GB"},
                            "date": f"2025-03-0{number}T07:00Z",
                            "description": "Test",
                        }
                    ],
                }
            )

        rows = nfl.reports.espn_rows(2025, lambda url, _: page(int(url[-1])))
        self.assertEqual(rows["GBP"], [("2025-03-01", "Test"), ("2025-03-02", "Test")])
        with self.assertRaises(ValueError):
            nfl.reports.espn_rows(2025, lambda *_: page(1))
        with self.assertRaises(ValueError):
            nfl.reports.espn_rows(2026, lambda *_: page(1))

    def test_erfa_report_matching(self):
        db = self.db
        # No signing from a tender, an uncorroborated news report or another franchise.
        nfl.add(
            db, "club:CHI:2025", "2025-03-01", "CHI", "erfa_tender", "Test Player", ""
        )
        nfl.candidate(
            db, "espn:DET:2025", "2025-03-02", "DET", "Test Player", "ERFA signing"
        )
        nfl.candidate(
            db, "club:CHI:2025", "2025-02-28", "CHI", "Test Player", "Re-signed"
        )
        nfl.reconcile(db)
        self.assertEqual(
            db.execute("SELECT basis FROM erfa_audit").fetchall(), [("unresolved",)]
        )
        nfl.candidate(
            db, "club:CHI:2025", "2025-03-04", "CHI", "Test Player", "Re-signed"
        )
        for _ in range(2):
            nfl.reconcile(db)
            self.assertEqual(
                db.execute("SELECT basis FROM erfa_audit").fetchall(), [("matched",)]
            )
        nfl.add(db, "verse:2025", "2025-03-05", "CHI", "erfa_signed", "Test Player", "")
        nfl.reconcile(db)
        self.assertEqual(
            db.execute("SELECT basis FROM erfa_audit").fetchall(), [("league",)]
        )
        self.assertEqual(
            db.execute(
                "SELECT count(*) FROM events WHERE kind='erfa_signed'"
            ).fetchone(),
            (1,),
        )

    def test_roundup_headings(self):
        raw = b"""<h1>Transactions</h1><p class="byline">March 2, 2025</p>
        <div class="entry-content"><h3>ERFAs</h3>
        <p>Tendered:</p><ul><li>Bears: LB Test One</li></ul>
        <p>Non-tendered:</p><ul><li>Bears: S Test Two</li></ul>
        <p>Chicago Bears</p><ul><li>Signed ERFA tender: DL Test Three</li>
        <li>Withdrew ERFA tender: CB Test Four</li></ul></div>"""
        day, rows = nfl.reports.report(
            raw, 2025, {"Bears": "CHI", "Chicago Bears": "CHI"}
        )
        self.assertEqual(day, "2025-03-02")
        self.assertEqual(
            rows,
            [
                ("CHI", "erfa_tender", "LB Test One"),
                ("CHI", "erfa_signed", "DL Test Three"),
            ],
        )
        with self.assertRaises(ValueError):
            nfl.reports.report(raw, 2026, {})

    def test_archive_review_cases(self):
        self.db.deserialize(gzip.decompress(nfl.ARCHIVE.read_bytes()))
        for year, team, player, expected in [
            (2022, "BAL", "Ty'Son Williams", "withdrawn"),
            (2023, "DEN", "Corliss Waitman", "withdrawn"),
            (2023, "WAS", "Jeremy Reaves", None),
            (2023, "NYJ", "Blake Hance", None),
            (2025, "NEP", "Demontrey Jacobs", "supplement"),
            (2025, "NYG", "Tommy DeVito", "matched"),
            (2025, "GBP", "Emanuel Wilson", "league"),
        ]:
            self.assertEqual(
                self.db.execute(
                    "SELECT basis FROM erfa_audit WHERE year=? AND team=? AND player=?",
                    (year, team, player),
                ).fetchall(),
                [(expected,)] if expected else [],
            )
        self.assertFalse(
            self.db.execute("""
            SELECT year FROM erfa_audit GROUP BY year
            EXCEPT SELECT year FROM annual WHERE kind='erfa_signed'
        """).fetchall()
        )

    def test_published_archive(self):
        self.db.deserialize(gzip.decompress(nfl.ARCHIVE.read_bytes()))
        self.assertEqual(self.db.execute("pragma integrity_check").fetchone()[0], "ok")
        self.assertFalse(self.db.execute("pragma foreign_key_check").fetchall())
        self.assertTrue(
            set(r[0] for r in self.db.execute("select distinct team from events"))
            <= nfl.MFL_TEAMS
        )
        self.assertEqual(
            self.db.execute(
                "select count(*) from evidence where source='scrape'"
            ).fetchone()[0],
            2712,
        )
        self.assertEqual(
            self.db.execute(
                "select count(*) from events where year=2025 and team='MIA' and kind='erfa_signed' and player in ('Kion Smith','Cameron Goode')"
            ).fetchone()[0],
            2,
        )
        self.assertEqual(
            self.db.execute(
                "select count(*) from events where year=2025 and team='CHI' and kind='future'"
            ).fetchone()[0],
            13,
        )
        self.assertIn(
            "nfl-contracts.html", (nfl.ROOT / "R/nfl_realism_template.html").read_text()
        )
        self.assertNotIn("CONTRACT_DATA", nfl.PAGE.read_text())


class ADLComparison(unittest.TestCase):
    def test_awards_separate_player_copies_and_later_auctions(self):
        import adl_contract_activity as adl
        from datetime import datetime

        def win(day, club, amount):
            return dict(
                type="AUCTION_WON",
                transaction=f"12345|{amount}|",
                franchise=club,
                timestamp=str(
                    int(datetime(2025, 4, day, 12, tzinfo=adl.ET).timestamp())
                ),
            )

        rows = [
            win(1, "0001", 0),
            win(1, "0001", 0),
            win(3, "0017", 1000),
            win(8, "0001", "25.00"),
            dict(type="AUCTION_BID"),
        ]
        payload = {"transactions": {"transaction": rows}}
        self.assertEqual(len(adl.future_wins(payload, 2025)), 2)
        rows.append(win(9, "0002", 5000))
        with self.assertRaises(ValueError):
            adl.future_wins(payload, 2025)

    def test_contract_ledger(self):
        import adl_contract_activity as adl

        summary = [["Club", "ERFA1", "RFA 1", "FT", "5YO", "BR/mEXT 1"]]
        summary.extend([[t] for t in sorted(adl.MFL_TEAMS)])
        summary[1].extend(
            ["A. One", "B. Two (ERFA)", "C. Three (EFT)", "D. Four", "E. Five (mEXT)"]
        )
        summary[2].extend(["", "", "A. Six (TT)"])
        header = ["TENDERED PLAYER", "FRAN", "TAG", "HIGH BIDDER", "DECISION"]
        ht = ["NFC PLAYER", "GM", "old", "yrs", "EXT YRS", "5YO", "WEEK"]
        tabs = {
            "Summary": summary,
            "FT Auc": [
                ["name", "FRAN", "TAG"],
                ["C. Three", "ARI", "EFT"],
                ["Other", "DEN", "NEFT"],
            ],
            "NFC RFA": [header, ["Player", "ARI", "SRFA", "ARI", "Retain"]],
            "AFC RFA": [header, ["Player", "BAL", "ORFA", "CIN", "Transfer"]],
            "EXT": [
                ht + ["AFC PLAYER"] + ht[1:],
                [],
                ["F. Six", "ARI", "", "", "1", "", "0"],
                ["Visual Aid"],
            ],
        }
        rows = adl.read_contracts(tabs)
        self.assertEqual(len(rows["erfa_signed"]), 2)
        self.assertEqual(rows["erfa_signed"], rows["erfa_tender"])
        self.assertEqual(len(rows["franchise"]), 2)
        self.assertEqual(len(rows["rfa_tender"]), 2)
        for k in ("extension", "market_designations", "rfa_signed", "option"):
            self.assertEqual(len(rows[k]), 1)
        tabs["EXT"].extend([["not a contract"], ["A. Overflow", "ARI", "", "", "2", "", "16"] + [""]*18 + ["iEXT-v1"]])
        self.assertEqual(len(adl.read_contracts(tabs)["extension"]), 2)
        del summary[-1]
        with self.assertRaises(ValueError):
            adl.read_contracts(tabs)

    def test_comparison_view(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.deserialize(gzip.decompress(nfl.ARCHIVE.read_bytes()))
        self.assertEqual(
            db.execute(
                "select adl_count from contract_comparison where year=2025 and kind='erfa_signed'"
            ).fetchone(),
            (78,),
        )
        self.assertEqual(
            db.execute(
                "select sum(observed) from adl_annual where year between 2021 and 2025 and kind='future'"
            ).fetchone(),
            (1047,),
        )
        self.assertEqual(
            db.execute(
                "select count(*) from contract_comparison where kind='option_declined' and adl_minus_nfl is not null"
            ).fetchone(),
            (0,),
        )
        self.assertNotIn('id="adl" type="number"', nfl.PAGE.read_text())
