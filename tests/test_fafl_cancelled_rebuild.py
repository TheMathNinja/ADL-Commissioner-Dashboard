import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import email_workflow_failures as reporter


class CancelledRebuild(unittest.TestCase):
    def test_requires_descendant_rebuild_and_post_save_pages_deploy(self):
        repo = reporter.fafl_repair.REPO
        original = dict(id=1, path=reporter.fafl_repair.PATH, head_branch='main',
                        event='push', status='completed', conclusion='cancelled',
                        head_sha='a'*40, created_at='2026-11-30T05:27:00Z')
        replacement = dict(original, id=2, conclusion='success', head_sha='b'*40,
                           created_at='2026-11-30T05:32:00Z')
        pages = dict(replacement, id=3, path='dynamic/pages/pages-build-deployment',
                     head_sha='c'*40, created_at='2026-11-30T05:40:00Z')
        build = dict(name='rebuild', conclusion='success', steps=[
            dict(name=name, conclusion='success', completed_at='2026-11-30T05:39:00Z')
            for name in reporter.fafl_repair.STEPS])
        deploy = dict(name='deploy', conclusion='success', steps=[
            dict(name='Deploy to GitHub Pages', conclusion='success')])
        self.assertTrue(reporter.fafl_unstarted_rebuild(repo, original, []))
        self.assertFalse(reporter.fafl_unstarted_rebuild(repo, original, [build]))
        with patch.object(reporter, 'api', return_value={'status': 'ahead', 'behind_by': 0}), \
                patch.object(reporter, 'jobs', side_effect=lambda _, run: [build if run['id'] == 2 else deploy]):
            verify = reporter.fafl_cancelled_rebuild_replacement
            self.assertIsNone(verify(repo, original, [replacement]))
            self.assertIsNone(verify(repo, original, [replacement, dict(pages, created_at=replacement['created_at'])]))
            self.assertEqual(verify(repo, original, [replacement, pages]), pages)
            self.assertIsNone(verify(repo, original, [replacement, dict(pages, conclusion='failure')]))
