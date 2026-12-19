from datetime import datetime, timezone, timedelta
import unittest,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from value_dispatch import eligible

class Budget(unittest.TestCase):
    def test_limits(self):
        now=datetime(2026,12,19,18,tzinfo=timezone.utc)
        bill=dict(plan='free',billedActionsUSD=0,nonstandardComputeUSD=0,checkedAt=now.isoformat(),
                  status='verified',month=now.strftime('%Y-%m'),includedMinutes=2000,
                  usedLinuxEquivalentMinutes=300,remainingLinuxEquivalentMinutes=1700)
        record=dict(billing=bill,discretionaryPaused=False,forecastVerified=False,
                    planProjection=dict(unmeasuredScheduledWorkflows=['initial-lineup.yml']),
                    runtimeStatus='available',projectedMonthEnd=550)
        blank=dict(total_count=0,workflow_runs=[])
        self.assertTrue(eligible(record,blank,now))
        mixed=dict(record,planProjection=dict(unmeasuredScheduledWorkflows=[
            'sync_chi_team_tools.yml','initial-lineup.yml']))
        self.assertTrue(eligible(mixed,blank,now.replace(day=19)))
        self.assertFalse(eligible(dict(mixed,projectedMonthEnd=900),blank,now.replace(day=19)))
        for delta in [dict(projectedMonthEnd=1100),dict(discretionaryPaused=True),
                      dict(planProjection=dict(unmeasuredScheduledWorkflows=['unknown'])),
                      dict(billing=dict(bill,checkedAt=(now-timedelta(hours=15)).isoformat()))]:
            self.assertFalse(eligible(dict(record,**delta),blank,now))
        start=now-timedelta(hours=2)
        run=dict(created_at=start.isoformat(),updated_at=(start+timedelta(minutes=90)).isoformat(),status='completed')
        for r in [run,dict(run,status='in_progress'),dict(run,created_at=now.isoformat())]:
            self.assertFalse(eligible(record,dict(total_count=1,workflow_runs=[r]),now))
