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
