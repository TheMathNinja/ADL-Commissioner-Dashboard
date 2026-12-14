from pathlib import Path
import sys, unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).parents[1]/'scripts'))
import email_workflow_failures as m

class AcquisitionEpisode(unittest.TestCase):
    def test_real_audit_pair(self):
        title = 'Private league audit - guardian - source 49210019943-1-guardian - inputs '+'b'*64
        run = dict(path='.github/workflows/league-audit.yml', display_title=title,
                   created_at='2026-12-14T04:07:35Z',updated_at='2026-12-14T04:09:12Z',head_branch='main')
        self.assertEqual(m.private_parent(run), ('49210019943',1,'guardian'))
        self.assertIsNone(m.private_parent(dict(run, display_title=title+'x')))
        code = '07be0535283acb12b73e0a8b995d926b5f0ff0274f0786bcdd458e6540231e16'
        step = 'Verify projection-based acquisition values without acquiring players'
        entry = dict(incident_key=m.GUARDIAN+':1:Chicago Bears Lineup Guardian Preflight',
                     failed_at='2026-12-14T04:05:06Z',failed_steps=['preflight: '+step],cause_codes={'preflight':code})
        state = {'sent':{m.GUARDIAN+':1:1':entry}}
        job = 'guardian-audit / preflight'
        failed = [job+': '+step]
        def remaining(c=code,history=(),steps=failed):
            return m.unreported_steps(state,m.GUARDIAN,run,history,steps,{job:c})[1]
        self.assertEqual(remaining(),[])
        self.assertEqual(remaining('unclassified'),failed)
        self.assertEqual(remaining('a'*64),failed)
        self.assertEqual(remaining(steps=failed+['other: failed']),['other: failed'])
        passed = dict(run,event='workflow_dispatch',created_at='2026-12-14T04:05:30Z',conclusion='success',updated_at='2026-12-14T04:06:00Z')
        with patch.object(m,'jobs',return_value=[dict(name=job,conclusion='success',steps=[dict(name=step,conclusion='success')])]):
            self.assertEqual(remaining(history=[passed]),failed)

    def test_parent_cannot_age_into_delivery_after_private_pass(self):
        import os
        from datetime import datetime, timezone
        class Clock(datetime):
            minute = 34
            @classmethod
            def now(cls, tz=None):
                return datetime(2026,12,14,19,cls.minute,45,tzinfo=timezone.utc)
        def runs(repo):
            if repo == m.COMMISSIONER:
                Clock.minute = 36
            private = repo == m.GUARDIAN
            return [dict(id=49371162377 if private else 49371108610, run_attempt=1,
                         path='.github/workflows/'+('league-audit.yml' if private else 'automation-preflight.yml'),
                         display_title='Private league audit - guardian - source 49371108610-1-guardian' if private else 'Example',
                         status='completed', conclusion='failure', event='workflow_dispatch' if private else 'push',
                         head_branch='main', created_at='2026-12-14T19:19:28Z',
                         updated_at='2026-12-14T19:21:23Z' if private else '2026-12-14T19:21:29Z')]
        state={'checked':{},'sent':{}}
        with patch.dict(os.environ, {'WEEKLY_REPORT_EMAIL_TO':m.OWNER,'GITHUB_REPOSITORY':m.COMMISSIONER,
                'PRIVATE_FAILURE_REPORTING_SINCE':'2026-01-01'},clear=True), patch.object(sys,'argv',['report']), \
             patch.object(m,'REPOS',[m.COMMISSIONER]), patch.object(m,'datetime',Clock), \
             patch.object(m,'runs',side_effect=runs), patch.object(m,'jobs',side_effect=AssertionError('premature parent')), \
             patch.object(m,'notification_pending',wraps=m.notification_pending) as pending, \
             patch.object(m.mail,'document',return_value=state), patch.object(m,'save'), patch.object(m.mail,'send_email') as send:
            m.main()
            self.assertEqual(pending.call_count,2)
            send.assert_not_called()
