import copy
import io
import sys
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import Mock, patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import chi_sync_request_monitor as monitor
from email_workflow_failures import notification_episode
import email_workflow_failures as reporter


class Requests(unittest.TestCase):
    def test_site_read_retries_transient_error_but_mutation_and_auth_do_not(self):
        from urllib.error import HTTPError
        unavailable = HTTPError(monitor.URL, 503, 'Unavailable', {}, None)
        denied = HTTPError(monitor.URL, 403, 'Forbidden', {}, None)
        with patch.dict(monitor.os.environ, {'CHI_SITE_SERVICE_TOKEN': 'fixture'}), \
                patch.object(monitor.time, 'sleep'), patch.object(monitor, 'urlopen') as read:
            read.side_effect = [unavailable, io.BytesIO(b'{"current":null}')]
            self.assertEqual(monitor.exchange(), {'current': None})
            self.assertEqual(read.call_args.args[0].get_header('User-agent'), 'League-incident-reporter/1.0')
            self.assertEqual(read.call_count, 2)
            for body, error in (({'action': 'claim'}, unavailable), (None, denied)):
                read.reset_mock()
                read.side_effect = error
                with self.assertRaises(HTTPError):
                    monitor.exchange(body)
                read.assert_called_once()

    def setUp(self):
        policy = patch.object(monitor, 'paused', return_value=False)
        policy.start()
        self.addCleanup(policy.stop)
        self.now = datetime(2026, 11, 16, 15, tzinfo=timezone.utc)
        self.current = dict(id='12345678-1234-4234-8234-123456789abc', episode='12345678-1234-4234-8234-123456789abc',
                            status='queued', requestedAt=self.now.isoformat())
        self.writes = []
        def site(body=None):
            if body:
                self.writes.append(body)
                if body['action'] == 'claim' and self.current['status'] == 'queued':
                    self.current.update(status='claimed', claimId=body['claimId'])
            return {'current': copy.deepcopy(self.current)}
        self.site = site
        self.launch, self.report = Mock(), Mock()
        self.api = Mock(return_value={'workflow_runs': []})

    def review(self, dry=False):
        return monitor.review(self.api, self.now, dry, self.report, self.site, self.launch)

    def test_claim_precedes_one_dispatch_and_repeated_poll_does_not_resend(self):
        self.review(); self.review()
        self.launch.assert_called_once_with(self.current['id'])
        self.assertEqual([x['action'] for x in self.writes], ['claim', 'dispatched'])

    def test_never_started_check_is_reported_after_deadline_without_a_job(self):
        self.current.update(status='claimed', requestedAt=(self.now-timedelta(minutes=26)).isoformat())
        self.review()
        self.report.assert_called_once()
        self.launch.assert_not_called()
        self.assertEqual(self.writes[-1]['outcome'], 'failure')

    def test_ambiguous_dispatch_is_not_retried(self):
        self.launch.side_effect = OSError('uncertain')
        with self.assertRaises(OSError): self.review()
        self.review()
        self.assertEqual(self.launch.call_count, 1)

    def test_failed_worker_is_owned_by_existing_failure_reporter(self):
        self.current['status'] = 'dispatched'
        self.api.return_value = {'workflow_runs': [{'display_title': 'Sync private CHI Team Tools trades - request '+self.current['id'],
                                                  'status': 'completed', 'conclusion': 'failure'}]}
        self.review()
        self.report.assert_not_called()
        self.assertEqual(self.writes[-1]['outcome'], 'failure')

    def test_accepted_background_request_survives_late_runner(self):
        self.current.update(status='dispatched',reason='open',
                            requestedAt=(self.now-timedelta(minutes=27)).isoformat())
        self.review()
        self.assertEqual(self.writes, [])
        self.report.assert_not_called()
        self.launch.assert_not_called()
        self.current.update(status='completed')
        self.now += timedelta(minutes=22)
        self.review()
        self.report.assert_not_called()

    def test_manual_and_unaccepted_requests_keep_deadline(self):
        for status, reason in [('claimed','open'), ('queued','open'), ('dispatched','manual')]:
            self.current.update(status=status,reason=reason,
                                requestedAt=(self.now-timedelta(minutes=25)).isoformat())
            self.review()
            self.report.assert_called_once()
            self.report.reset_mock()
            self.launch.assert_not_called()

    def test_still_unverified_after_grace_alerts_without_replay(self):
        self.current.update(status='dispatched',reason='open',
                            requestedAt=(self.now-timedelta(hours=1)).isoformat())
        self.review()
        self.report.assert_called_once()
        self.launch.assert_not_called()

    def test_late_receipt_or_replacement_wins_before_failure(self):
        self.current.update(status='dispatched',reason='open',
                            requestedAt=(self.now-timedelta(hours=1)).isoformat())
        for change in [dict(status='completed'),dict(id='different')]:
            site = Mock(side_effect=[{'current':dict(self.current)},
                                     {'current':dict(self.current,**change)}])
            monitor.review(self.api,self.now,False,self.report,site,self.launch)
            self.report.assert_not_called()
            self.assertEqual(site.call_count,2)

    def test_success_without_receipt_is_not_recovery(self):
        self.current.update(status='dispatched',reason='open',
                            requestedAt=(self.now-timedelta(minutes=27)).isoformat())
        self.api.return_value = {'workflow_runs':[dict(status='completed',conclusion='success',
            display_title='Sync private CHI Team Tools trades - request '+self.current['id'])]}
        self.review()
        self.report.assert_called_once()
        self.assertEqual(self.writes, [])

    def test_dry_run_never_claims_or_launches(self):
        self.review(True)
        self.assertEqual(self.writes, [])
        self.launch.assert_not_called()

    def test_deliberately_deferred_queue_is_not_a_missed_worker(self):
        self.current['requestedAt'] = (self.now - timedelta(hours=1)).isoformat()
        with patch.object(monitor, 'paused', return_value=True):
            self.review()
        self.launch.assert_not_called()
        self.report.assert_not_called()
        self.assertEqual(self.current['status'], 'queued')
        self.assertEqual(self.writes, [])

    def test_conservation_still_reports_worker_that_was_claimed_but_never_started(self):
        self.current.update(status='claimed', requestedAt=(self.now-timedelta(minutes=26)).isoformat())
        with patch.object(monitor, 'paused', return_value=True):
            self.review()
        self.report.assert_called_once()
        self.launch.assert_not_called()

    def test_explicit_manual_request_bypasses_hold_without_automatic_unpause(self):
        self.current['reason'] = 'manual'
        with patch.object(monitor, 'paused', return_value=True):
            self.review()
        self.launch.assert_called_once_with(self.current['id'], owner_requested=True)
        self.assertEqual([row['action'] for row in self.writes], ['claim', 'dispatched'])

    def test_request_nonce_does_not_create_new_worker_outage_email(self):
        base='private:1:Sync private CHI Team Tools trades'
        self.assertEqual(notification_episode(base+' - request '+self.current['id'], '2026-11-16'),
                         notification_episode(base+' - request 22222222-2222-4222-8222-222222222222', '2026-11-17'))

    def test_later_verified_sync_recovers_prior_request_across_midnight(self):
        old = dict(id=1, workflow_id=1, _private_report=True, path='.github/workflows/sync_chi_team_tools.yml',
                   display_title='Sync private CHI Team Tools trades - request old', head_branch='main',
                   event='workflow_dispatch', status='completed', conclusion='failure',
                   created_at='2026-11-16T23:40:00Z', updated_at='2026-11-16T23:41:00Z')
        later = dict(old, id=2, display_title='Sync private CHI Team Tools trades - request new',
                     conclusion='success', created_at='2026-11-17T12:00:00Z', updated_at='2026-11-17T12:01:00Z')
        failed = [{'name':'sync','conclusion':'failure','steps':[
            {'name':'Read MFL and update private CHI dashboard','conclusion':'failure'},
            {'name':'Update private Trade Analyzer team model when source inputs change','conclusion':'skipped'}]}]
        passed = [{'name':'sync','conclusion':'success','steps':[
            {'name':'Read MFL and update private CHI dashboard','conclusion':'success'},
            {'name':'Record private sync completion','conclusion':'success'},
            {'name':'Update private Trade Analyzer team model when source inputs change','conclusion':'skipped'}]}]
        with patch.object(reporter, 'jobs', return_value=passed):
            self.assertEqual(reporter.verified_recovery(reporter.GUARDIAN, old, failed, [later]), later)
        later['conclusion']='failure'
        self.assertIsNone(reporter.verified_recovery(reporter.GUARDIAN, old, failed, [later]))


if __name__ == '__main__': unittest.main()
