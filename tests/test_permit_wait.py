import sys
from pathlib import Path
from unittest import TestCase, mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import mfl_budget as budget


class PermitWait(TestCase):
    def test_network_time_never_shortens_wait(self):
        clock = [0.]
        polls = []
        def control(*args):
            polls.append(clock[0])
            clock[0] += .23
            return 750 if len(polls) == 1 else "fresh-grant"
        def sleep(seconds):
            clock[0] += seconds
        with mock.patch.object(budget, "_control", control), mock.patch.object(
            budget.time, "monotonic", lambda: clock[0]
        ), mock.patch.object(budget.time, "sleep", sleep), mock.patch("random.uniform", return_value=0):
            self.assertEqual(budget._grant(), "fresh-grant")
        self.assertEqual(len(polls), 2)
        self.assertGreaterEqual(polls[1], .98)
