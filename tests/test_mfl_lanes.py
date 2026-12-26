import os,sys,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).parents[1]/'scripts'))
import mfl_budget as m

class Budget(unittest.TestCase):
    def test_priority(self):
        for name,level in [('Refresh matchup editorial selection','optional'),
                           ('Refresh official NFL player photos','optional'),
                           ('Check EXT rosters','routine'),('Guardian','essential')]:
            with patch.dict(os.environ,GITHUB_WORKFLOW=name,GITHUB_EVENT_NAME='schedule'):
                self.assertEqual(m._workload(),level)
                os.environ['GITHUB_EVENT_NAME']='workflow_dispatch'
                self.assertEqual(m._workload(),'essential')
    def test_contention(self):
        with patch.dict(os.environ,GITHUB_WORKFLOW='Refresh matchup editorial selection',GITHUB_EVENT_NAME='schedule'), patch.object(m,'_control',return_value=1000) as control, patch.object(m.time,'sleep'):
            with self.assertRaises(m.CoordinationError):m._grant()
            self.assertEqual(control.call_count,4)

    def test_scheduled_burst(self):
        # Reproduce a busy first thirteen seconds using the existing eight probes.
        import random
        now=[0.]
        def advance(seconds):now[0]+=seconds
        def grant(*_):return 1000 if now[0]<13 else 'fresh'
        with patch.dict(os.environ,GITHUB_WORKFLOW='Check EXT rosters',GITHUB_EVENT_NAME='schedule'), patch.object(m,'_control',side_effect=grant) as control, patch.object(m.time,'monotonic',side_effect=lambda:now[0]), patch.object(m.time,'sleep',side_effect=advance), patch.object(random,'uniform',side_effect=lambda a,b:a):
            self.assertEqual(m._grant(),'fresh')
            self.assertLessEqual(control.call_count,8)
            self.assertLess(now[0],60)

    def test_optional_never_sleeps_after_exhaustion(self):
        with patch.dict(os.environ,GITHUB_WORKFLOW='Refresh official NFL player photos',GITHUB_EVENT_NAME='schedule'), patch.object(m,'_control',return_value=1300) as control, patch.object(m.time,'sleep') as sleep:
            with self.assertRaises(m.CoordinationError):m._grant()
            self.assertEqual(control.call_count,4)
            self.assertEqual(sleep.call_count,3)
            self.assertTrue(all(c.args[0]>=1.3 for c in sleep.call_args_list))

    def test_long_cooldown_fails_closed(self):
        with patch.dict(os.environ,GITHUB_WORKFLOW='Check EXT rosters',GITHUB_EVENT_NAME='schedule'), patch.object(m,'_control',return_value=60000) as control, patch.object(m.time,'sleep') as sleep:
            with self.assertRaises(m.CoordinationError):m._grant()
            control.assert_called_once()
            sleep.assert_not_called()
