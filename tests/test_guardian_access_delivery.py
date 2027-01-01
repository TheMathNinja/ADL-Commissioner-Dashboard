import sys
from pathlib import Path
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from guardian_incidents import covered_access_failure

class AccessDelivery(unittest.TestCase):
    def setUp(self):
        self.run=dict(id=123,created_at='2027-01-01T00:03:00Z',path='.github/workflows/guardian.yml',conclusion='failure')
        self.jobs=[dict(name='guardian',steps=[dict(name='Run npm run check',conclusion='failure')])]
        self.audit=dict(id='123-1-monitor',runMode='monitor',dryRun=False,completedAt='2027-01-01T00:04:00Z',failureStage='login',
                        snapshots=[],results=[],error='MFL permit unavailable; request withheld (wait budget)')
        self.coverage={'incidents':{k:dict(key=k,league=k,mode='monitor',status='open',kickoff='2027-01-01T01:15:00Z') for k in ('ADL','FAFL')}}
        self.sent={'guardian-coverage:'+k:dict(coverage_key=k,group='guardian-gap:abc') for k in self.coverage['incidents']}
    def check(self):
        return covered_access_failure(self.run,self.jobs,self.audit,self.coverage,self.sent)
    def test_login(self):
        self.assertTrue(self.check())
        for changes in [dict(id='123-2-monitor'),dict(dryRun=True),dict(results=[{}]),dict(snapshots=[{}]),
                        dict(failureStage='write'),dict(lineupChanges=[{}]),dict(error='credentials rejected')]:
            old=self.audit
            self.audit=dict(old,**changes)
            self.assertFalse(self.check())
            self.audit=old
        self.jobs[0]['steps'].append(dict(name='Send private Guardian notifications',conclusion='failure'))
        self.assertFalse(self.check())
    def test_both_receipts_and_window(self):
        self.run['created_at']='2026-12-31T18:52:47Z'
        self.assertFalse(self.check())
        self.run['created_at']='2027-01-01T00:03:00Z'
        self.sent.pop('guardian-coverage:FAFL')
        self.assertFalse(self.check())
    def test_current_software_gate(self):
        self.audit=None
        self.jobs[0]['steps']=[dict(name='Verify Guardian software before live processing',conclusion='failure'),dict(name='Run npm run check',conclusion='skipped')]
        self.assertTrue(self.check())
        self.jobs[0]['steps'][1]['conclusion']='success'
        self.assertFalse(self.check())
