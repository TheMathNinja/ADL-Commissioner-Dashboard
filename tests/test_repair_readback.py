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


class PregameInjuries(unittest.TestCase):
    def setUp(self):
        self.now = m.gameday_time('2026-12-29T18:20:00Z')
        self.state = {}
        self.receipts = {}
        self.data = {}
        for league in ('ADL','FAFL'):
            self.receipts[league] = dict(league=league,season=2026,week=17,
                openedAt='2026-12-29T17:03:20Z',checkedAt='2026-12-29T18:18:28Z',
                repairAttemptedAt='2026-12-29T18:17:20Z',repairStatus='needs_attention',
                error='Could not refresh pregame forecasts after a change in MFL injury status.')
            teams = [dict(id=f'{i:04}',opponentIds=[f'{i+1 if i%2 else i-1:04}'] if i<=30 else [],
                projectedScore=None,liveMatchups={},starters=[dict(gameStatus='Pregame',
                kickoff=self.now.timestamp()+86400)]) for i in range(1,33)]
            self.data[league] = dict(league=league,season=2026,week=17,teams=teams,
                fetchedAt='2026-12-29T17:22:09Z',forecastsPending=True,
                pregameInjuryRefreshPending=True,liveProbabilityUnavailable=True)
        def read(league, now, *, exact):
            self.assertTrue(exact)
            return self.data[league]
        def mock(p):
            self.addCleanup(p.stop)
            return p.start()
        mock(patch.dict(m.os.environ,PRIVATE_REPORT_TOKEN='fixture'))
        mock(patch.object(m,'read_gameday_snapshot',side_effect=read))
        self.jobs = mock(patch.object(m,'api',return_value={'workflow_runs':[]}))
        self.save = mock(patch.object(m,'save'))
        self.launch = mock(patch.object(m.subprocess,'run'))
        self.email = mock(patch.object(m.mail,'send_email'))

    def scan(self, dry=False):
        m.check_gameday_direct(self.state,dry,self.receipts,[],now=self.now)
        self.email.assert_not_called()

    def test_once_per_league_then_require_full_readback(self):
        self.scan()
        self.scan()
        self.assertEqual(self.launch.call_count,2)
        self.assertTrue(all('once=true' in c.args[0] for c in self.launch.call_args_list))
        self.receipts.clear()
        self.now += m.timedelta(minutes=30)
        for s in self.data.values():
            s.update(fetchedAt='2026-12-29T18:46:24Z',injuriesCheckedAt='2026-12-29T18:46:20Z',
                     liveProbabilityModel='current',forecastsPending=False,
                     pregameInjuryRefreshPending=False,liveProbabilityUnavailable=False)
            for team in s['teams']:
                team.update(projectedScore=123,liveMatchups={
                    other:dict(win=.5,loss=.5,tie=0) for other in team['opponentIds']})
        teams = self.data['ADL']['teams']
        for t in teams[:2]:
            t.update(opponentIds=[],liveMatchups={})
        self.scan()
        records = self.state['pregame_injury_watch']
        self.assertNotIn('verified',records['ADL'])
        self.assertIn('verified',records['FAFL'])
        self.assertEqual(self.launch.call_count,2)

    def test_dry_busy_recent_live_stale_or_already_restored(self):
        self.scan(True)
        self.jobs.return_value = {'workflow_runs':[dict(status='queued')]}
        self.scan()
        self.jobs.return_value = {'workflow_runs':[dict(status='completed',updated_at='2026-12-29T18:00:00Z')]}
        self.scan()
        self.jobs.return_value = {'workflow_runs':[]}
        self.data['ADL']['teams'][0]['starters'][0]['gameStatus'] = 'Live'
        self.data['FAFL']['forecastsPending'] = False
        self.scan()
        self.data['ADL']['teams'][0]['starters'][0]['gameStatus'] = 'Pregame'
        self.now += m.timedelta(minutes=31)
        self.scan()
        self.assertEqual(self.launch.call_count,0)

    def test_ambiguous_dispatch_is_not_repeated(self):
        self.launch.side_effect = m.subprocess.TimeoutExpired('gh',20)
        self.scan()
        self.scan()
        self.assertEqual(self.save.call_count,2)
        self.assertEqual(self.launch.call_count,2)

    def test_new_injury_failure_with_same_opened_time(self):
        self.state['pregame_injury_watch'] = {
            k:dict(season=2026,week=17,opened=r['openedAt'],
                   requested='2026-12-29T17:04:00Z',verified='2026-12-29T17:06:00Z')
            for k,r in self.receipts.items()}
        self.data['ADL']['fetchedAt']='2026-12-29T17:05:00Z'
        self.scan()
        self.scan()
        self.assertEqual(self.launch.call_count,1)
        self.assertIn('TheMathNinja/FAFL-GM-Dashboard',self.launch.call_args.args[0])
        self.assertNotIn('verified',self.state['pregame_injury_watch']['FAFL'])
        self.data['ADL']['fetchedAt']='2026-12-29T17:25:00Z'
        self.receipts['ADL']['repairAttemptedAt']='2026-12-29T17:05:00Z'
        self.scan()
        self.assertEqual(self.launch.call_count,1)

    def test_missing_kickoff_needs_unambiguous_future_team_game(self):
        player = dict(gameStatus='Pregame',nflTeam='BAL',seconds=3600,score=0)
        known = dict(player,nflGame='BAL|CIN',kickoff=self.now.timestamp()+600)
        def confirmed(*players):
            return m.pregame_starters_confirmed([dict(starters=[player,*players])],self.now)
        self.assertFalse(confirmed())
        self.assertFalse(confirmed(dict(known,nflTeam='CIN')))
        self.assertFalse(confirmed(dict(known,kickoff=self.now.timestamp())))
        self.assertFalse(confirmed(known,dict(known,kickoff=known['kickoff']+900)))
        self.assertTrue(confirmed(known))
        player['seconds']=3599
        self.assertFalse(confirmed(known))
