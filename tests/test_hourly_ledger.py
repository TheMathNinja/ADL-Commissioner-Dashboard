import io
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import hourly_investigation as h


@patch.dict(h.os.environ, PRIVATE_REPORT_TOKEN='test-only')
@patch.object(h, 'urlopen')
class Ledger(unittest.TestCase):
    def test_backend_limit(self, read):
        read.side_effect = [HTTPError('raw', 503, 'Backend.max_conn reached', {}, None),
                            io.BytesIO(b'{"healthyAt":"2026-12-25T05:00:00Z"}')]
        self.assertEqual(h.reporter_state()['healthyAt'], '2026-12-25T05:00:00Z')
        first, second = [c.args[0] for c in read.call_args_list]
        self.assertIsNone(first.get_header('Authorization'))
        self.assertEqual(second.host, 'api.github.com')
        self.assertEqual(second.get_header('Accept'), 'application/vnd.github.raw+json')
        self.assertTrue(second.full_url.endswith('/contents/data/workflow_failure_email_state.json?ref=main'))
        self.assertEqual(second.get_method(), 'GET')

    def test_no_duplicate_or_backoff_violation(self, read):
        read.return_value = io.BytesIO(b'{"healthyAt":"ok"}')
        self.assertEqual(h.reporter_state()['healthyAt'], 'ok')
        for code, headers in [(403, {}), (429, {}), (503, {'Retry-After':'120'})]:
            read.side_effect = HTTPError('raw', code, 'busy', headers, None)
            with self.assertRaises(HTTPError):
                h.reporter_state()
        self.assertEqual(read.call_count, 4)

    def test_no_false_success(self, read):
        read.side_effect = [TimeoutError(), TimeoutError()]
        with self.assertRaises(TimeoutError):
            h.reporter_state()
        self.assertEqual(read.call_count, 2)
