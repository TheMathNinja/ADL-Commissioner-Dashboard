import sys, unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import email_workflow_failures as m


class Repair(unittest.TestCase):
    def test_two_league_repair_and_readback(self):
        start=m.gameday_time('2026-11-24T01:15:00Z')
        def snapshot(league, now):
            return dict(league=league,season=2026,week=11,fetchedAt=published.isoformat(),
                        forecastsPending=missing,liveBonusProbabilityBasis='final_event_outcome',
                        teams=[dict(score=0,projectedScore=5,liveMatchups=[{}],
                                    starters=[dict(kickoff=start.timestamp()-60)]) for _ in range(32)])
        state={'sent':{}}
        with patch.object(m,'read_gameday_snapshot',side_effect=snapshot), patch.object(m,'save'), \
             patch.object(m,'api',return_value={'workflow_runs':[]}), patch.object(m.subprocess,'run') as launch, \
             patch.dict(m.os.environ,{'PRIVATE_REPORT_TOKEN':'fixture'}),patch.object(m.mail,'send_email') as send:
            published=start
            missing=True
            m.check_gameday_direct(state,False,{},[],now=start)
            self.assertEqual(launch.call_count,2)
            missing=False
            m.check_gameday_direct(state,False,{},[],now=start+m.timedelta(seconds=20))
            for record in state['gameday_direct'].values():
                self.assertNotIn('resolved',record)
            published=start+m.timedelta(seconds=40)
            m.check_gameday_direct(state,False,{},[],now=published)
            for record in state['gameday_direct'].values():
                self.assertEqual(record['verified_publication'],published.isoformat())
                self.assertIn('resolved',record)
            send.assert_not_called()
