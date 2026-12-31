"""No network or real sheet writes."""
import sys
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch
from datetime import timedelta
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import adl_final_salaries as salary
import adl_closeout as control


class Closeout(unittest.TestCase):
    def test_clock_guards(self):
        for at in (control.FINAL-timedelta(days=1),control.END):
            with patch.object(salary,'now',return_value=at),patch.object(salary,'Ledger') as ledger:
                salary.main(True)
                ledger.assert_not_called()

    def test_scope(self):
        before = dict.fromkeys(control.TARGETS,'on')
        keep = dict(WAIVERS0001='on',LINEUPS0010='on',TAXI_SQUAD0001='on',LOCKOUT='No',LEAGUE_ID='60206')
        before.update(keep)
        calls = []
        client = SimpleNamespace(load=lambda url,data:calls.append(data))
        with patch.object(control,'read_abilities',side_effect=[before,before,keep,keep]), \
             patch.object(control,'now',return_value=control.CUTOFF),patch.object(control.draft,'mfl'), \
             patch.object(control,'deadline',return_value=control.CUTOFF):
            control.lock(client,True)
            control.lock(client,True)
        self.assertEqual(calls,[keep])
        self.assertEqual(len(control.TARGETS),64)

    def test_rankings(self):
        rows = [dict(player_pos=p,player_id=str(i),player_name='Player '+str(i),player_team='FA',conference='AFC',
                     franchise='BUF',salary=v) for p in salary.POSITIONS if p!='PK/PN'
                for i,v in enumerate([3,7,5,4])]
        curve = salary.curves(rows)
        self.assertEqual(len(curve),72+4)
        self.assertEqual([x['salary'] for x in curve if x['position']=='QB' and x['rank']>0],[7,5,4,3])
        self.assertEqual(curve[1]['salary'],8)
        ops = salary.requests(curve)
        self.assertEqual(len(ops),13)
        self.assertEqual(ops[0]['duplicateSheet']['newSheetName'],'End26 Sal')
        for op in ops[1:]:
            self.assertEqual(op['updateCells']['range']['sheetId'],salary.NEW_ID)
        grid = [['']*48 for _ in range(404)]
        grid[0][1::4]=salary.POSITIONS
        for i,row in enumerate(grid[2:]):
            row[0]=i-1
        for entry in curve:
            col=1+4*salary.POSITIONS.index(entry['position'])
            grid[entry['rank']+3][col:col+3]=[entry['player'] or '',entry['conference'] or '',entry['salary']]
        salary.validate_grid(grid,curve)
        grid[-1][1]='old name'
        with self.assertRaises(RuntimeError):
            salary.validate_grid(grid,curve)

    def test_disagreement(self):
        with self.assertRaises(RuntimeError):
            salary.reconcile([dict(franchise='BUF',player_id='13400',salary=1.0,years=1)],
                             'franchise,player_id,prev_salary,prev_years\nBUF,13400,2,1\n')
