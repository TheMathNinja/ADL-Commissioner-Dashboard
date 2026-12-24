import base64, json, sys, unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import email_workflow_failures as m


class Rollover(unittest.TestCase):
    def test_only_missing_matchup(self):
        log = '''"status": "idle"
"message": "Outside the 90-minute monitoring window."
"status": "error"
"failureClass": "read_only_check"
"message": "Franchise 0005 is absent from weekly results"'''
        self.assertTrue(m.missing_matchup_only(log))
        self.assertTrue(m.missing_matchup_only(log.replace('Franchise 0005 is absent from weekly results','Postseason schedule pending for Week 15')))
        self.assertFalse(m.missing_matchup_only(log.replace('read_only_check','unknown')))
        self.assertFalse(m.missing_matchup_only(log.replace('Franchise 0005 is absent from weekly results','Access denied')))

    def test_requires_both_fresh_teams_and_no_dry_run(self):
        run=dict(updated_at='2026-12-15T05:09:02Z')
        later=dict(id=49470180223,display_title='Chicago Bears Lineup Guardian - public-backup-123',
                   created_at='2026-12-15T05:20:21Z',updated_at='2026-12-15T05:21:11Z',head_branch='main',
                   conclusion='success',path='.github/workflows/guardian.yml')
        audit=dict(id='49470180223-1-monitor',runMode='monitor',dryRun=False,
                   startedAt=later['created_at'],completedAt=later['updated_at'],
                   results=[dict(key=k,week=15,status='idle') for k in ('ADL','FAFL')],
                   snapshots=[dict(league=k,week=15,capturedAt='2026-12-15T05:20:33Z',players=[{}]) for k in ('ADL','FAFL')])
        def check():
            item=dict(content=base64.b64encode(json.dumps(audit).encode()))
            with patch.object(m,'api',return_value=item):
                return m.monitor_after_rollover(run,[later],m.gameday_time('2026-12-15T05:33:30Z'))
        self.assertEqual(check(),later)
        audit['dryRun']=True
        self.assertIsNone(check())
        audit['dryRun']=False
        audit['results'][0]['status']='pending'
        self.assertIsNone(check())
        audit['results'][0]['status']='ok'
        audit['snapshots'].pop()
        self.assertIsNone(check())

    def test_matching_week_and_delivered_notice_required(self):
        code=m.fingerprint(['Error: FAFL Week 15: no acquisition values matching the requested weekly projections after retry. Check private forecast publication; do not use stale values.'])
        req=dict(week=14,episode='a',status='attention',payload=dict(season=2026))
        state=dict(sent={})
        run=dict(created_at='2026-12-15T05:53:52Z')
        self.assertFalse(m.forecast_owns_values(req,state,run,code))
        state['sent']['chi-forecast:a']={'subject':'owner informed'}
        self.assertEqual(m.forecast_owns_values(req,state,run,code),'reported')
        self.assertFalse(m.forecast_owns_values(req,state,run,'unclassified'))
        self.assertFalse(m.forecast_owns_values(dict(req,week=13),state,run,code))

    def test_rollover_deadline_and_consumption_receipt(self):
        from datetime import datetime, timedelta, timezone
        now=datetime.now(timezone.utc)
        code=m.fingerprint(['Error: Guardian Week 16: previous projection week still published after retry.'])
        run=dict(created_at='2026-12-22T05:41:29Z',updated_at=(now-timedelta(minutes=20)).isoformat())
        req=dict(week=15,episode='a',status='pending',payload=dict(season=2026),
                 deadlineAt=(now+timedelta(minutes=5)).isoformat())
        def owner():
            return m.forecast_owns_values(req,dict(sent={}),run,code)
        self.assertEqual(owner(),'pending')
        req.update(deadlineAt=run['updated_at'])
        self.assertFalse(owner())
        req.update(status='verified',verifiedAt=now.isoformat(),reason='verified_forecast_and_values')
        self.assertFalse(owner())
        req.update(guardianValuesWeek=16)
        self.assertEqual(owner(),'verified')
        req.update(verifiedAt=run['updated_at'])
        self.assertFalse(owner())

    def test_reporter_shares_final_poll_until_completion_or_expiry(self):
        import forecast_request_monitor as monitor
        from datetime import datetime, timedelta, timezone
        now=datetime.now(timezone.utc)
        earlier=lambda minutes:(now-timedelta(minutes=minutes)).isoformat()
        run=dict(created_at=earlier(42),updated_at=earlier(40))
        code=m.fingerprint(['Error: Guardian Week 16: previous projection week still published after retry.'])
        req=dict(schemaVersion=1,signature='a'*64,week=15,episode='b'*64,status='pending',
                 payload=dict(season=now.year),requestedAt=earlier(109),lastCheckedAt=earlier(20),
                 nextPollAt=earlier(4),deadlineAt=earlier(4))
        def owner(r):
            return m.forecast_owns_values(r,dict(sent={}),run,code)
        with patch.object(monitor,'read',return_value=(req,{})), patch.object(monitor,'paused',return_value=False), patch.object(monitor,'persist'), patch.object(monitor,'dispatch'):
            claimed=monitor.review(None,now,False,self.fail)
        self.assertEqual(owner(claimed),'pending')
        self.assertFalse(owner(req))
        self.assertFalse(owner(dict(claimed,lastCheckedAt=now.isoformat())))
        self.assertFalse(owner(dict(claimed,deadlineAt=earlier(15),pollClaimedAt=earlier(11))))

class ReceiptOwnership(unittest.TestCase):
    def test_only_matching_week_and_step(self):
        req=dict(week=15,episode='a',status='attention',payload=dict(season=2026))
        run=dict(created_at='2026-12-24T11:50:09Z',head_branch='main',event='workflow_dispatch',
                 path='.github/workflows/cloud-values.yml')
        state=dict(sent={})
        code=m.fingerprint(['RuntimeError: CHI Week 16: forecast still active after receipt recheck'])
        failed=['sync: Check both league receipts']
        def owner(r=run,f=failed,c=code):
            return m.receipt_owner(req,state,r,f,{'sync':c})
        self.assertFalse(owner())
        state['sent']['chi-forecast:a']={'subject':'sent'}
        self.assertEqual(owner(),'reported')
        self.assertFalse(owner(dict(run,head_branch='other')))
        self.assertFalse(owner(f=failed+['sync: Reprice and verify both leagues']))
        self.assertFalse(owner(c='unclassified'))
        req['week']=14
        self.assertFalse(owner())
