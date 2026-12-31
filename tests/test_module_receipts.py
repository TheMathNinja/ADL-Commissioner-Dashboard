import unittest
import sys
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import module_receipts as m


class Checks(unittest.TestCase):
    now=datetime(2026,12,26,tzinfo=timezone.utc)
    def test_rotation(self):
        paths=set()
        def unavailable(url): raise TimeoutError()
        for hour in range(6):
            rows=m.run(self.now.replace(hour=hour),unavailable)
            self.assertTrue(all(r['review']==['TimeoutError'] for r in rows))
            paths.update(r['path'] for r in rows)
        self.assertEqual(len(paths),26)
    def test_guardrails(self):
        d=dict(rosterDate='2026-12-26',scoreDate='2026-12-26',minimum=1,
               teams=[dict(id=i,roster=[dict(prev_salary=1,paid=True)],adjustment=0,
                           spend=dict(spending=45),projection=dict(weeks=0,projected_average=45),
                           finals=[None]*17) for i in range(32)],
               quotes=[dict(team=i,id=i,conference='AFC',years=5,prices=[[1,3,4,5]]) for i in range(32)],
               comp=dict(built_at='2026-12-26',teams=[dict(franchise_id=i) for i in range(32)],
                         conferences={k:dict(display=[1]) for k in ['AFC','NFC']}))
        self.assertEqual(m.validate(d,self.now),[])
        d['teams'][1]['adjustment']=1
        d['quotes'][0]['prices']=[]
        d['comp']['conferences']['AFC']['display']=[]
        d['rosterDate']='2026-12-01'
        self.assertEqual(set(m.validate(d,self.now)),{'cap-spending','cap-projection','comp-board','extension-terms','roster-age-review'})

    def test_partial_gameday(self):
        import json
        data=dict(league='FAFL',week=17,teams=[dict(projectedScore=0,opponentIds=[]) for _ in range(32)])
        self.assertEqual(m.forecast_review('FAFL',data),[])
        data['teams'][3].update(projectedScore=None,opponentIds=['a','b'])
        self.assertEqual(m.forecast_review('FAFL',data),['forecast-odds','forecast-points','forecast-series'])
        def read(url):
            return json.dumps(data) if url.endswith('.json') else '<title>'+('x'*501)
        for hour in range(6):
            checks=[r for r in m.run(self.now.replace(hour=hour),read) if r['path'].endswith('/gameday/')]
            self.assertEqual(len(checks),2)
            self.assertTrue(all(r['review'] for r in checks))
