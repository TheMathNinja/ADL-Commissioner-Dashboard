import io
import os
import sys
import unittest
import urllib.request as http
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import mfl_budget as m


class PublicPacing(unittest.TestCase):
    url = 'https://api.myfantasyleague.com/2026/export?TYPE=liveScoring&JSON=1&L=60206&DETAILS=1&W=16&_=1'

    def setUp(self):
        self.t = 0
        self.starts = []
        self.b = m.Budget(clock=lambda:self.t, sleep=self.wait)
        self.addCleanup(self.b.db.close)
        for ctx in (patch.dict(os.environ,MFL_ACTIONS_TOKEN='x'*32,GITHUB_WORKFLOW='Live Bonus Game Watch'),
                    patch.object(m,'_remote',return_value=True),
                    patch.object(m,'_control',side_effect=AssertionError('unexpected Cloudflare call')),
                    patch.object(http.HTTPSHandler,'https_open',side_effect=self.send)):
            ctx.start()
            self.addCleanup(ctx.stop)

    def wait(self, delay):
        self.t += delay

    def send(self, req):
        self.starts.append(self.t)
        r=io.BytesIO(b'{}')
        r.code=r.status=200
        r.headers={}
        r.info=lambda:r.headers
        r.msg='ok'
        return r

    def test_two_leagues_fresh_reads_and_local_spacing(self):
        for league in ('60206','22686')*4:
            self.b.open(http.urlopen,self.url.replace('60206',league)).close()
        self.assertEqual(self.starts,list(range(8)))
        for league in ('60206','22686')*26:
            self.b.open(http.urlopen,self.url.replace('60206',league)).close()
        self.assertEqual(self.starts,list(range(60)))

    def test_fallback_host_bound_to_league(self):
        for league,host in [('60206','www46'),('22686','www43')]:
            self.b.open(http.urlopen,self.url.replace('60206',league).replace('api.',host+'.')).close()
        self.assertEqual(self.starts,[0,1])

    def test_public_directory_keeps_only_original_expiry(self):
        url='https://api.myfantasyleague.com/2026/export?TYPE=players&JSON=1&L='
        raw=m._ReferenceBytes(b'{"players":{"player":[{"id":"1"}]}}')
        raw.expires=10
        with patch.object(m,'_control',return_value=raw) as read:
            for league in ('60206','22686')*2:
                self.assertEqual(self.b.open(http.urlopen,url+league).read(),raw)
            self.assertEqual(read.call_count,2)
            self.t=10
            self.b.open(http.urlopen,url+'60206')
            self.b.open(http.urlopen,url+'60206')
            self.assertEqual(read.call_count,4)

    def test_private_and_unrecognized_stay_shared(self):
        for req in [http.Request(self.url,data=b'post'),http.Request(self.url,headers={'Cookie':'private'}),
                    http.Request(self.url,headers={'Authorization':'private'}), self.url+'&APIKEY=secret',
                    self.url+'&W=4', self.url.replace('liveScoring','submitLineup'),
                    self.url.replace('api.','www43.'),self.url.replace('60206','99999')]:
            with patch.object(m,'_grant',side_effect=m.CoordinationError('shared')) as grant:
                with self.assertRaises(m.CoordinationError):
                    self.b.open(http.urlopen,req)
                grant.assert_called_once()
        self.assertFalse(self.starts)

    def test_throttle_never_replays_or_escapes_via_burst(self):
        with patch.object(http.HTTPSHandler,'https_open',side_effect=m.urllib.error.HTTPError(
                self.url,429,'busy',{'Retry-After':'90'},None)) as send:
            with self.assertRaises(m.urllib.error.HTTPError):
                self.b.open(http.urlopen,self.url)
            with self.assertRaises(RuntimeError):
                self.b.open(http.urlopen,self.url)
            send.assert_called_once()

    def test_redirect_is_separately_guarded(self):
        from email.message import Message
        r=self.send(None)
        r.status=r.code=302
        r.headers=Message()
        r.headers['Location']=self.url+'&_=2'
        with patch.object(http.HTTPSHandler,'https_open',return_value=r),patch.object(m,'_grant',side_effect=m.CoordinationError('shared')) as grant:
            with self.assertRaises(m.CoordinationError):
                self.b.open(http.urlopen,self.url)
            grant.assert_called_once()

    def test_missing_secret_and_insecure_urls(self):
        with patch.dict(os.environ,MFL_ACTIONS_TOKEN=''):
            with self.assertRaises(m.CoordinationError):
                self.b.open(http.urlopen,self.url)
        with self.assertRaises(m.CoordinationError):
            self.b.open(http.urlopen,self.url.replace('https:', 'http:'))
        self.assertFalse(self.starts)

    @patch.dict(os.environ,GITHUB_WORKFLOW="Background refresh")
    def test_game_and_quiet_windows(self):
        with patch.object(m,'_kickoffs',return_value=(10,50000,100000)):
            self.assertEqual(m._read_spacing(40000),1)
            self.assertEqual(m._read_spacing(46400),1.5)
            self.assertEqual(m._read_spacing(66199),1.5)
            self.assertEqual(m._read_spacing(66200),1)
        with patch.object(m,'_kickoffs',return_value=()):
            self.assertEqual(m._read_spacing(40000),1.5)

    def test_sparse_job_and_rolling_boundary(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            a,b=[m.Budget(d+'/clock',clock=lambda:self.t,sleep=self.wait) for _ in range(2)]
            try:
                for client in (a,b)*4:
                    self.assertTrue(client.reserve_public())
                self.assertTrue(a.reserve_public())
                self.assertEqual(self.t,8)
                self.t=60
                self.assertTrue(b.reserve_public())
                self.assertEqual(self.t,60)
            finally:
                a.db.close()
                b.db.close()

    def test_scheduled_optional_work_preserves_quota_gate(self):
        with patch.dict(os.environ,GITHUB_EVENT_NAME='schedule',GITHUB_WORKFLOW='Refresh matchup editorial selection'), patch.object(m,'_grant',side_effect=m.CoordinationError('held')) as grant:
            with self.assertRaises(m.CoordinationError):
                self.b.open(http.urlopen,self.url)
            grant.assert_called_once()
        self.assertFalse(self.starts)


class PermitOutage(unittest.TestCase):

    def test_transient_permit_only(self):
        import urllib.error as errors
        for code, expected in [(502,2),(503,2),(504,2),(403,1),(401,1),(429,1),(503,1)]:
            denial=errors.HTTPError("https://example.invalid",code,"fixture",{"Retry-After":"30"} if code==503 and expected==1 else {},io.BytesIO(b'{}'))
            with patch.dict(os.environ,MFL_ACTIONS_TOKEN="x"*32,GITHUB_EVENT_NAME='schedule',GITHUB_WORKFLOW='Check EXT rosters'), \
                 patch.object(m,'_poll_after',0), patch.object(m.time,'sleep'), \
                 patch.object(http,'build_opener') as opener:
                reply=opener.return_value.open.return_value
                reply.status=200
                reply.read.return_value=b'{"token":"0123456789abcdef"}'
                opener.return_value.open.side_effect=[denial,reply]
                if expected==1:
                    with self.assertRaises(m.CoordinationError):
                        m._grant()
                else:
                    self.assertEqual(m._grant(),'0123456789abcdef')
                self.assertEqual(opener.return_value.open.call_count,expected)
