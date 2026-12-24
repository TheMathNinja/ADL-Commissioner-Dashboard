import io, json, pathlib, sys, tempfile, unittest, urllib.request
from unittest.mock import patch
from urllib.error import HTTPError
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/"scripts"))
from mfl_budget import Budget

class TestMflBudget(unittest.TestCase):
    def setUp(self):
        self.clock=0
        def sleep(delay):
            self.clock+=delay
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.budgets=[Budget(self.temp.name+"/db",lambda:self.clock,sleep) for _ in range(2)]
        for b in self.budgets:self.addCleanup(b.db.close)
        self.url="https://api.myfantasyleague.com/2026/export?TYPE=players&JSON=1"

    def test_shared(self):
        a,b=self.budgets
        a.reserve()
        b.reserve()
        self.assertEqual(self.clock,1)
        a.feedback(429,"12")
        b.reserve()
        self.assertEqual(self.clock,13)
        a.feedback(429,"Thu, 01 Jan 1970 00:00:33 GMT")
        b.reserve()
        self.assertEqual(self.clock,33)
        for _ in range(30): b.feedback(200)
        self.assertEqual(a.db.execute("select gap from pace").fetchone()[0],1)
        a.feedback(429,"120")
        with self.assertRaises(RuntimeError):b.reserve()

    def test_only_directory(self):
        def result(*args,**kwargs):
            r=io.BytesIO(b'{"players":{"player":[{"id":"1"}]}}')
            r.status=200
            r.headers={}
            return r
        with patch("urllib.request.urlopen",side_effect=result) as send:
            for b in self.budgets:
                with b.open(send,self.url) as raw:self.assertTrue(json.load(raw)["players"])
            self.assertEqual(send.call_count,1)
            for req in (self.url.replace("players","liveScoring"), self.url+"&L=123",urllib.request.Request(self.url,headers={"Cookie":"mock"}),urllib.request.Request(self.url,data=b"post")):
                for b in self.budgets:b.open(send,req).close()
            self.assertEqual(send.call_count,8)
            self.clock+=21601
            b.open(send,self.url).close()
            self.assertEqual(send.call_count,9)

    def test_no_replay(self):
        with patch("urllib.request.urlopen",side_effect=HTTPError(self.url,429,"",{"Retry-After":"15"},None)) as send:
            with self.assertRaises(HTTPError):self.budgets[0].open(send,urllib.request.Request(self.url,data=b'x'))
            send.assert_called_once()
            self.budgets[1].reserve()
            self.assertEqual(self.clock,15)
