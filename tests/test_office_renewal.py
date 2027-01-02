import ast
from pathlib import Path
import re
import sys
import textwrap
import unittest
from unittest.mock import Mock, patch, call

sys.path.insert(0, str(Path(__file__).parents[1] / 'scripts'))
import email_workflow_failures as m


class Renewal(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).parents[1] / '.github/workflows/league-office-mfl-renewal.yml'
        source = textwrap.dedent(path.read_text().split("<<'PY'\n")[1].split('\n          PY')[0])
        tree = ast.parse(source)
        tree.body = [n for n in tree.body if isinstance(n, ast.FunctionDef)]
        self.env = dict(re=re, time=Mock(), jar=Mock())
        exec(compile(tree, str(path), 'exec'), self.env)

    def test_only_retry_a_withheld_first_login_hop(self):
        from io import BytesIO
        from mfl_budget import CoordinationError
        import urllib.request
        denied = CoordinationError('MFL coordinator unavailable; request withheld')
        request = Mock(side_effect=[denied, BytesIO(b'ok')])
        self.env.update(urllib=urllib, opener=Mock(), guarded_open=request, CoordinationError=CoordinationError)
        login = lambda: self.env['fetch']('https://example.org/login', data=b'test')
        self.assertEqual(login(), b'ok')
        self.env['time'].sleep.assert_called_once_with(65)
        def redirect(fn, req, **kwargs):
            req.redirect_dict = {'https://example.org/next':1}
            raise denied
        for cause, count in [(denied,2),(redirect,1),(TimeoutError(),1),(CoordinationError('secret missing'),1)]:
            request.reset_mock()
            request.side_effect = cause
            with self.assertRaises((CoordinationError, TimeoutError)):
                login()
            self.assertEqual(request.call_count,count)
        request.reset_mock()
        request.side_effect = denied
        with self.assertRaises(CoordinationError):
            self.env['fetch']('https://example.org/mode', 'session')
        request.assert_called_once()

    def test_header(self):
        build = self.env['commissioner_header']
        self.assertEqual(build('MFL_IS_COMMISH=1; MFL_IS_COMMISH=1; other=X', 'abc'),
                         'MFL_IS_COMMISH=1; MFL_USER_ID=abc')
        for header in ('MFL_USER_ID=a', 'MFL_IS_COMMISH=1; MFL_IS_COMMISH=0', 'MFL_IS_COMMISH='):
            with self.assertRaises(RuntimeError):
                build(header, 'abc')
        with self.assertRaises(RuntimeError):
            build('MFL_IS_COMMISH=1', 'a;b')

    def test_retry(self):
        error = RuntimeError('MFL did not issue a complete commissioner cookie header')
        self.env['run'] = Mock(side_effect=[error, error, True])
        self.assertTrue(self.env['renew']())
        self.assertEqual(self.env['time'].sleep.call_args_list, [call(10), call(45)])
        self.assertEqual(self.env['jar'].clear.call_count, 2)
        self.env['run'] = Mock(side_effect=RuntimeError('League Office did not acknowledge a renewed session'))
        with self.assertRaises(RuntimeError):
            self.env['renew']()
        self.assertEqual(self.env['run'].call_count, 1)

    def test_blocked_mode_redirect_requires_https_readback(self):
        from mfl_budget import CoordinationError
        fetch = Mock(side_effect=CoordinationError('MFL requires HTTPS'))
        read = Mock(return_value='form')
        self.env.update(CoordinationError=CoordinationError, fetch=fetch,
            latest_cookie=lambda: 'fresh', read_form=read, verify=lambda page: page=='form',
            retry_later=Mock(side_effect=SystemExit), temporary_transport=lambda _: False)
        mode=self.env['confirm_mode']
        self.assertEqual(mode('mode','old'),'fresh')
        fetch.assert_called_once_with('mode','old')
        read.assert_called_once_with('MFL_USER_ID=fresh')
        read.return_value='login'
        with self.assertRaises(SystemExit): mode('mode','old')
        fetch.side_effect=CoordinationError('permit denied')
        with self.assertRaises(CoordinationError): mode('mode','old')
        self.assertEqual(read.call_count,2)

    def test_receipt(self):
        old = dict(id=1, path='.github/workflows/league-office-mfl-renewal.yml', head_branch='main',
                   display_title='Renew hosted ADL session', conclusion='failure', updated_at='01')
        new = dict(old, id=2, conclusion='success', status='completed', updated_at='03')
        def job(status, start='02'):
            return [dict(name='verify', conclusion='success', steps=[dict(
                name='Verify and publish commissioner session', conclusion=status, started_at=start)])]
        def check(run):
            return m.verified_recovery(m.COMMISSIONER, old, job('failure'), [run])
        with patch.object(m, 'jobs', return_value=job('success')):
            self.assertEqual(check(new), new)
            self.assertIsNone(check(dict(new, display_title='Verify ADL access only')))
        for evidence in [job('skipped'), job('success', '00'), []]:
            with patch.object(m, 'jobs', return_value=evidence):
                self.assertIsNone(check(new))

    def test_backstop(self):
        import subprocess
        import tempfile
        import yaml
        path = Path(__file__).parents[1] / '.github/workflows/league-office-mfl-renewal.yml'
        script = next(step['run'] for step in yaml.safe_load(path.read_text())['jobs']['verify']['steps'] if step.get('name') == 'Check recent publication')
        mock = """
GITHUB_REPOSITORY=test
gh() {
  case "$2" in
    *status=failure*) if [[ "$1" == api && "$scheduled" == yes ]]; then echo "1 $(date -u -d '4 minutes ago' +%FT%TZ)"; fi ;;
    */1/jobs) echo "$marker" ;;
    *status=success*) echo 2 ;;
    */2/jobs) date -u -d "$age minutes ago" +%FT%TZ ;;
    *) exit 7 ;;
  esac
}
"""
        for scheduled, marker, age, fresh in [('yes','ok',30,False), ('yes','ok',1,True),
                                              ('yes','',30,True), ('no','ok',30,True)]:
            with tempfile.NamedTemporaryFile() as result:
                subprocess.run(['bash', '-ec', mock + script], check=True, env=dict(
                    GITHUB_OUTPUT=result.name, scheduled=scheduled, marker=marker, age=str(age)))
                self.assertEqual(result.read().strip() == b'fresh=true', fresh)

    def test_cancelled_backstop_requires_verified_freshness_or_publication(self):
        old = dict(id=50976237753, workflow_id=452538174, head_branch='main',
                   path='.github/workflows/league-office-mfl-renewal.yml', event='workflow_run',
                   display_title='Renew hosted ADL session', conclusion='cancelled',
                   updated_at='2026-12-22T04:55:16Z')
        later = dict(old, id=50976610969, status='completed', conclusion='success',
                     updated_at='2026-12-22T04:58:12Z')
        recent = dict(name='Check recent publication', conclusion='success', started_at='2026-12-22T04:58:00Z')
        publish = dict(name='Verify and publish commissioner session', conclusion='skipped')
        def check(run=old, original=None, candidate=later):
            return m.verified_recovery(m.COMMISSIONER, run, original or [], [candidate])
        steps = [recent, publish]
        with patch.object(m, 'jobs', return_value=[dict(name='verify', conclusion='success', steps=steps)]):
            self.assertEqual(check(), later)
            self.assertIsNone(check(dict(old, event='schedule')))
            self.assertIsNone(check(dict(old, event='workflow_dispatch')))
            self.assertIsNone(check(original=[dict(name='verify')]))
            self.assertIsNone(check(candidate=dict(later, event='workflow_dispatch')))
            self.assertIsNone(check(dict(old, conclusion='failure'), [dict(name='verify',
                steps=[dict(publish, conclusion='failure')])]))
            recent['started_at'] = old['updated_at']
            self.assertIsNone(check())
            steps.pop(0)
            self.assertIsNone(check())
        state = {'recovery_notices_since': '2026-12-20T00:00:00Z'}
        m.remember_recovery(state, m.COMMISSIONER, old, later, ['cancelled'])
        self.assertEqual(len(state), 1)

    def test_read_transport_recovery(self):
        import socket, urllib.error, urllib.request, ssl
        opener=Mock()
        self.env.update(urllib=urllib, opener=opener, guarded_open=lambda fn,*a,**kw: fn(*a,**kw), lineup='https://example.org/form', retry_later=Mock(side_effect=SystemExit))
        transient=urllib.error.URLError(socket.gaierror(socket.EAI_AGAIN,'temporary'))
        from io import BytesIO
        opener.open.side_effect=[transient,ConnectionRefusedError(),BytesIO(b'form')]
        self.assertEqual(self.env['read_form']('test'),'form')
        self.assertEqual(opener.open.call_count,3)
        opener.open.side_effect=transient
        with self.assertRaises(SystemExit):
            self.env['read_form']('test')
        self.env['retry_later'].assert_called_once()
        for error in [urllib.error.HTTPError('url',403,'denied',{},None),
                      urllib.error.HTTPError('url',503,'busy',{'Retry-After':'600'},None),
                      urllib.error.URLError(ssl.SSLCertVerificationError())]:
            opener.reset_mock()
            opener.open.side_effect=error
            with self.assertRaises(urllib.error.URLError):
                self.env['read_form']('test')
            opener.open.assert_called_once()

    def test_wait_only_for_marked_scheduled_failure(self):
        from datetime import datetime,timezone,timedelta
        now=datetime.now(timezone.utc)
        run=dict(event='schedule',head_branch='main',conclusion='failure',
                 path='.github/workflows/league-office-mfl-renewal.yml',display_title='Renew hosted ADL session',
                 updated_at=now.isoformat())
        jobs=[dict(name='verify',steps=[dict(name='Allow one clean cookie recovery',conclusion='success')])]
        self.assertTrue(m.office_recovery_pending(m.COMMISSIONER,run,jobs,now+timedelta(minutes=19)))
        self.assertFalse(m.office_recovery_pending(m.COMMISSIONER,run,jobs,now+timedelta(minutes=30)))
        self.assertFalse(m.office_recovery_pending(m.COMMISSIONER,run,[],now))
        self.assertFalse(m.office_recovery_pending(m.COMMISSIONER,dict(run,event='workflow_run'),jobs,now))
