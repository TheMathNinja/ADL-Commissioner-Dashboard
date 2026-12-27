"""Exercise the production permit transport with a deterministic clock, offline."""
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from contextlib import ExitStack

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import mfl_budget as m


class Pacing(unittest.TestCase):
    def setUp(self):
        self.now = 100.
        self.calls = []
        self.wait = None
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        for context in (
            patch.dict(os.environ, MFL_ACTIONS_TOKEN="x"*32),
            patch.object(m, "_poll_after", 0., create=True),
            patch.object(m.time, "monotonic", lambda: self.now),
            patch.object(m.time, "sleep", self.advance),
            patch.object(m.urllib.request, "build_opener", return_value=self),
            patch("random.uniform", return_value=0),
        ):
            self.stack.enter_context(context)

    def advance(self, delay):
        self.now += delay

    def open(self, req, timeout):
        path = req.full_url.split("/")[-1]
        self.calls.append((path, self.now))
        self.advance(.12)
        result = Mock(status=200)
        result.__enter__ = lambda *args: result
        result.__exit__ = lambda *args: None
        if path == "report":
            self.assertFalse(m._permit_lock.locked())
            body = {"accepted": True}
        elif self.wait:
            result.status = 429
            body = {"wait": self.wait}
            self.wait = None
        else:
            body = {"token": str(len(self.calls)).zfill(32)}
        result.read.return_value = json.dumps(body).encode()
        return result

    def test_ten_operations_require_ten_fresh_grants_and_reports(self):
        def send():
            self.advance(.10)
            return Mock(status=200, headers={})
        for _ in range(10):
            m._send_once(send)
        self.assertEqual([k for k,t in self.calls], ["permit","report"]*10)
        self.assertEqual([t for k,t in self.calls if k=="permit"], list(range(100,110)))

    def test_full_refusal_and_slow_upstream(self):
        self.wait = 3000
        first = m._grant()
        self.assertGreaterEqual(self.calls[1][1],103.12)
        self.advance(5)
        before = self.now
        self.assertNotEqual(first,m._grant())
        self.assertEqual(self.calls[-1][1],before)

    def test_deadline_still_withholds(self):
        m._poll_after = self.now+61
        with self.assertRaises(m.CoordinationError):
            m._grant()
        self.assertFalse(self.calls)
        self.assertFalse(m._permit_lock.locked())
