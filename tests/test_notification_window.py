import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / 'scripts'))
import email_workflow_failures as m


class NotificationWindow(unittest.TestCase):
    sample = dict(path='.github/workflows/fafl-inactivity-watch.yml', id=52214719144,
               display_title='FAFL Inactivity Watch', head_branch='main', event='workflow_dispatch',
               conclusion='failure', updated_at='2026-12-28T03:10:00Z', created_at='2026-12-28T03:09:30Z')
    failed = ['check: Check FAFL inactivity and deliver scoped notifications']
    ledger = dict(coverage=[], incidents={}, last_checked_at='2026-12-28T02:21:00Z', delivery_receipts={})

    def test_redirect_before_delivery(self):
        job = dict(id=1, name='check', conclusion='failure')
        log = 'in read_complete_lineups\nmfl_budget.CoordinationError: MFL requires HTTPS'
        with patch.object(m.subprocess,'run',return_value=m.argparse.Namespace(stdout=log)):
            _, diagnoses = m.failure_evidence(m.COMMISSIONER, self.sample, [job])
        self.assertEqual(diagnoses['check'], 'inactivity-source-read')

    def test_fafl_bounded_wait(self):
        def wait(minutes=21, ledger=None, cause='inactivity-source-read', failed=None, **changes):
            with patch.object(m,'watch_ledger',return_value=self.ledger if ledger is None else ledger):
                return m.watch_read_pending(m.COMMISSIONER, dict(self.sample, **changes), failed or self.failed,
                    {'check':cause}, m.gameday_time(self.sample['updated_at'])+m.timedelta(minutes=minutes))
        self.assertTrue(wait())
        self.assertTrue(wait(74))
        self.assertFalse(wait(75))
        self.assertFalse(wait(cause='unclassified'))
        self.assertFalse(wait(failed=self.failed+['check: delivery']))
        self.assertFalse(wait(display_title='FAFL Inactivity Watch - read-only'))
        self.assertFalse(wait(ledger={}))
        self.assertFalse(wait(ledger=dict(self.ledger, incidents={'x':dict(status='watch',notice={'status':'accepted'},deadline='2026-12-28T04:20:00Z')})))
        self.assertFalse(wait(ledger=dict(self.ledger, delivery_receipts={'x':dict(status='uncertain')})))

    def test_no_green_only_recovery_even_across_midnight(self):
        later=dict(self.sample, id=2, created_at='2026-12-28T05:09:00Z', updated_at='2026-12-28T05:10:00Z',
                   conclusion='success',status='completed')
        def job(status):
            return dict(id=4,name='check',conclusion=status,steps=[dict(name=self.failed[0][7:], conclusion=status)])
        with patch.object(m,'jobs',return_value=[job('success')]), patch('weekly_refresh_reliability.fetch_job_log') as log:
            log.return_value=''
            self.assertIsNone(m.verified_recovery(m.COMMISSIONER,self.sample,[job('failure')],[later]))
            old=dict(self.sample, created_at='2026-12-28T04:09:00Z',updated_at='2026-12-28T04:10:00Z')
            log.return_value='time {"mode":"live","franchises_checked":32,"coverage":[]}\nFAFL inactivity check completed; no roster, lineup, ownership or winnings changes were made'
            self.assertEqual(m.verified_recovery(m.COMMISSIONER,old,[job('failure')],[later]),later)
            log.return_value=''
            self.assertIsNone(m.verified_recovery(m.COMMISSIONER,old,[job('failure')],[later]))

    def test_both_leagues(self):
        for repo in (m.DAILY_REPO,m.FAFL_REPO):
            run=dict(self.sample,path='.github/workflows/refresh_matchup_editorial.yml',event='schedule')
            now=m.gameday_time(run['updated_at'])+m.timedelta(minutes=45)
            self.assertTrue(m.routine_investigation_pending(repo,run,['refresh: Refresh official Game of the Week and archived stakes'],now))
            self.assertFalse(m.routine_investigation_pending(repo,run,['guardian: Run npm run check'],now))

    def test_digest_keeps_every_receipt_and_separates_leagues_and_causes(self):
        state = dict(sent={}, checked={})
        batch = {}
        for i, (repo, cause) in enumerate([(m.DAILY_REPO,'a'), (m.DAILY_REPO,'a'),
                                            (m.DAILY_REPO,'b'), (m.FAFL_REPO,'a')]):
            batch[f'{repo}:{i}:1'] = dict(incident_key=repo+':editorial', failed_steps=['refresh: test'],
                                         cause_codes={'refresh':cause}, failed_at=f'2026-12-28T03:1{i}:00Z')
        with patch.object(m,'save'), patch.object(m.mail,'send_email') as send:
            m.routine_digest(state,batch,m.gameday_time('2026-12-28T14:00:00Z'),False,[])
            send.assert_called_once()
            self.assertEqual(send.call_args.args[1].count('https://github.com/'),3)
            self.assertEqual(set(state['sent']),set(batch))

    def test_lineup_safety_unchanged(self):
        run=dict(self.sample, path='.github/workflows/guardian.yml')
        now=m.gameday_time(run['updated_at'])+m.timedelta(minutes=10)
        self.assertFalse(m.notification_pending(m.GUARDIAN,run,now))
        self.assertFalse(m.watch_read_pending(m.GUARDIAN,run,self.failed,{'check':'inactivity-source-read'},now))
