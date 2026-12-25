import io
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import fafl_inactivity as watch
from mfl_budget import CoordinationError


@patch.object(watch.time, 'sleep')
@patch.object(watch, 'guarded_open')
class WatchPermit(unittest.TestCase):
    denied = CoordinationError('MFL coordinator unavailable; request withheld')

    def test_shared_recovery(self, send, sleep):
        client = watch.MFL()
        send.side_effect = [self.denied, io.BytesIO(b'<ok MFL_USER_ID="test"/>'), self.denied]
        with patch.dict(watch.os.environ, MFL_USERNAME='test', MFL_PASSWORD='test'):
            client.login()
        self.assertEqual(client.cookie, 'test')
        with self.assertRaises(CoordinationError):
            client.read('https://api.myfantasyleague.com/2026/export')
        sleep.assert_called_once_with(65)
        self.assertEqual(send.call_count, 3)

    def test_persistent_failure(self, send, sleep):
        send.side_effect = CoordinationError('MFL permit deadline exceeded; request withheld')
        with self.assertRaises(CoordinationError):
            watch.MFL().read('https://api.myfantasyleague.com/2026/export')
        self.assertEqual(send.call_count, 2)
        sleep.assert_called_once_with(65)

    def test_no_replay(self, send, sleep):
        def redirected(opener, request, **kwargs):
            request.redirect_dict = {}
            raise self.denied
        for error, payload in [(redirected, None), (self.denied, {'write':1}),
                               (CoordinationError('MFL Actions secret missing; request withheld'), None)]:
            send.side_effect = error
            with self.assertRaises(CoordinationError):
                watch.MFL().read('https://api.myfantasyleague.com/2026/export', payload)
        sleep.assert_not_called()
        self.assertEqual(send.call_count, 3)
