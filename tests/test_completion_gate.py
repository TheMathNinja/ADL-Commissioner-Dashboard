from datetime import datetime,timedelta,timezone
import unittest,sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import value_dispatch as v

class Gate(unittest.TestCase):
    now=datetime(2027,1,1,4,tzinfo=timezone.utc)
    def data(self,phase='completed',minutes=40):
        return dict(job=dict(id='a',season=2026,status=phase,throughWeek=16,
                   requestedAt=(self.now-timedelta(minutes=minutes)).isoformat(),finishedAt=self.now.isoformat()),
                   current=dict(throughWeek=16,generatedAt=self.now.isoformat()))
    def test_progress(self):
        for phase in ['queued','running']:
            for age,want in [(1,'pending'),(45,'slow'),(104,'slow'),(105,'stalled')]:
                self.assertEqual(v.phase(self.data(phase,age),self.now),want)
        self.assertEqual(v.phase(self.data('failed'),self.now),'failed')
    def test_identity(self):
        self.assertEqual(v.phase(self.data(),self.now),'completed')
        for k,val in [('throughWeek',15),('season',2027),('requestedAt',None)]:
            d=self.data()
            d['job'][k]=val
            self.assertEqual(v.phase(d,self.now),'unverified')
        d=self.data()
        d['current']['generatedAt']=(self.now-timedelta(hours=1)).isoformat()
        self.assertEqual(v.phase(d,self.now),'unverified')
    def test_no_private_job_while_busy(self):
        for phase in ('running','queued','failed'):
            with patch.object(v,'site',return_value=self.data(phase,110)),patch.object(v,'private') as private:
                v.check(self.now)
                private.assert_not_called()
    def test_dispatch_exactly_once_after_publication(self):
        d=self.data()
        bank=dict(id='old',forecastGeneratedAt=d['current']['generatedAt'],throughWeek=16)
        for mode,want in [('new','requested'),('duplicate','held'),('reserve','held'),
                          ('superseded','superseded'),('building','local-build')]:
            runs=[dict(created_at=self.now.isoformat())] if mode=='duplicate' else []
            sequence=[d,{} if mode=='building' else dict(manifest=bank),
                      self.data('running') if mode=='superseded' else d,dict(manifest=bank)]
            with patch.object(v,'site',side_effect=sequence),patch.object(v,'private',return_value=dict(workflow_runs=runs)),patch.object(v,'document',return_value=({},None)),patch.object(v,'eligible',return_value=mode!='reserve'),patch.object(v,'urlopen') as send,patch.dict(v.os.environ,PRIVATE_REPORT_TOKEN='test'):
                self.assertEqual(v.check(self.now),want)
                self.assertEqual(send.call_count,int(mode=='new'))
    def test_unknown_or_no_heartbeat(self):
        for mode,want in [('running','worker-unverified'),('failed','timeout')]:
            d=self.data(mode,111)
            d['job']['error']='timed out'
            with patch.object(v,'site',side_effect=[d,{}]):
                self.assertEqual(v.check(self.now),want)
    def test_schedule_only(self):
        for event,paused in [('workflow_dispatch',''),('schedule','paused')]:
            with patch.dict(v.os.environ,GITHUB_EVENT_NAME=event,PRIVATE_DISCRETIONARY_ACTIONS=paused),patch.object(v,'check') as check:
                v.monitor()
                check.assert_not_called()

class ProductionClock(unittest.TestCase):
    def test_external_scheduler_and_guards(self):
        base=dict(GITHUB_EVENT_NAME='workflow_dispatch',GITHUB_ACTOR='TheMathNinja',
                  GITHUB_REPOSITORY='TheMathNinja/ADL-Commissioner-Dashboard',GITHUB_REF='refs/heads/main',
                  DRY_RUN='false',VERIFY_COVERAGE='false')
        for change in ({},{'DRY_RUN':'true'},{'VERIFY_COVERAGE':'true'},{'GITHUB_ACTOR':'other'},
                       {'GITHUB_REF':'other'},{'PRIVATE_DISCRETIONARY_ACTIONS':'paused'},
                       {'GITHUB_REPOSITORY':'other'},{'GITHUB_EVENT_NAME':'push'}):
            with patch.dict(v.os.environ,{**base,**change},clear=True),patch.object(v,'check',return_value='pending') as check:
                v.monitor()
                self.assertEqual(check.call_count,int(not change))
