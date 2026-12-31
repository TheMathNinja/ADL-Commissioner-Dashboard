"""Exercise the annual issue window, including the cap handoff, without live writes."""
import json
import os
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import adl_week16_deposits as d


def schedule(week, kickoff):
    teams = sorted(d.MFL_TEAMS)
    return dict(week=str(week), matchup=[
        dict(kickoff=str(int(kickoff.timestamp())), team=[dict(id=team) for team in teams[i:i+2]])
        for i in range(0, 32, 2)])


class Rollover(unittest.TestCase):
    def setUp(self):
        self.issue = datetime(2026, 12, 28, 23, 30, tzinfo=d.ET)
        self.due = datetime(2027, 1, 3, 13, tzinfo=d.ET)
        self.games = {16: schedule(16, self.issue - timedelta(hours=3)), 17: schedule(17, self.due)}

    def test_calendar_tracks_actual_sundays_and_final_kickoff(self):
        for year in range(2026, 2061):
            day = datetime(year, 12, 26, 13, tzinfo=d.ET)
            due = day + timedelta(days=6-day.weekday())
            monday = (due-timedelta(days=6)).replace(hour=23, minute=30)
            kickoff = monday - timedelta(hours=3)
            self.assertEqual(d.issue_time(year, d.deadline(schedule(17, due)), schedule(16, kickoff)),
                             (monday, kickoff))
        for invalid in [schedule(16, self.issue+timedelta(minutes=1)),
                        schedule(16, self.issue-timedelta(days=7)), schedule(15, self.issue)]:
            with self.assertRaises(ValueError):
                d.issue_time(2026, self.due, invalid)
        self.games[16]['matchup'][0]['team'][0]['id'] = 'unknown'
        with self.assertRaises(ValueError):
            d.issue_time(2026, self.due, self.games[16])

    def test_only_scheduled_week16_after_kickoff_starts_cap(self):
        now = self.issue - timedelta(minutes=45)
        kickoff = now - timedelta(hours=2)
        with patch.dict(os.environ, GITHUB_EVENT_NAME='schedule', GITHUB_REPOSITORY='owner/repo'), \
                patch.object(d.subprocess, 'run') as run:
            d.prepare_snapshot(now, self.issue, kickoff, False)
            d.prepare_snapshot(now, self.issue, now+timedelta(minutes=1), True)
            d.prepare_snapshot(now-timedelta(days=7), self.issue, kickoff, True)
            with patch.dict(os.environ, GITHUB_EVENT_NAME='workflow_dispatch'):
                d.prepare_snapshot(now, self.issue, kickoff, True)
            run.assert_not_called()
            d.prepare_snapshot(now, self.issue, kickoff, True)
            run.assert_called_once()
            for arg in ('weekly_salary_cap_accounting.yml', 'snapshot_week=16',
                        'week16_rollover=true', 'authorize_official_snapshot=true'):
                self.assertIn(arg, run.call_args.args[0])
            with self.assertRaises(ValueError):
                d.prepare_snapshot(now+timedelta(hours=2), self.issue, kickoff, True)

    def test_confirmed_winnings_when_preliminary_payouts_publish(self):
        def ledger(week, status, earnings, payout, season=2026):
            return json.dumps(dict(league='ADL', season=season, throughWeek=week, scoreStatus=status,
                teams=[dict(code=code, earned=earnings, payout=payout) for code in d.MFL_TEAMS]))
        prior = ledger(15, 'official', 100, 150)
        for week in (15, 16):
            with patch.object(d.draft, 'read', return_value=ledger(week, 'official', 175, 125)):
                self.assertEqual(set(d.secured_winnings(2026, self.issue).values()), {125})
        for available in (85, 160):
            responses = [ledger(16, 'unofficial', 160, available), json.dumps([dict(sha='a'*40)]), prior]
            with patch.object(d.draft, 'read', side_effect=responses):
                self.assertEqual(set(d.secured_winnings(2026, self.issue).values()), {min(100, available)})
        for bad in (ledger(15, 'unofficial', 125, 125), ledger(16, 'official', 125, 125, 2025)):
            with patch.object(d.draft, 'read', return_value=bad), self.assertRaises(ValueError):
                d.secured_winnings(2026, self.issue)

    def test_certified_rollover_send_window_and_read_only(self):
        class Clock(datetime):
            @classmethod
            def now(cls, tz):
                return current.astimezone(tz)

        def mfl(season, kind, **params):
            return self.games.get(params.get('W'), {})

        rules = ('pay an annual $125 ADL fantasy football league fee exceeding 100 Contract Years on their '
                 'Active Roster exceeding 10% of the present ADL Salary Cap less than 6 First Kickoff, Sunday of Week 17')
        with TemporaryDirectory() as tmp, patch.object(d, 'datetime', Clock), patch.object(d, 'Path', lambda p: Path(tmp)/p), \
             patch.object(d.draft, 'mfl', mfl), patch.object(d, 'MFL') as client, patch.object(d, 'Ledger') as book, \
             patch.object(d.draft, 'read', return_value=rules), patch.object(d.draft, 'franchises', return_value={}), \
             patch.object(d, 'active_years', return_value={}), patch.object(d.draft, 'cutoff_inventory', return_value={}) as inventory, \
             patch.object(d, 'payment_link', return_value='https://example.org/pay'), \
             patch.object(d, 'reconcile', return_value={'SEA': {'CY':'114 years'}}) as reconcile, \
             patch.object(d, 'secured_winnings', return_value={'SEA': 0}), patch.object(d.time, 'sleep') as sleep, \
             patch.object(d, 'routes', return_value={'SEA': d.Recipient('gm@example.org', 'user', 'Alex')}), \
             patch.object(d, 'send', return_value=[]) as send:
            root = Path(tmp)/'data/cap_accounting/2026'
            (root/'snapshots').mkdir(parents=True)
            prefix = '2026w16_ADLsalarycap'
            (root/'snapshots'/(prefix+'snapshot.csv')).touch()
            (root/(prefix+'metadata.csv')).write_text('season,week,snapshot_taken_at_utc\n2026,16,2026-12-29 03:50:00\n')
            (root/(prefix+'complete.csv')).write_text('season,week,completed_at_utc\n2026,16,2026-12-29T03:51:00Z\n')
            book.return_value.get.return_value = [[['formula']]]
            client.return_value.read.return_value = json.dumps(dict(league=dict(id='60206', franchises=dict(franchise=[]))))
            current = self.issue-timedelta(seconds=1)
            d.main(True)
            sleep.assert_called_once_with(1)
            send.assert_not_called()
            current = self.issue
            d.main(False)
            self.assertFalse(reconcile.call_args.args[-1])
            send.assert_not_called()
            d.main(True)
            send.assert_called_once()
            self.assertEqual(send.call_args.args[:2], (2027, 'SEA'))
            self.assertEqual(inventory.call_args.args[-1].isoformat(), '2026-12-29T03:50:00+00:00')
            current = self.due
            d.main(True)
            send.assert_called_once()

    def test_workflow_handoff(self):
        flows = Path(__file__).resolve().parents[1]/'.github/workflows'
        worker = (flows/'adl_week16_deposits.yml').read_text()
        cap = (flows/'weekly_salary_cap_accounting.yml').read_text()
        self.assertIn("cron: '16,30 4 * 12,1 2'", worker)
        self.assertIn("cron: '45 3 * 12,1 2'", worker)
        self.assertIn('ref: main', worker)
        handoff = cap.split('  week16-deposits:')[1]
        for marker in ("inputs.snapshot_week == '16'", "outputs.new_snapshot == 'true'",
                       '!inputs.repair_existing_week', '!inputs.overwrite_existing_week',
                       "inputs.reconstructed_cutoff_utc == ''", 'gh workflow run adl_week16_deposits.yml',
                       '--ref main -f dry_run=false'):
            self.assertIn(marker, handoff)
