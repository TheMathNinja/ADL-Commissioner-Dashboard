import csv
from datetime import date, datetime, timezone
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import nfl_cap_snapshot as cap


class CapArchive(unittest.TestCase):
    def test_rollover(self):
        self.assertEqual(cap.cycle(date(2027,1,4)), date(2026,12,29))
        self.assertEqual(cap.cycle(date(2027,1,5)), date(2027,1,5))
        self.assertEqual(cap.cycle(date(2026,12,24)), date(2026,12,22))

    def test_report(self):
        def read(clubs, extra=0):
            book = cap.openpyxl.Workbook()
            for line in [['Report'],['Year:',2027],['Base',310000000],
                         ['Team','Current Contracts','Previous Year Carryover','Team Cap','Cap Room']]:
                book.active.append(line)
            for club in clubs:
                book.active.append([club,80,12,301000000,9000000])
                book.active.append([club,80,12,281000000,29000000+extra])
            buf = io.BytesIO()
            book.save(buf)
            return cap.parse_report(buf.getvalue(), {k:k for k in clubs})
        year, base, data = read(cap.MFL_TEAMS)
        self.assertEqual((year, base, data['BUF']['team_charge'], data['BUF']['alternate_room']),
                         (2027,310000000,301000000,29000000))
        with self.assertRaises(ValueError):
            read(cap.MFL_TEAMS, 300)
        with self.assertRaises(ValueError):
            read(['BUF'])

    def test_identity_and_buckets(self):
        roster = [('BUF',5,'DEV','P01','Example','OL','C','1'),
                  ('ARI',5,'RES','R01','Other','OL','G','2'),
                  ('ARI',5,'ACT','A01','Snapper','OL','LS','3')]
        players, pending = cap.match(roster, {('BUF',5):('1','Example',200000),
                                             ('BUF',6):('2','Other',700000)})
        self.assertEqual(players[0]['bucket'], 'practice_squad')
        self.assertEqual(players[1]['bucket'], 'OL')
        self.assertEqual(players[2]['bucket'], 'LS')
        self.assertEqual(len(pending), 1)
        self.assertIsNone(players[1]['cap_usd'])
        with self.assertRaises(ValueError):
            cap.match(roster*2, {})
        self.assertEqual(cap.classify('reserve','TE','TE'), 'eligible')

    def test_no_edit_on_rerun_and_new_season(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            teams = {c:dict(team_charge=100,room=10,adjusted_limit=110,alternate_charge=None,carryover=5)
                     for c in cap.MFL_TEAMS}
            roster = [(c, 1, 'ACT', 'A01', str(i), 'QB', 'QB', str(i))
                      for c in teams for i in range(40)]
            contracts = {(r[0],i+1):(r[-1],r[4],1) for i,r in enumerate(roster)}
            with patch.object(cap,'parse_report',return_value=(2027,310000000,teams)), \
                 patch.object(cap,'team_keys'),patch.object(cap,'published',return_value='2027-09-13'), \
                 patch.object(cap,'contract_rows',return_value=contracts), \
                 patch.object(cap,'roster_rows',return_value=roster):
                def run(day):
                    return cap.capture(root, datetime(2027,9,day,20,tzinfo=timezone.utc),
                                       lambda url:b'data', lambda:b'NFLPA')
                self.assertTrue(run(14))
                self.assertFalse(run(15))
                self.assertTrue(run(21))
                self.assertEqual(len(json.loads((root/'index.json').read_text())), 2)
                (root/'2027/2027-09-21/players.csv').write_text('damaged')
                with self.assertRaises(ValueError):
                    run(22)

    def test_committed_snapshot(self):
        history = json.loads((cap.ROOT/'index.json').read_text())
        self.assertEqual(len({r['cycle'] for r in history}),len(history))
        for entry in history:
            cap.existing(cap.ROOT, date.fromisoformat(entry['date']))
        recent = history[0]
        folder = cap.ROOT/str(recent['season'])/recent['date']
        teams = list(csv.DictReader((folder/'teams.csv').read_text().splitlines()))
        players = list(csv.DictReader((folder/'players.csv').read_text().splitlines()))
        self.assertEqual({r['team'] for r in teams}, cap.MFL_TEAMS)
        self.assertEqual(len(players), recent['players'])
        self.assertEqual(sum(bool(p['cap_usd']) for p in players),recent['matched'])
        for team in teams:
            self.assertEqual(sum(int(p['cap_usd'] or 0) for p in players if p['team']==team['team']),
                             int(team['roster_cap']))
            self.assertEqual(sum(int(team[x]) for x in ('practice_squad','OL','LS','eligible','unclassified')),
                             int(team['roster_cap']))
