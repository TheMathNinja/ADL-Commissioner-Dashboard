import io,sys,json,unittest,urllib.request
from unittest.mock import patch
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import mfl_budget as m

class Reference(unittest.TestCase):
    def test_scoping(self):
        for league in ['60206','22686']:
            url='https://api.myfantasyleague.com/2026/export?TYPE=players&JSON=1&L='+league
            def spec(u,headers={}):
                return m._reference(urllib.request.Request(u,headers=headers))
            self.assertEqual(spec(url),dict(season=2026,kind='players',league=league))
            for suffix in ['&L=60206','&APIKEY=test','&W=2','&DETAILS=','&extra']:
                self.assertIsNone(spec(url+suffix))
            for header in ['Cookie','Authorization']:
                self.assertIsNone(spec(url,{header:'test'}))
            self.assertIsNone(spec(url.replace('players','rosters')))
    def test_shared(self):
        raw=b'{"players":{"player":[{"id":"1"}]}}'
        url='https://api.myfantasyleague.com/2026/export?TYPE=players&JSON=1&L=22686'
        with patch.object(m,'_remote',return_value=True),patch.object(m,'_control',side_effect=[100,raw]) as net,patch.object(m.time,'sleep') as sleep:
            self.assertEqual(m.Budget().open(urllib.request.urlopen,url,timeout=15).read(),raw)
            self.assertEqual([x.args[0] for x in net.call_args_list],['read','read'])
            self.assertGreaterEqual(sleep.call_args.args[0],.1)
        for bad in [b'{}',b'{"players":{"player":[]}}',b'{"error":"error"}']:
            with patch.object(m,'_remote',return_value=True),patch.object(m,'_control',return_value=bad):
                with self.assertRaises(m.CoordinationError):m.Budget().open(urllib.request.urlopen,url,timeout=15)
