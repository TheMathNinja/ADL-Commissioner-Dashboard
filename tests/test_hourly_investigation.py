from datetime import datetime,timezone,timedelta
import sys, unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import hourly_investigation as h

class Policy(unittest.TestCase):
    def test_fail_closed(self):
        now=datetime.now(timezone.utc)
        b=dict(plan='free',status='verified',billedActionsUSD=0,checkedAt=now.isoformat(),
               usedLinuxEquivalentMinutes=300,remainingLinuxEquivalentMinutes=1700,
               includedMinutes=2000,month=now.strftime('%Y-%m'))
        r=dict(billing=b,forecastVerified=True,projectedMonthEnd=600,discretionaryPaused=False)
        self.assertTrue(h.affordable(r,now))
        for delta in [dict(projectedMonthEnd=1441),dict(billing={}),dict(forecastVerified=False),
                      dict(discretionaryPaused=True),dict(billing=dict(b,checkedAt=(now-timedelta(hours=13)).isoformat()))]:
            self.assertFalse(h.affordable(dict(r,**delta),now))

    def test_scope_dedupe_and_daily_cap(self):
        now=datetime.now(timezone.utc)
        def read(repo,path):
            if '/jobs' in path:
                return dict(jobs=[dict(id=5,name='audit',conclusion='failure',steps=[])])
            return dict(workflow_runs=[dict(path='test.yml',head_repository=dict(full_name=repo),
                updated_at=(now-timedelta(hours=1)).isoformat(),event='schedule',id=4,run_attempt=1)]*2)
        found=h.candidates(now,read)
        self.assertEqual(len(found),4)
        chosen=h.select(found,[],now)
        record=dict(created_at=now.isoformat(),display_title='Investigation '+chosen['key'])
        self.assertNotEqual(h.select(found,[record],now),chosen)
        self.assertIsNone(h.select(found,[record,record],now))

    def test_incomplete_projection(self):
        from unittest.mock import patch
        index=dict(league='FAFL',currentWeek=15,weeks=[15],generatedAt='t')
        data=dict(generatedAt='t',teams=[dict(score=0,projectedScore=0) for _ in range(32)])
        with patch.object(h,'get_json',side_effect=[index,data,index,data]):
            self.assertTrue(h.snapshot('FAFL'))
            data['teams'][0]['projectedScore']=None
            self.assertFalse(h.snapshot('FAFL'))

class HourlyBackstop(unittest.TestCase):
    def test_claim_precedes_dispatch_and_survives_uncertainty(self):
        state={}; calls=[]
        now=datetime(2026,12,24,11,8,tzinfo=timezone.utc)
        def dispatch():
            calls.append('post')
            raise TimeoutError()
        def save(s):
            self.assertTrue(s['hourlyBackstop'])
            calls.append('save')
        with self.assertRaises(TimeoutError):
            h.backstop(state,now,[],save,dispatch)
        h.backstop(state,now,[],save,dispatch)
        self.assertEqual(calls,['save','post'])

    def test_current_success_or_outstanding_work_prevents_dispatch(self):
        now=datetime.now(timezone.utc)
        for status in ('queued','in_progress','waiting','completed'):
            row=dict(status=status,conclusion='success',created_at=now.isoformat())
            h.backstop({},now,[row],self.fail,self.fail)

    def test_new_failures_eligible_before_email(self):
        now=datetime.now(timezone.utc)
        def read(repo,path):
            if '/jobs' in path:
                return dict(jobs=[dict(id=5,name='audit',conclusion='failure',steps=[])])
            return dict(workflow_runs=[dict(path='test.yml',head_repository=dict(full_name=repo),
                updated_at=now.isoformat(),event='schedule',id=4,run_attempt=1)])
        self.assertEqual(len(h.candidates(now,read)),4)
