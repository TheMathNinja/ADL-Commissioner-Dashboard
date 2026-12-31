import sys
import unittest
from unittest.mock import patch, MagicMock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / 'scripts'))
import email_workflow_failures as m


class ExtRecovery(unittest.TestCase):
    def setUp(self):
        self.old = dict(id=49467890652, workflow_id=123, run_attempt=1,
            path=m.GM_DASHBOARD_DEPLOY_PATH, event='workflow_dispatch', head_branch='main',
            display_title='Deploy GM Dashboard [reviewed snapshot]', _account_report=True,
            head_sha='a'*40, status='completed', conclusion='failure',
            created_at='2026-12-15T05:03:25Z', updated_at='2026-12-15T05:05:22Z')
        self.new = dict(self.old, id=49468099043, head_sha='b'*40, conclusion='success',
            created_at='2026-12-15T05:05:00Z', updated_at='2026-12-15T05:09:57Z')
        names = ['Check out repository','Verify EXT publication regression cases',
                 'Deploy reviewed dashboard snapshot','Rebuild and deploy confirmed EXT scores']
        def steps(*outcomes):
            return [dict(name=n,conclusion=s) for n,s in zip(names,outcomes)]
        self.failed = [dict(name='deploy',conclusion='failure',
                       steps=steps('success','failure','skipped','skipped'))]
        self.passed = dict(name='deploy',conclusion='success',started_at='2026-12-15T05:05:24Z',
                           steps=steps('success','success','success','skipped'))

    def test_queued_overlap(self):
        def verify(**changes):
            return m.verified_recovery(m.DAILY_REPO,self.old,self.failed,[dict(self.new,**changes)])
        with patch.object(m,'jobs',return_value=[self.passed]), patch.object(m,'api',
                return_value=dict(status='ahead',behind_by=0)) as compare, patch.object(
                m,'reviewed_ext_live',return_value=True) as live:
            self.assertEqual(verify()['id'],49468099043)
            self.assertIsNone(verify(display_title='Deploy GM Dashboard [EXT rebuild]'))
            self.assertIsNone(verify(head_branch='preview'))
            live.return_value=False
            self.assertIsNone(verify())
            live.return_value=True
            compare.return_value=dict(status='diverged',behind_by=1)
            self.assertIsNone(verify())
            self.passed['steps'][2]['conclusion']='skipped'
            self.assertIsNone(verify(head_sha=self.old['head_sha']))
            self.passed['steps'][2]['conclusion']='success'
            self.passed['started_at']=self.new['created_at']
            self.assertIsNone(verify(head_sha=self.old['head_sha']))

    def test_deadline_and_failed_writer(self):
        end=m.gameday_time(self.old['updated_at'])
        def wait(minutes):
            return m.gm_dashboard_cancellation_disposition(m.DAILY_REPO,self.old,self.failed,
                                                          end+m.timedelta(minutes=minutes))
        self.assertEqual(wait(29),'pending')
        self.assertEqual(wait(30),'retry_deadline')
        self.failed[0]['steps'][2]['conclusion']='failure'
        self.assertIsNone(wait(1))

    def test_pages_requires_calculator_and_both_conferences(self):
        base = 'https://themathninja.github.io/ADL-GM-Dashboard/'
        html = b'<body data-tool="ext"><h1>EXT Calculator</h1><script src="calculator.js?v=1"><script src="../team-tools/tools.js">'
        board = dict(extDisplay='bank', quotes=[
            dict(conference=c, id=c, prices=[1]) for c in ('AFC', 'NFC')])

        def check(page=html, data=board, redirect=False):
            def get(url, timeout):
                r = MagicMock()
                r.__enter__.return_value = r
                r.status = 200
                r.geturl.return_value = base if redirect else url
                r.read.return_value = {base+'ext/': page,
                    base+'team-tools/board.json': m.json.dumps(data).encode()}[url]
                return r
            with patch.object(m.urllib.request, 'urlopen', side_effect=get):
                return m.reviewed_ext_live()
        self.assertTrue(check())
        self.assertFalse(check(redirect=True))
        self.assertFalse(check(page=b'<h1>EXT Calculator</h1>'))
        self.assertFalse(check(data=dict(board, quotes=board['quotes'][:1])))
        self.assertFalse(check(data=dict(board, extDisplay='')))
        self.assertFalse(check(data=None))
