from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import Mock

from failure_repair_policy import CORRECTION_FIXES, FAFL_REPO, consider_fafl_correction, diagnose

NOW = datetime(2026, 12, 10, 10, 10, tzinfo=timezone.utc)
DIGEST = 'a' * 64
PRE = dict(season=2026, league_id='22686', week=13, process='preliminary', status='success')
RUN = dict(id=1, path='.github/workflows/refresh.yml', head_branch='main',
           event='workflow_dispatch', status='completed', conclusion='failure',
           updated_at='2026-12-10T10:01:00Z',
           display_title=f'Official FAFL correction update · Week 13 · {DIGEST}')


class CorrectionRepairTests(TestCase):
    def setUp(self):
        self.state = {}
        self.receipt = {}
        self.verified = True
        self.active = False
        self.poll = Mock(return_value='requested')
        self.save = Mock()

    def read(self, repo, path):
        self.assertEqual(repo, FAFL_REPO)
        if not path:
            return {'private': False}
        if path == 'git/ref/heads/main':
            return {'object': {'sha': 'head'}}
        if path.startswith('contents/'):
            key = path.removeprefix('contents/').split('?')[0]
            return {'sha': CORRECTION_FIXES[key] if self.verified else 'different'}
        return {'workflow_runs': [{'status': 'in_progress'}] if self.active else []}

    def repair(self, cause='fafl-weekly-workflow-order', **run):
        return consider_fafl_correction(
            self.state, FAFL_REPO, {**RUN, **run}, ['refresh: Install dependencies and validate'],
            {'refresh': cause}, NOW, dry_run=False, read=self.read,
            document=lambda _, path: PRE if 'preliminary' in path else self.receipt,
            poll=self.poll, save=self.save)

    def test_first_failure_retries_once_and_waits_for_verified_receipt(self):
        self.assertEqual(self.repair(), 'pending')
        self.assertEqual(self.repair(id=2), 'pending')
        self.poll.assert_called_once_with(FAFL_REPO, 13)
        self.receipt = dict(PRE, process='corrections', run_id='3', bonus_mfl_verified=True,
                            payouts_verified=True, player_score_digest=DIGEST)
        self.assertIsNone(self.repair())
        self.assertEqual(next(iter(self.state['fafl_correction_repairs'].values()))['status'], 'verified')

    def test_open_incident_waits_for_fixed_main_and_idle_workflows(self):
        self.verified = False
        self.assertIsNone(self.repair('fafl-postseason-bye-validation'))
        self.verified = True
        self.active = True
        self.assertIsNone(self.repair('fafl-postseason-bye-validation'))
        self.poll.assert_not_called()
        self.active = False
        self.assertEqual(self.repair('fafl-postseason-bye-validation'), 'pending')
        self.poll.assert_called_once()

    def test_unknown_assertion_is_not_eligible(self):
        self.assertEqual(diagnose(['AssertionError: 0 != 1'])[0], 'validation-regression')
        self.assertEqual(diagnose(['FAIL: test_published_weeks_and_lineup_results',
                                   'AssertionError: 0 != 1'])[0], 'fafl-postseason-bye-validation')
        self.assertIsNone(self.repair('validation-regression'))
        self.poll.assert_not_called()
