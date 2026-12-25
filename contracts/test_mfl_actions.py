"""Offline tests for GitHub's shared MFL role. No live league calls."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch, Mock
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import mfl_budget as budget


class ActionsTest(unittest.TestCase):
    def setUp(self):
        self.client = budget.Budget()
        self.url = 'https://www46.myfantasyleague.com/2026/import'
        for p in (patch.object(sys, 'argv', ['job.py']),
                  patch.dict(os.environ, {'MFL_ACTIONS_TOKEN': ''})):
            p.start()
            self.addCleanup(p.stop)

    def test_empty_binding_blocks_network(self):
        with patch('urllib.request.HTTPSHandler.https_open') as send:
            with self.assertRaises(budget.CoordinationError):
                self.client.open(urllib.request.urlopen, self.url)
            send.assert_not_called()

    def test_unrelated(self):
        other = Mock()
        self.client.open(other, 'https://notmyfantasyleague.com/')
        other.assert_called_once()

    def test_feedback_failure_never_resends(self):
        send = Mock(return_value=Mock(status=200, headers={}))
        with patch.object(budget, '_control', side_effect=['a'*32, RuntimeError()]):
            self.assertEqual(budget._send_once(send).status, 200)
            send.assert_called_once()

    def test_wait_report_and_no_private_fields(self):
        request = urllib.request.Request(self.url, b'private', headers={'Cookie':'private'})
        with patch.object(budget, '_control', side_effect=[50,'a'*32,True]) as call, \
                patch('time.sleep') as sleep, patch('urllib.request.HTTPSHandler.https_open') as send:
            from email.message import Message
            headers = Message()
            headers['Retry-After'] = '10'
            send.return_value = Mock(status=429, code=429, headers=headers)
            send.return_value.info.return_value = headers
            opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
            with self.assertRaises(urllib.error.HTTPError):
                self.client.open(opener.open, request)
            self.assertEqual(send.call_count, 1)
            sleep.assert_called_once()
            self.assertEqual([c.args[0] for c in call.call_args_list], ['permit','permit','report'])
            self.assertEqual(call.call_args.args[1], dict(status=429, retry='10', token='a'*32))
            self.assertNotIn('private', str(call.call_args_list))

    def test_expired_grant_is_discarded_before_send(self):
        with patch.object(budget, '_control', side_effect=['a'*32, 'b'*32, True]) as call, \
                patch('time.monotonic', side_effect=[0,0,2,2,2.1]):
            send = Mock(return_value=Mock(status=200, headers={}))
            budget._send_once(send)
            send.assert_called_once()
            self.assertEqual([c.args[0] for c in call.call_args_list], ['permit','permit','report'])
            self.assertEqual(call.call_args.args[1]['token'], 'b'*32)

    def test_waiter_contends_with_a_new_poll_every_second(self):
        # Simulate 100 ms round trips. A rival claims the next one-second
        # slot if this client misses its opening by more than 25 ms.
        clock = 0
        polls = 0

        def control(path, body, timeout):
            nonlocal clock, polls
            self.assertEqual(path, 'permit')
            polls += 1
            phase = clock % 1
            clock += .100
            if polls > 1 and phase < .025:
                return 'g' * 32
            return int((1-phase)*1000 + .99999)

        def pause(delay):
            nonlocal clock
            clock += delay

        with patch.object(budget, '_control', side_effect=control), \
                patch('time.monotonic', side_effect=lambda: clock), \
                patch('time.sleep', side_effect=pause), \
                patch('random.uniform', side_effect=lambda lo, hi: hi):
            self.assertEqual(budget._grant(), 'g' * 32)
            self.assertLessEqual(polls, 4)

    def test_all_slots_denied(self):
        with patch.object(budget, '_control', return_value=1000), patch('time.sleep'):
            send = Mock()
            with self.assertRaises(budget.CoordinationError):
                budget._send_once(send)
            send.assert_not_called()

    def test_stale_and_cooldown(self):
        with patch.object(budget, '_control', return_value=60000):
            with self.assertRaises(budget.CoordinationError):
                budget._grant()
        with patch.object(budget, '_control', return_value='a'*32), \
                patch('time.monotonic', side_effect=[0,0,2,2,4,4,6]):
            with self.assertRaises(budget.CoordinationError):
                budget._grant()


if __name__ == '__main__':
    unittest.main()

