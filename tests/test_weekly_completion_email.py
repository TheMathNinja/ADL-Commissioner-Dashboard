import copy
import os
from pathlib import Path
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch, MagicMock

sys.path.insert(0, str(Path(__file__).parents[1] / 'scripts'))
import email_weekly_completion as m
import weekly_refresh_reliability as reliability


def bonus_receipt(week=3,run_id='123',league='ADL'):
    due=[w for w in (3,6,9,12) if w<=week]
    rows=lambda w:[dict(id=f'{i:04}',week=w,W=(1 if i<=15 else 0)*(2 if w==12 else 1),L=(1 if i>=18 else 0)*(2 if w==12 else 1),T=(1 if 16<=i<=17 else 0)*(2 if w==12 else 1)) for i in range(1,33)]
    return dict(status='success',mode='official',league=league,season=2026,week=week,run_id=run_id,source_sha256='a'*64,verified_at='2026-10-22T18:00:00Z',due_weeks=due,results=[dict(week=w,rows=rows(w)) for w in due])

class CompletionEmailTest(unittest.TestCase):
    def setUp(self):
        self.receipt = dict(payouts_verified=True, season=2026, week=3, league_id='60206', status='success',
                            process='preliminary', run_id='123',
                            triggered_at='2026-09-29T04:30:05+00:00')
        self.bonus=bonus_receipt()
        self.payout = dict(status='success', run_id='123', through_week=3, season=2026, league='ADL', logos=dict(status='success',run_id='123'))
        self.run = dict(status='completed', conclusion='success', created_at='2026-09-29T04:30:06Z', html_url='https://github.com/example/run/123')
        self.marker = dict(run_id='123', season=2026, week=3)
        self.job = dict(name='refresh', status='completed', conclusion='success', started_at='2026-09-29T04:31:00Z', completed_at='2026-09-29T04:40:00Z')
        self.other_jobs = []
        self.feed = dict(week='3', playerScore=[dict(id='1', score='4')])
        self.baseline = dict(season=2026, league_id='60206', weeks={'3': m.snapshot(self.feed, 2026, '60206', 3)})

    def verify(self, active=False):
        def api(url):
            if '/workflows/' in url: return {'workflow_runs': [dict(status='in_progress')] if active else []}
            if '/jobs?' in url: return {'jobs': [self.job] + self.other_jobs}
            if 'weekly-refresh-status' in url: return self.marker
            return self.run
        with patch.object(m, 'get_json', side_effect=api), patch.object(m, 'document', side_effect=lambda repo, path: self.payout if path.endswith('payouts_sync_metadata.json') else self.bonus if path.endswith('bonus_mfl_sync_metadata.json') else self.baseline), patch.object(m, 'mfl', return_value=self.feed), patch.object(m, 'reliability_notes', return_value=[]):
            return m.published('ADL', self.receipt)

    def test_both_leagues_required_for_preliminary(self):
        self.assertIsNone(m.choose_receipts('preliminary', {'ADL': {'preliminary': self.receipt}, 'FAFL': {}}))

    def test_correction_requires_official_other_league(self):
        correction = dict(self.receipt, process='corrections')
        chosen = m.choose_receipts('corrections', {'ADL': {'corrections': correction}, 'FAFL': {'preliminary': self.receipt}})
        self.assertIsNone(chosen)

    def test_wrong_week_or_failed_receipt_holds(self):
        for other in [dict(self.receipt, week=2), dict(self.receipt, status='failure')]:
            self.assertIsNone(m.choose_receipts('preliminary', {'ADL': {'preliminary': self.receipt}, 'FAFL': {'preliminary': other}}))

    def test_missing_or_stale_core_payouts_hold_email_but_logos_do_not(self):
        self.payout['run_id'] = 'old'
        self.assertIsNone(self.verify())
        self.payout['run_id'] = '123'
        self.payout['logos']['status'] = 'failure'
        self.assertIsNotNone(self.verify())
        self.payout['logos']['status'] = 'success'
        self.receipt.pop('payouts_verified')
        self.assertIsNone(self.verify())

    def test_unverified_mfl_entries_hold_correction_email(self):
        self.receipt.update(process='corrections',bonus_mfl_verified=False)
        self.assertIsNone(self.verify())

    def test_verified_correction_receipt_is_authoritative(self):
        self.receipt.update(process='corrections', bonus_mfl_verified=True)
        self.assertIsNotNone(self.verify())

    def test_postseason_corrections_require_results_verified_by_the_same_run(self):
        for week in (13, 15, 16, 17):
            with self.subTest(week=week):
                self.receipt.update(process='corrections', week=week, bonus_mfl_verified=True)
                self.bonus = bonus_receipt(week)
                self.payout['through_week'] = self.marker['week'] = week
                self.feed['week'] = str(week)
                self.baseline['weeks'][str(week)] = m.snapshot(self.feed, 2026, '60206', week)
                self.job['steps'] = [dict(name='Enter and verify next postseason schedule in MFL',
                                          conclusion='success')] if week < 17 else []
                self.assertIsNone(self.verify())
                step = dict(name=m.POSTSEASON_RESULTS_STEP, conclusion='failure')
                self.job['steps'].append(step)
                self.assertIsNone(self.verify())
                step['conclusion'] = 'success'
                result = self.verify()
                self.assertIsNotNone(result)
                _, body = m.message('corrections', [result])
                self.assertIn('Consolation Game 4 results match MFL', body)
                fifth = f'Fifth-place Game leg {week - 14} results match MFL'
                if week in (15, 16):
                    self.assertIn(fifth, body)
                else:
                    self.assertNotIn('Fifth-place Game', body)

    def test_queued_or_stale_bonus_metadata_blocks_even_if_completion_flag_true(self):
        self.receipt.update(process='corrections',bonus_mfl_verified=True)
        for key,value in [('status','queued'),('status','failure'),('run_id','old'),('week',2),('results',[])]:
            self.bonus=bonus_receipt();self.bonus[key]=value
            self.assertIsNone(self.verify())

    def test_success_and_live_site_pass(self):
        self.assertEqual(self.verify()['finished'], self.job['completed_at'])

    def test_unrelated_running_workflow_does_not_hold_completed_run(self):
        self.assertIsNotNone(self.verify(active=True))
        self.job['conclusion'] = 'failure'
        self.assertIsNone(self.verify())

    def test_wait_only_for_recent_unfinished_post_publication_jobs(self):
        self.job['completed_at'] = datetime.now(timezone.utc).isoformat()
        for name in ('Roll Live Bonus Game Watch to the upcoming week / watch',
                     'Personal CHI Team Tools (after league publication)'):
            self.other_jobs = [dict(name=name, status='queued', conclusion=None)]
            self.assertIsNone(self.verify())
            self.other_jobs[0]['status'] = 'in_progress'
            self.assertIsNone(self.verify())
            for outcome in ('success', 'failure', 'skipped', 'cancelled'):
                self.other_jobs[0].update(status='completed', conclusion=outcome)
                self.assertIsNotNone(self.verify())
        self.other_jobs = [dict(name='Request weekly completion email', status='in_progress', conclusion=None)]
        self.assertIsNotNone(self.verify())
        self.other_jobs.append(dict(name=name, status='queued', conclusion=None))
        self.job['completed_at'] = (datetime.now(timezone.utc)-timedelta(minutes=5)).isoformat()
        self.assertIsNotNone(self.verify())

    def test_independent_rollover_failure_does_not_hide_verified_publication(self):
        self.run['conclusion'] = 'failure'
        self.other_jobs = [dict(name='Roll Live Bonus Game Watch to the upcoming week / watch',
                               status='completed', conclusion='failure')]
        self.assertEqual(self.verify()['finished'], self.job['completed_at'])
        self.run.update(status='in_progress', conclusion=None)
        self.other_jobs[0].update(status='in_progress', conclusion=None)
        self.assertIsNotNone(self.verify())

    def test_missing_skipped_or_unfinished_publication_never_sends(self):
        for change in [dict(name='other'), dict(status='in_progress'), dict(conclusion='skipped'), dict(conclusion='cancelled')]:
            with self.subTest(change=change):
                original = dict(self.job)
                self.job.update(change)
                self.assertIsNone(self.verify())
                self.job = original

    def test_old_or_missing_deployment_holds(self):
        self.marker['run_id'] = '122'
        self.assertIsNone(self.verify())
        self.marker = None
        self.assertIsNone(self.verify())

    def test_unprocessed_correction_holds(self):
        self.feed['playerScore'][0]['score'] = '5'
        self.assertIsNone(self.verify())

    def test_unfinished_job_holds(self):
        self.job['status'] = 'in_progress'
        self.assertIsNone(self.verify())

    def test_eastern_time_and_duration(self):
        result = self.verify()
        subject, body = m.message('preliminary', [result])
        self.assertEqual(subject, 'ADL 2026 Week 3: Preliminary dashboard publication')
        self.assertIn('not official MFL Bonus Games entry', body)
        self.assertIn('- Extension Calculator data', body)
        self.assertIn('- Official salary cap snapshot and Contract Admin Cap Rollover update', body)
        self.assertNotIn('Preliminary scores', body)
        self.assertIn('12:30:05 AM EDT', body)
        self.assertIn('9.0 minutes', body)
        self.assertNotIn('\nADL\n', body)
        self.assertNotIn('Shiny hosting delays', body)
        self.assertIn('01:00:00 AM EST', m.local_time('2026-11-12T06:00:00Z'))

    def test_digest_puts_reliability_notices_before_publication_scope(self):
        result = self.verify()
        result['reliability'] = ['Playoff clinching: 17 unresolved checks.',
                                 'Contract Admin: fallback inputs used.']
        subject, body = m.message('preliminary', [result])
        self.assertIn('with reliability notices', subject)
        self.assertLess(body.index('17 unresolved checks'), body.index('Weekly publication scope'))
        self.assertNotIn('Reconciled and verified:', body)

    def test_successful_refresh_still_reports_timeouts_fallback_and_unknown_checks(self):
        receipt = dict(self.receipt, week=10)
        job = dict(self.job, id=1234, steps=[
            dict(name='Test refresh safety', started_at='2026-09-29T04:31:00Z', completed_at='2026-09-29T04:33:00Z'),
            dict(name='Build playoff forecast', started_at='2026-09-29T04:33:00Z', completed_at='2026-09-29T04:39:00Z'),
        ])
        log = '\n'.join([
            '2026-09-29T04:31:01.100Z simulated API timed out SECRET_FIXTURE',
            '2026-09-29T04:33:00.900Z buffered simulated API timed out SECRET_FIXTURE',
            '2026-09-29T04:33:01.100Z ##[group]Run echo deployment timed out',
            '2026-09-29T04:33:01.200Z echo deployment timed out',
            '2026-09-29T04:33:01.300Z ##[endgroup]',
            '2026-09-29T04:34:01.500Z Upstream request timed out SECRET_LIVE',
            '2026-09-29T04:34:02.500Z Preserving published fallback inputs',
            '2026-09-29T04:35:02.500Z Clinch certificates: 4 proved; 2 unresolved queries',
        ])
        def api(path):
            if path.startswith('commits?'):
                return [{'sha': 'b'*40}]
            return {'workflow_runs': []}
        rows = [dict(run_id='123', component=k, status='success', score_status='preliminary')
                for k in reliability.COMPONENTS['ADL']]
        notes = reliability.inspect_refresh(
            'ADL', receipt, self.run, [job], api,
            lambda ref: receipt, lambda ref: rows,
            lambda ref: dict(season=2026, week=10, complete=False, queries=[
                dict(status='unknown', reason='timeout'), dict(status='unknown', reason='canceled')]),
            lambda job_id: log,
        )
        self.assertTrue(any('timeout or deadline (1 log messages)' in s for s in notes))
        self.assertTrue(any('fallback or retained values' in s for s in notes))
        self.assertTrue(any('2 unresolved checks, including 2 solver timeouts/cancellations' in s for s in notes))
        self.assertFalse(any('SECRET_' in s or 'Test refresh safety' in s for s in notes))

    def test_adl_fresh_direct_mfl_is_not_confused_with_cached_workbook_inputs(self):
        receipt = dict(self.receipt, status='success', player_score_digest='a'*64,
                       player_scores_captured_at='2026-09-29T04:31:00Z',
                       player_scores_verified_at='2026-09-29T04:39:00Z')
        starts = ('04:31:00', '04:33:00', '04:35:00', '04:39:00')
        steps = [dict(name=name, conclusion='success', started_at=f'2026-09-29T{a}Z',
                      completed_at=f'2026-09-29T{b}Z')
                 for name, a, b in zip(('Scrape the shared weekly score source',
                        'Validate the shared MFL snapshot', 'Refresh Extension Calculator data'), starts, starts[1:])]
        job = dict(self.job, id=1234, steps=steps)
        log = ('2026-09-29T04:32:00Z ffscrapr::ff_playerscores() failed; falling back to raw MFL playerScores endpoint: rule parse\n'
               '2026-09-29T04:36:00Z Contract Admin export is unavailable; preserving published fallback inputs.')
        rows = [dict(run_id=receipt['run_id'], component=k, status='success', score_status='unofficial')
                for k in reliability.COMPONENTS['ADL']]
        proof = dict(season=receipt['season'], week=receipt['week'], complete=True, queries=[dict(status='proved')])
        def inspect(pinned):
            return reliability.inspect_refresh('ADL', receipt, self.run, [job],
                lambda _: [{'sha': 'a'*40}], lambda _: pinned, lambda _: rows, lambda _: proof, lambda _: log)
        self.assertEqual(inspect(receipt), [
            'Weekly refresh / Refresh Extension Calculator data: Contract Admin EXT inputs could not be verified; prior workbook inputs retained (1 log messages).'])
        self.assertTrue(any('Scrape the shared weekly score source' in line
                            for line in inspect(dict(receipt, player_score_digest='b'*64))))
        steps[1]['conclusion'] = 'skipped'
        self.assertTrue(any('Scrape the shared weekly score source' in line for line in inspect(receipt)))

    def test_missing_reliability_evidence_is_visible_for_fafl(self):
        receipt = dict(self.receipt, league_id='22686')
        def fail(*args):
            raise TimeoutError('private URL')
        notes = reliability.inspect_refresh('FAFL', receipt, self.run,
                    [dict(self.job, id=1234, steps=[])], fail, fail, fail, fail, fail)
        self.assertTrue(any('logs or step evidence unavailable' in s for s in notes))
        self.assertTrue(any('could not be matched' in s for s in notes))
        self.assertFalse(any('private URL' in s for s in notes))

    def test_fafl_preliminary_skips_writes_and_completion_ignores_historical_attempts(self):
        receipt = dict(self.receipt, league_id='22686', bonus_mfl_verified=False)
        rows = [dict(run_id=receipt['run_id'], component=k, status='success', score_status='unofficial')
                for k in reliability.COMPONENTS['FAFL']]
        bonus = next(row for row in rows if row['component'] == 'bonus_mfl')
        bonus['status'] = 'skipped'
        self.assertEqual(reliability.component_notes(rows, 'FAFL', receipt), [])
        self.assertEqual(reliability.component_notes(rows, 'FAFL', dict(receipt, process='corrections')),
                         ['Bonus mfl: skipped.'])
        bonus['status'] = 'failure'
        self.assertEqual(reliability.component_notes(rows, 'FAFL', receipt), ['Bonus mfl: failure.'])
        bonus['status'] = 'skipped'
        def api(path):
            self.assertTrue(path.startswith('commits?'))
            return [{'sha': 'b'*40}]
        notes = reliability.inspect_refresh('FAFL', receipt, dict(self.run, run_attempt=2), [], api,
            lambda _: receipt, lambda _: rows,
            lambda _: dict(season=receipt['season'], week=receipt['week'], complete=True, queries=[dict(status='proved')]))
        self.assertEqual(notes, [])

    def test_fafl_weekly_scope_excludes_adl_only_components(self):
        result = self.verify()
        result['league'] = 'FAFL'
        result['receipt'] = dict(result['receipt'], league_id='22686')
        subject, body = m.message('preliminary', [result])
        self.assertEqual(subject, 'FAFL 2026 Week 3: Preliminary dashboard publication')
        self.assertNotIn('Extension Calculator', body)
        self.assertNotIn('salary cap snapshot', body)

    def test_manual_run_does_not_invent_scrape_trigger(self):
        self.receipt['triggered_at'] = ''
        _, body = m.message('preliminary', [self.verify()])
        self.assertIn('no MFL-check trigger', body)

    def test_recipient_list_and_no_cc(self):
        env = dict(WEEKLY_REPORT_EMAIL_TO='owner@example.com', ADL_ALERT_EMAIL_FROM='Sender <sender@example.com>',
                   ADL_SMTP_SERVER='smtp://smtp.example.com:587', ADL_SMTP_USERNAME='user', ADL_SMTP_PASSWORD='test-only')
        with patch.dict(os.environ, env), patch.object(m.smtplib, 'SMTP') as factory:
            factory.return_value.__enter__.return_value.send_message.return_value = {}
            m.send_email('Report', 'Body', 'key')
            smtp = factory.return_value.__enter__.return_value
            smtp.starttls.assert_called_once()
            call = smtp.send_message.call_args
            self.assertEqual(call.kwargs['to_addrs'], ['owner@example.com'])
            self.assertIsNone(call.args[0]['Cc'])
            self.assertIsNone(call.args[0]['Bcc'])
        with patch.dict(os.environ, env), patch.object(m.smtplib, 'SMTP') as factory:
            factory.return_value.__enter__.return_value.send_message.return_value = {}
            m.send_email('Report', 'Body', 'key', 'one@example.com,two@example.com')
            call = factory.return_value.__enter__.return_value.send_message.call_args
            self.assertEqual(call.kwargs['to_addrs'], ['one@example.com', 'two@example.com'])

    def test_sent_pair_is_not_sent_again(self):
        fafl = dict(self.receipt, league_id='22686', run_id='456')
        chosen = {'ADL': self.receipt, 'FAFL': fafl}
        keys = {m.report_key('preliminary', [dict(league=l, receipt=r)]) for l, r in chosen.items()}
        def doc(repo, path):
            if path == m.STATE_PATH: return {'sent': {key: {} for key in keys}}
            if path.endswith('corrections.json'): return None
            return self.receipt if 'ADL-' in repo else fafl
        with patch.dict(os.environ, {'GITHUB_REPOSITORY': 'TheMathNinja/ADL-GM-Dashboard'}), patch.object(sys, 'argv', ['report']), \
                patch.object(m, 'document', side_effect=doc), patch.object(m, 'maybe_send_gotw'), \
                patch.object(m, 'send_email') as send, patch.object(m, 'published') as live:
            m.main()
            send.assert_not_called()
            live.assert_not_called()

    def test_completed_run_older_than_six_hours_is_suppressed(self):
        old = (datetime.now(timezone.utc) - timedelta(hours=7)).isoformat().replace('+00:00', 'Z')
        recent = (datetime.now(timezone.utc) - timedelta(minutes=15)).isoformat().replace('+00:00', 'Z')
        self.assertTrue(m.completion_is_stale(old))
        self.assertFalse(m.completion_is_stale(recent))

    def test_correction_message_lists_material_impacts(self):
        result = self.verify()
        result['receipt'] = dict(result['receipt'], process='corrections',
            player_scores_captured_at='2026-10-01T08:21:00Z',player_scores_verified_at='2026-10-01T08:30:00Z')
        result['impact'] = dict(run_id='123', week=3,
            ext_pr=[dict(player='James Conner', player_team='ARI', position='RB', old_score=12,
                         new_score=13, old_rank=7, new_rank=6)],
            all_play=[dict(franchise='Seattle Seahawks', franchise_id='0025', old_wins=12, new_wins=13,
                           score_corrected=False),
                      dict(franchise='Carolina Panthers', franchise_id='0001', old_wins=13, new_wins=12,
                           score_corrected=True)],
            bonus_games=[dict(franchise='Carolina Panthers', event='Q1', old_result='T', new_result='L')])
        subject, body = m.message('corrections', [result])
        self.assertEqual(subject, 'ADL 2026 Week 3: Thursday correction publication complete')
        self.assertIn('MFL player scores captured:',body)
        self.assertIn('Same player-score revision verified after publication:',body)
        self.assertIn('Week 3 ADL EXT PR changes (rostered, eligible players only)', body)
        self.assertIn('James Conner ARI RB correction: 12 to 13 points | 2026 PR update: RB7 to RB6.', body)
        self.assertIn('Week 3 All-Play changes', body)
        self.assertIn('* CAR correction: 13 to 12 APW.', body)
        self.assertIn('SEA correction: 12 to 13 APW.', body)
        self.assertLess(body.index('* CAR correction'), body.index('SEA correction'))
        self.assertIn('unmarked teams changed only because', body)
        self.assertIn('Q1 Bonus Game changed from T to L', body)

    def test_correction_message_rejects_stale_equal_score_pr_change(self):
        result = self.verify()
        result['receipt'] = dict(result['receipt'], process='corrections')
        result['impact'] = dict(run_id='123', week=3,
            ext_pr=[dict(player='Nolan Smith', position='DE', old_score=8.6, new_score=8.6,
                         old_rank=42, new_rank=43)],
            all_play=[], bonus_games=[])
        _, body = m.message('corrections', [result])
        self.assertNotIn('Nolan Smith', body)
        self.assertIn('No EXT PR', body)

    def test_correction_message_rejects_pr_change_below_starter_floor(self):
        result = self.verify()
        result['receipt'] = dict(result['receipt'], process='corrections')
        result['impact'] = dict(run_id='123', season=2026, week=4,
            ext_pr=[dict(player='Tarheeb Still', player_team='LAC', position='CB',
                         old_score=8, new_score=9.2, old_rank=70, new_rank=65)],
            all_play=[], bonus_games=[])
        _, body = m.message('corrections', [result])
        self.assertNotIn('Tarheeb Still', body)
        self.assertIn('No EXT PR', body)

    def test_other_week_corrections_render_at_bottom(self):
        result = self.verify()
        result['receipt'] = dict(result['receipt'], process='corrections')
        result['impact'] = dict(run_id='123', week=4, ext_pr=[], all_play=[], bonus_games=[],
            other_weeks=[dict(week=2, ext_pr=[], all_play=[dict(
                franchise='New York Giants', old_wins=27, new_wins=26)])])
        _, body = m.message('corrections', [result])
        self.assertIn('Corrections outside the current week', body)
        self.assertIn('Week 2 All-Play changes', body)
        self.assertIn('NYG correction: 27 to 26 APW.', body)

    def test_game_of_week_ranking_and_message(self):
        swing=[];elo=[];franchises=[]
        for i in range(32):
            name=f'Team {i+1}'
            elo.append(dict(week='4',franchise_name=name,elo=str(1600-i)))
            franchises.append(dict(id=f'{i+1:04}',h2hw='3',h2hl='1',h2ht='0'))
        for game in range(16):
            a=2*game;b=a+1
            swing.append(dict(season='2026',through_week='4',target_week='5',
                team_a_id=f'{a+1:04}',team_a=f'Team {a+1}',team_b_id=f'{b+1:04}',team_b=f'Team {b+1}',
                team_a_playoff_if_win='70',team_a_playoff_if_loss='50',team_b_playoff_if_win='60',team_b_playoff_if_loss='50',
                team_a_swing=str(20-game/2),team_b_swing='10',combined_swing=str(30-game/2),
                team_a_seed_if_win='1.8',team_a_seed_if_loss='4.2',team_b_seed_if_win='3',team_b_seed_if_loss='4',
                team_a_seed_swing='2.4',team_b_seed_swing='1',combined_seed_swing='3.4',
                team_a_draft_if_win='12',team_a_draft_if_loss='10',team_b_draft_if_win='10',team_b_draft_if_loss='9',combined_draft_swing='3'))
        week,candidates=m.gotw_candidates('ADL',swing,elo,dict(franchise=franchises))
        self.assertEqual(week,5)
        self.assertEqual(candidates[0]['team_a'],'Team 1')
        history={league:[dict(season=2026,week=4,team_a='Kansas City Chiefs',team_b='Indianapolis Colts')]
                 for league in ('ADL','FAFL')}
        seeds=m.gotw_seed_lookup([dict(franchise_id=f'{i+1:04}',seed=str(16-i%16)) for i in range(32)])
        subject,body=m.gotw_message(2026,5,{'ADL':candidates,'FAFL':candidates},dict.fromkeys(history,seeds),history)
        self.assertIn('Week 5',subject)
        self.assertIn('Playoff Percentage Points Up For Grabs: 30.0 (#1 of 16)',body)
        self.assertIn('Team 1 (3-1 | #1 Elo: 1600 | Seed #16 | Streak: unavailable) vs. Team 2 (3-1 | #2 Elo: 1599 | Seed #15 | Streak: unavailable)',body)
        self.assertIn('30% playoff percentage-point swing, 20% average seed swing, 30% average Elo, and 20% Elo closeness.',body)
        self.assertIn('Playoff Seed Swing: 3.40 slots (#1 of 16) [Team 1 1.8/4.2; Team 2 3.0/4.0]',body)
        self.assertIn('[Team 1 70/50; Team 2 60/50]',body)
        self.assertIn('Seed averages count missed playoffs as seed 8.',body)
        expected=.3*(17-candidates[0]['impact_rank'])+.2*(17-candidates[0]['seed_rank'])+.2*(17-candidates[0]['draft_rank'])+.2*(17-candidates[0]['combined_rank'])+.1*(17-candidates[0]['difference_rank'])
        self.assertAlmostEqual(candidates[0]['selection_score'],expected)
        self.assertIn('Draft-Order Swing: 3.00 slots (#1 of 16) [Team 1 12.0/10.0; Team 2 10.0/9.0]',body)
        self.assertEqual(body.count('Draft-Order Swing:'),16)
        _,fafl=m.gotw_candidates('FAFL',swing,elo,dict(franchise=franchises))
        self.assertNotIn('draft_rank',fafl[0])
        self.assertAlmostEqual(fafl[0]['selection_score'],.3*(17-fafl[0]['impact_rank'])+.2*(17-fafl[0]['seed_rank'])+.3*(17-fafl[0]['combined_rank'])+.2*(17-fafl[0]['difference_rank']))
        changed=copy.deepcopy(swing)
        for row in changed:row['combined_swing']='30'
        changed[-1]['combined_seed_swing']='6.5'
        equal_elo=[dict(row,elo='1500') for row in elo]
        _,reranked=m.gotw_candidates('ADL',changed,equal_elo,dict(franchise=franchises))
        self.assertEqual(reranked[0]['team_a'],'Team 31')
        self.assertIn('Average Elo: 1600 (#1 of 16)',body)
        self.assertNotIn('Combined Elo:',body)
        self.assertEqual(body.count('Blurb:'), 32)
        self.assertEqual(body.count('16. Team 31'), 2)
        self.assertNotIn('Rationale:',body)
        self.assertTrue(all(not line.endswith('.') for line in body.splitlines() if line.startswith('Blurb:')))
        self.assertIn('Week 4: KCC vs. IND',body)
        self.assertIn('2026 ADL Game of the Week Archive',body)
        self.assertIn('2026 FAFL Game of the Week Archive',body)
        self.assertLess(body.index('2026 ADL Game of the Week Archive'), body.index('1. Team 1'))
        self.assertIn('Features: NFC 0 | AFC 1',body)
        self.assertIn('Teams: IND 1, KCC 1',body)

    def test_quarter_opening_week_adds_preliminary_bonus_to_records(self):
        swing=[];elo=[];franchises=[];bonus=[]
        for i in range(32):
            name=f'Team {i+1}'
            elo.append(dict(week='6',franchise_name=name,elo=str(1600-i)))
            franchises.append(dict(id=f'{i+1:04}',h2hw='3',h2hl='3',h2ht='0'))
            bonus.append(dict(franchise_id=f'{i+1:04}',pred_q2_bonus_wins='1' if i == 0 else '.5' if i == 1 else '0'))
        for game in range(16):
            a=2*game;b=a+1
            swing.append(dict(season='2026',through_week='6',target_week='7',
                team_a_id=f'{a+1:04}',team_a=f'Team {a+1}',team_b_id=f'{b+1:04}',team_b=f'Team {b+1}',
                team_a_playoff_if_win='70',team_a_playoff_if_loss='50',team_b_playoff_if_win='60',team_b_playoff_if_loss='50',
                team_a_swing='20',team_b_swing='10',combined_swing='30',
                team_a_seed_if_win='2',team_a_seed_if_loss='3',team_b_seed_if_win='3',team_b_seed_if_loss='4',
                team_a_seed_swing='1',team_b_seed_swing='1',combined_seed_swing='2',
                team_a_draft_if_win='12',team_a_draft_if_loss='10',team_b_draft_if_win='10',team_b_draft_if_loss='9',combined_draft_swing='3'))
        week,candidates=m.gotw_candidates('ADL',swing,elo,dict(franchise=franchises),bonus)
        self.assertEqual(week,7)
        self.assertEqual(candidates[0]['a_record'],'4-3*')
        self.assertEqual(candidates[0]['b_record'],'3-3-1*')
        seeds={f'{i+1:04}':i%16+1 for i in range(32)}
        _,body=m.gotw_message(2026,7,{'ADL':candidates,'FAFL':candidates},dict.fromkeys(('ADL','FAFL'),seeds))
        self.assertIn('* Records include unofficial Q2 Bonus Game results.',body)

    def test_streak_counts_bonus_after_head_to_head(self):
        games = {(w, '0001'): {'result': r} for w, r in enumerate('LLLWW', 1)}
        for bonus in (dict(event='Q1', bonus_result='1.0'), dict(pred_q1_bonus_wins='1')):
            rows = [dict(franchise_id='0001', **bonus)]
            self.assertEqual(m.bonus_streak('0001', 3, games, rows), 'W1')
            self.assertEqual(m.bonus_streak('0001', 5, games, rows), 'W3')

    def test_published_game_of_week_is_parsed_from_homepage(self):
        html=b'<img alt="ADL Game of the Week, Week 6: Miami Dolphins at Houston Texans &mdash; Big game">'
        response=MagicMock(); response.__enter__.return_value.read.return_value=html
        with patch.object(m.urllib.request,'urlopen',return_value=response):
            self.assertEqual(m.published_gotw('ADL',2026),dict(
                season=2026,week=6,team_a='Miami Dolphins',team_b='Houston Texans'))

    def test_archive_counts_features_and_uses_mfl_franchise_order(self):
        lines='\n'.join(m.gotw_history_lines('ADL',m.GOTW_SEED['ADL']))
        self.assertIn('2026 ADL Game of the Week Archive',lines)
        self.assertIn('Features: NFC 1 | AFC 2',lines)
        self.assertIn('Teams: NOS 1, TBB 1, MIA 1, HOU 1, IND 1, KCC 1',lines)

    def test_homepage_timeout_is_retried_with_bounded_reads(self):
        response=MagicMock()
        response.__enter__.return_value.read.return_value=b'<img alt="ADL Game of the Week, Week 7: San Francisco 49ers at Philadelphia Eagles &mdash; Game">'
        with patch.object(m.urllib.request,'urlopen',side_effect=[TimeoutError('slow MFL'),response]) as fetch, patch.object(m.time,'sleep'):
            self.assertEqual(m.published_gotw('ADL',2026)['week'],7)
        self.assertEqual(fetch.call_count,2)
        self.assertTrue(all(call.kwargs['timeout']==15 for call in fetch.call_args_list))

    def test_complete_archive_does_not_depend_on_homepage(self):
        state={'gotw_history':copy.deepcopy(m.GOTW_SEED)}
        for league in m.LEAGUES:
            state['gotw_history'][league].append(dict(season=2026,week=7,team_a='San Francisco 49ers',team_b='Philadelphia Eagles'))
        with patch.object(m,'published_gotw',side_effect=TimeoutError('MFL unavailable')) as fetch:
            history=m.gotw_history(state,2026,7)
        fetch.assert_not_called()
        self.assertEqual(history['ADL'][-1]['week'],7)

    def test_upcoming_published_selection_is_preserved_but_not_shown_as_history(self):
        state={'gotw_history':copy.deepcopy(m.GOTW_SEED)}
        state['gotw_history']['ADL'].append(dict(season=2026,week=8,team_a='Buffalo Bills',team_b='Miami Dolphins'))
        with patch.object(m,'published_gotw',return_value=None):
            history=m.gotw_history(state,2026,6)
        self.assertEqual(history['ADL'][-1]['week'],6)
        self.assertEqual(state['gotw_history']['ADL'][-1]['week'],8)

    def test_failed_history_fetch_preserves_known_rows_and_labels_gap(self):
        state={'gotw_history':copy.deepcopy(m.GOTW_SEED)}
        with patch.object(m,'published_gotw',side_effect=TimeoutError('MFL unavailable')):
            history=m.gotw_history(state,2026,7)
        self.assertEqual([r['week'] for r in history['ADL']],[4,5,6])
        lines='\n'.join(m.gotw_history_lines('ADL',history['ADL'],7))
        self.assertIn('Archive incomplete: MFL selection unverified for Week 7.',lines)
        self.assertIn('verified selections only',lines)

    def test_history_is_deduplicated_by_league_and_week(self):
        state={'sent':{},'gotw_history':{'ADL':[dict(season=2026,week=6,team_a='Old',team_b='Value')]}}
        with patch.object(m,'published_gotw',side_effect=lambda league,season: None):
            history=m.gotw_history(state,2026,6)
        self.assertEqual([row['week'] for row in history['ADL']],[4,5,6])
        self.assertEqual(history['ADL'][-1]['team_a'],'Miami Dolphins')

    def test_game_of_week_uses_shadow_elo_when_official_export_is_stale(self):
        stale = [dict(week='5', franchise_name=f'Team {i}', elo='1500') for i in range(32)]
        current = [dict(week='6', franchise_name=f'Team {i}', elo='1500') for i in range(32)]
        with patch.object(m, 'csv_document', side_effect=[stale, current]):
            self.assertEqual(m.gotw_elo('example/repo', 6), current)

    def test_game_of_week_prefers_current_official_elo(self):
        current = [dict(week='6', franchise_name=f'Team {i}', elo='1500') for i in range(32)]
        with patch.object(m, 'csv_document', return_value=current) as rows:
            self.assertEqual(m.gotw_elo('example/repo', 6), current)
            rows.assert_called_once_with('example/repo', 'data/elo_ratings.csv')

    def test_week_17_only_selects_verified_super_bowl(self):
        teams = [dict(id=f'{i:04d}', name=f'Team {i}') for i in range(1, 33)]
        projections = [dict(season=2026, through_week=16, target_week=17,
                            franchise_id=t['id'], projected_points=200-i) for i,t in enumerate(teams)]
        elo = [dict(season=2026, week=16, franchise_name=t['name'], elo=1600-i)
               for i,t in enumerate(teams)]
        final = dict(week=17, category='championship', title='Super Bowl', teams=teams[-2:])
        other = dict(week=17, category='placement', title='2nd Place', teams=teams[:2])
        for league in ('ADL', 'FAFL'):
            bracket = dict(league=league, season=2026, completedWeek=16, games=[other, final])
            args = (league, 2026, 16, projections, elo, bracket, teams)
            result = m.postseason_gotw_candidates(*args)
            self.assertEqual([r['team_a_id'] for r in result], ['0031'])
            for games in ([other], [final, dict(final, teams=teams[:2])]):
                bracket['games'] = games
                with self.assertRaisesRegex(ValueError, 'exactly one Super Bowl'):
                    m.postseason_gotw_candidates(*args)

    def test_postseason_gotw_uses_four_factors_and_no_swing(self):
        teams = [dict(id=f'{i:04d}', name=f'Team {i}') for i in range(1, 33)]
        projections = [dict(season='2026', through_week='12', target_week='13',
                            franchise_id=t['id'], projected_points=str(p))
                       for t, p in zip(teams, [215, 213, 165, 185] + [180]*28)]
        elo = [dict(season='2026', week='12', franchise_name=t['name'], elo=e)
               for t, e in zip(teams, [1650, 1640, 1400, 1460] + [1500]*28)]
        bracket = dict(league='ADL', season=2026, completedWeek=12, games=[
            dict(week=13, teams=teams[2:4], combined_swing=999),
            dict(week=13, teams=teams[:2], combined_swing=0),
            dict(week=13, teams=teams[4:7]),
            dict(week=12, teams=teams[7:9]),
        ])
        ranked = m.postseason_gotw_candidates('ADL', 2026, 12, projections, elo, bracket, teams)
        self.assertEqual([r['selection_score'] for r in ranked], [2, 1])
        self.assertEqual(ranked[0]['team_a_id'], '0001')
        with self.assertRaises(ValueError):
            m.postseason_gotw_candidates('ADL', 2026, 12, projections[:-1], elo, bracket, teams)

    def test_week_13_template_omits_all_regular_season_swing_rows(self):
        row = dict(team_a='Team A', team_b='Team B', team_a_id='0001', team_b_id='0002',
                   a_record='9-3', b_record='8-4', a_elo_rank=1, b_elo_rank=2,
                   a_elo=1600, b_elo=1590, a_projected_points=200, b_projected_points=198,
                   blurb='A close matchup.')
        ranked = m.rank_postseason_gotw([row])
        candidates = dict(ADL=ranked, FAFL=ranked)
        seeds = {league: {'0001': 2, '0002': 7} for league in candidates}
        _, body = m.gotw_message(2027, 13, candidates, seeds)
        self.assertIn('25% combined Elo', body)
        self.assertIn('Projected Points: 200.0/198.0', body)
        for label in ('Playoff Percentage Points Up For Grabs:', 'Playoff Seed Swing:', 'Draft-Order Swing:'):
            self.assertNotIn(label, body)

    @patch.object(m, 'document', return_value=None)
    def test_game_of_week_is_sent_only_once(self, _):
        state={'sent': {'gotw:2026:5': {}}}
        with patch.object(m, 'csv_document') as csv_rows, patch.object(m, 'mfl'), \
                patch.object(m, 'gotw_candidates', return_value=(5, [])), patch.object(m, 'send_email') as send:
            csv_rows.side_effect = lambda repo, path: (
                [{'season':'2026','through_week':'4','target_week':'5'}]
                if path.endswith('playoff_swing.csv') else
                [dict(week='4', franchise_name=f'Team {i}', elo='1500') for i in range(32)]
            )
            self.assertFalse(m.maybe_send_gotw(state))
            send.assert_not_called()

    @patch.object(m, 'document', return_value=None)
    def test_missing_league_dispatches_calculation_only_repair(self, _):
        state={'sent': {}}
        swing=[{'season':'2026','through_week':'4','target_week':'5'}]
        elo=[{'week':'4','franchise_name':'Team 1','elo':'1500'}]
        def rows(repo, path):
            if 'ADL-' in repo: return swing if path.endswith('playoff_swing.csv') else elo
            return []
        with patch.object(m, 'csv_document', side_effect=rows), \
                patch.object(m, 'ensure_swing_refresh') as repair:
            self.assertFalse(m.maybe_send_gotw(state))
            repair.assert_called_once_with('FAFL', 4)

    @patch.object(m, 'document', return_value=None)
    def test_lagging_league_dispatches_only_that_repair(self, _):
        state={'sent': {}}
        def rows(repo, path):
            through = '4' if 'ADL-' in repo else '3'
            if path.endswith('playoff_swing.csv'):
                return [{'season':'2026','through_week':through,'target_week':str(int(through)+1)}]
            return [{'week':through,'franchise_name':'Team 1','elo':'1500'}]
        with patch.object(m, 'csv_document', side_effect=rows), \
                patch.object(m, 'ensure_swing_refresh') as repair:
            self.assertFalse(m.maybe_send_gotw(state))
            repair.assert_called_once_with('FAFL', 4)

    def test_active_repair_is_not_dispatched_twice(self):
        runs={'workflow_runs':[{'status':'in_progress','display_title':'FAFL manual preview'}]}
        with patch.object(m, 'orchestration_json', return_value=runs) as api:
            self.assertFalse(m.ensure_swing_refresh('FAFL', 4))
            self.assertEqual(api.call_count, 1)


if __name__ == '__main__':
    unittest.main()


class ReceiptRecovery(unittest.TestCase):
    def test_quota_reset_refreshes_every_input_but_plain_denial_stops(self):
        def forbidden(headers):
            return m.urllib.error.HTTPError('https://api.github.com/', 403, 'Forbidden', headers, None)
        with patch.dict(os.environ, GITHUB_REPOSITORY='fixture'), patch.object(m, 'document') as read, \
                patch.object(m.time, 'sleep') as wait:
            read.side_effect = [{'old': True}, forbidden({'Retry-After': '7'}), {}, {}, {}, {}, {'sent': {}}]
            receipts, state = m.completion_inputs()
            self.assertEqual(receipts['ADL']['preliminary'], {})
            wait.assert_called_once_with(7)
            read.cache_clear.assert_called_once()
            read.side_effect = forbidden({})
            with self.assertRaises(m.urllib.error.HTTPError):
                m.completion_inputs()
            wait.assert_called_once()


    def test_recheck_requires_initial_read_failure_default_mode_and_single_claim(self):
        import email_workflow_failures as f
        now = datetime.now(timezone.utc)
        stamp = (now - timedelta(minutes=5)).isoformat()
        run = dict(id=1, path=f.WEEKLY_MAIL_PATH, conclusion='failure', head_branch='main',
                   updated_at=stamp, created_at=stamp)
        job = dict(name='report', id=2, steps=[dict(name=f.WEEKLY_MAIL_STEP,
                   started_at=stamp, conclusion='failure')])
        flags = ['DRY_RUN: false', 'TARGET_LEAGUE:', 'TARGET_PROCESS:', 'RECIPIENT_OVERRIDE:',
                 'FORCE_RESEND: false', 'FORCE_GOTW: false']
        marker = 'Weekly receipt read denied before delivery.'
        state = {}
        with patch.dict(os.environ, PRIVATE_REPORT_TOKEN='fixture'), patch.object(f, 'save') as save, \
                patch.object(f.mail, 'completion_inputs') as verify, patch.object(f.subprocess, 'run') as call, \
                patch.object(reliability, 'fetch_job_log') as log:
            for rows in (flags, flags[1:] + [marker], flags + [marker], flags + [marker]):
                log.return_value = '\n'.join(stamp[:19] + 'Z ' + line for line in rows)
                f.weekly_mail_replacement(f.COMMISSIONER, run, [job], [run], now, repair_state=state)
                self.assertEqual(call.call_count, int(rows == flags + [marker]))
            verify.assert_called_once()
            save.assert_called_once()
            self.assertIn('dry_run=false', call.call_args.args[0])

    def test_preview_cannot_close_a_delivered_weekly_failure(self):
        import email_workflow_failures as f
        start = '2026-12-14T00:57:20Z'
        run = dict(id=1, path=f.WEEKLY_MAIL_PATH, conclusion='failure', head_branch='main',
                   updated_at=start, created_at=start)
        later = dict(run, id=2, conclusion='success', created_at='2026-12-14T01:23:43Z',
                     updated_at='2026-12-14T01:23:59Z', status='completed')
        def job(record):
            return dict(name='report', id=record['id'], conclusion=record['conclusion'], steps=[
                dict(name=f.WEEKLY_MAIL_STEP, started_at=record['created_at'], conclusion=record['conclusion'])])
        def log(repo, job_id):
            dry = job_id == 2 and preview
            flags = ['DRY_RUN: ' + str(dry).lower(), 'TARGET_LEAGUE:', 'TARGET_PROCESS:',
                     'RECIPIENT_OVERRIDE:', 'FORCE_RESEND: false', 'FORCE_GOTW: false']
            rows = [f'{league} {process}: report already sent' for league in ('ADL', 'FAFL')
                    for process in ('preliminary', 'corrections')]
            return '\n'.join(later['updated_at'] + ' ' + line for line in flags + rows)
        with patch.object(reliability, 'fetch_job_log', side_effect=log), \
                patch.object(f, 'jobs', return_value=[job(later)]):
            for preview in (True, False):
                result = f.verified_recovery(f.COMMISSIONER, run, [job(run)], [later])
                self.assertEqual(result, None if preview else later)

class ScoringAuditTest(unittest.TestCase):
    def test_advisory_only_and_revision_bound(self):
        row=dict(name='Carter, Jalen',id='16233',official=33.6,calculated=36.6,difference=3)
        report=dict(version=1,checked=10,available=11,differences=[row],digest='abc')
        receipt=dict(player_score_digest='abc',scoring_audit=report)
        body='\n'.join(m.scoring_audit_lines(receipt))
        self.assertIn('10 of 11',body)
        self.assertIn('official 33.6, event calculation 36.6 (+3.0)',body)
        for bad in [None,{},dict(report,digest='other'),dict(report,differences=[{}])]:
            self.assertIn('unavailable',m.scoring_audit_lines(dict(receipt,scoring_audit=bad))[0])

class CorrectionSummary(unittest.TestCase):
    def test_distinguish_stale_feed_from_missing_points(self):
        row=dict(id='14170', name='Bush, Devin',prior=5.5,raw=5.5,official=5.5,
                 corrected=8.5,changes=[['Passes Defended',0,1]])
        detail=dict(missingFromMFL=[row],eventFeedOnly=[],unexplained=[],unverifiedNotices=[])
        report=dict(version=1,digest='abc',checked=1,available=1,differences=[],reconciliation=detail)
        receipt=dict(player_score_digest='abc',scoring_audit=report)
        render=lambda: '\n'.join(m.scoring_audit_lines(receipt))
        self.assertIn('expected 8.5 (+3.0)',render())
        detail['eventFeedOnly'].append(row)
        self.assertIn('unavailable',render())
        detail['missingFromMFL'].clear()
        row['official']=8.5
        self.assertIn('raw event feed behind — 1',render())
        report['digest']='different'
        self.assertIn('unavailable',render())
