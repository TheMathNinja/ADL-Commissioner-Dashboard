import sys, unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).parents[1] / 'scripts'))
import email_workflow_failures as m


class DashboardPermit(unittest.TestCase):
    def test_christmas_push(self):
        run = dict(id=51694369099, event='push', head_branch='main', head_sha='a'*40,
                   path='.github/workflows/update_dashboard.yml', conclusion='failure',
                   created_at='2026-12-25T00:30:35Z', workflow_id=123)
        later = dict(run, id=51695028159, conclusion='success', head_sha='b'*40,
                     created_at='2026-12-25T00:40:00Z')
        step = 'Check commissioner salary-adjustment entries'
        steps = ['Check out repository', 'Run SalAdjCurator script', step, 'Build dashboard site',
                 'Commit generated files']
        done = [dict(name='build-dashboard', conclusion='success',
                     steps=[dict(name=n, conclusion='success') for n in steps])]
        errors = ['Error: MFL permit unavailable; request withheld'] * 2
        receipts = ['Wrote SalAdj reconciliation report: data/saladj_reconciliation.csv',
                    'Wrote commissioner error report: data/commissioner_error_checker.csv',
                    '   8ebd748..79eb9d7  HEAD -> main']
        def check():
            with patch.object(m, 'dashboard_log_lines', side_effect=[errors, receipts]), \
                 patch.object(m, 'jobs', return_value=done), \
                 patch.object(m, 'api', return_value={'status':'ahead', 'behind_by':0}):
                return m.dashboard_permit_recovered(m.COMMISSIONER, run, ['build-dashboard: '+step], later)
        self.assertTrue(check())
        run['event'] = 'workflow_dispatch'
        self.assertFalse(check())
        run['event'] = 'push'
        errors.append('Error: other')
        self.assertFalse(check())
        errors.pop()
        receipts.pop()
        self.assertFalse(check())
