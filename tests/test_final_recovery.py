import sys
from pathlib import Path
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / 'scripts'))
import email_workflow_failures as m


class FinalRecovery(unittest.TestCase):
    def setUp(self):
        self.old = dict(id=1, workflow_id=22, head_branch='main', head_sha='a'*40,
                        event='dynamic', path='dynamic/pages/pages-build-deployment',
                        _account_report=True, display_title='pages build and deployment',
                        created_at='2026-12-01T05:00:00Z', updated_at='2026-12-01T05:08:00Z',
                        status='completed', conclusion='cancelled')
        self.new = dict(self.old, id=2, head_sha='b'*40, conclusion='success', html_url='receipt',
                        created_at='2026-12-01T05:01:00Z', updated_at='2026-12-01T05:07:00Z')
        self.job = dict(name='deploy', conclusion='success',
                        steps=[dict(name='Deploy to GitHub Pages', conclusion='success')])

    def test_overlapping_pages_requires_deployment_and_ancestry(self):
        for repo in m.REPOS:
            for status, expected in [('ahead', True), ('diverged', False)]:
                with patch.object(m, 'api', side_effect=[{'workflow_runs':[self.new]},
                        dict(status=status, behind_by=0)]), patch.object(m,'jobs',return_value=[self.job]):
                    self.assertEqual(bool(m.final_recovery_check(repo,self.old,[])),expected)

    def test_no_skipped_or_unrelated_green_runs(self):
        for change in [dict(head_branch='test'),dict(workflow_id=23),dict(path='other'),
                       dict(status='in_progress'),dict(created_at=self.old['created_at']),{}]:
            with patch.object(m,'api',return_value={'workflow_runs':[dict(self.new,**change)]}), \
                 patch.object(m,'jobs',return_value=[dict(self.job,steps=[])]):
                self.assertIsNone(m.final_recovery_check(m.DAILY_REPO,self.old,[]))
        with patch.object(m,'api',side_effect=RuntimeError()):
            self.assertIsNone(m.final_recovery_check(m.DAILY_REPO,self.old,[]))

    def test_late_retry_needs_exact_step(self):
        old = dict(self.old,path='.github/workflows/check_ext_rosters.yml',event='schedule',
                   display_title='Check EXT rosters',conclusion='failure')
        retry = dict(old,run_attempt=2,conclusion='success',html_url='receipt',updated_at='2026-12-01T05:09:00Z')
        def check(status):
            return [dict(name='compare',conclusion=status,steps=[dict(name='Run comparison',conclusion=status)])]
        for status in ('success','skipped'):
            with patch.object(m,'api',return_value={'workflow_runs':[retry]}), patch.object(m,'jobs',return_value=check(status)):
                self.assertEqual(bool(m.final_recovery_check(m.DAILY_REPO,old,check('failure'))),status=='success')

    def test_recovered_investigations_audit_only(self):
        for repo in [*m.REPOS,m.GUARDIAN]:
            notice=dict(repository=repo,investigation='validation-regression')
            with patch.object(m.mail,'deliver_once') as send:
                m.deliver_recovery_notices({'recovery_notices':{'x':notice}},False,[],audit_only=True)
                send.assert_not_called()
                self.assertIn('audit only',notice['suppressed_reason'])
