import copy
import io
import base64
import json
from datetime import datetime, timezone
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / 'scripts'))
import account_failure_coverage as catalog
import email_workflow_failures as m


class AccountCoverage(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(m, 'read_gameday_health', return_value={'incidents': []}))
        self.enterContext(patch.object(m, 'check_gameday_direct'))

    def run_record(self, **changes):
        return dict(dict(id=42, workflow_id=123, path='.github/workflows/daily-values.yml',
            name='Daily values', display_title='Update values', event='schedule',
            head_branch='master', status='completed', conclusion='failure', run_attempt=1,
            created_at='2026-11-14T09:00:00Z', updated_at='2026-11-14T09:02:00Z',
            html_url='https://github.com/TheMathNinja/data/actions/runs/42'), **changes)

    def job(self, conclusion='failure'):
        return [dict(name='values', conclusion=conclusion,
                     steps=[dict(name='Refresh source data', conclusion=conclusion)])]

    def test_discovery_paginates_and_rejects_incomplete_or_foreign_inventory(self):
        repo=lambda name: dict(full_name='TheMathNinja/'+name, private=False, owner={'login':'TheMathNinja'})
        with patch.object(m.mail, 'get_json', side_effect=[[repo(str(i)) for i in range(100)], [repo('data')]]) as get:
            self.assertEqual(len(catalog.repositories(get)), 101)
            self.assertIn('page=2', get.call_args.args[0])
        for value in (None, {}, [], [dict(repo('data'), private=True)],
                      [dict(repo('data'), owner={'login':'someone-else'})]):
            with self.subTest(value=value), self.assertRaises(RuntimeError):
                catalog.repositories(lambda _: value)

    def test_unlisted_workflow_and_branch_have_stable_but_isolated_identity(self):
        old=self.run_record(_account_report=True)
        later=dict(old, id=43, display_title='A different commit title')
        self.assertEqual(m.incident_key('TheMathNinja/data', old), m.incident_key('TheMathNinja/data', later))
        self.assertNotEqual(m.incident_key('TheMathNinja/data', old),
                            m.incident_key('TheMathNinja/data', dict(later, head_branch='feature')))
        self.assertTrue(m.production(old))
        self.assertIsNone(m.production(self.run_record()))

    def test_recovery_requires_same_workflow_branch_and_actual_failed_work(self):
        old=self.run_record(_account_report=True)
        later=self.run_record(id=43, conclusion='success', display_title='Manual repair',
            created_at='2026-11-15T09:00:00Z', updated_at='2026-11-15T09:02:00Z')
        with patch.object(m, 'jobs', return_value=self.job('success')):
            self.assertEqual(m.verified_recovery('TheMathNinja/data', old, self.job(), [later])['id'],43)
            for change in ({'workflow_id':999}, {'head_branch':'feature'}, {'conclusion':'failure'}):
                self.assertIsNone(m.verified_recovery('TheMathNinja/data', old, self.job(), [dict(later,**change)]))
        for job in (self.job('skipped'), [], [dict(name='values',conclusion='success',steps=[])]):
            with patch.object(m, 'jobs', return_value=job):
                self.assertIsNone(m.verified_recovery('TheMathNinja/data', old, self.job(), [later]))
        with patch.object(m, 'jobs', side_effect=RuntimeError('unavailable')):
            self.assertIsNone(m.verified_recovery('TheMathNinja/data', old, self.job(), [later]))

    def test_repeated_issue_is_one_email_independent_step_and_recurrence_still_alert(self):
        repo='TheMathNinja/data';old=self.run_record(_account_report=True)
        failed=['values: Refresh source data'];scope=m.incident_scope(repo,old)
        state={'sent':{'first':dict(incident_key=m.incident_key(repo,old),scope=scope,
            failed_steps=failed,affected_jobs={'values':'failure'},failed_at=old['updated_at'])}}
        retry=dict(old,id=43,display_title='Another title',updated_at='2026-11-15T10:00:00Z')
        self.assertEqual(m.unreported_steps(state,repo,retry,[],failed)[1],[])
        self.assertEqual(m.unreported_steps(state,repo,retry,[],['publish: Upload data'])[1],['publish: Upload data'])
        success=dict(old,id=44,conclusion='success',updated_at='2026-11-15T09:00:00Z')
        with patch.object(m,'jobs',return_value=self.job('success')):
            self.assertEqual(m.unreported_steps(state,repo,retry,[success],failed)[1],failed)

    def test_generic_validation_recovery_does_not_require_optional_publication(self):
        old=self.run_record(_account_report=True)
        later=self.run_record(id=43,conclusion='success',created_at='2026-11-15T09:00:00Z',updated_at='2026-11-15T09:02:00Z')
        failed=self.job();failed[0]['steps'].append(dict(name='Optional manual publication',conclusion='skipped'))
        passed=self.job('success');passed[0]['steps'].append(dict(name='Optional manual publication',conclusion='skipped'))
        with patch.object(m,'jobs',return_value=passed):
            self.assertIsNotNone(m.verified_recovery('TheMathNinja/data',old,failed,[later]))
            core=dict(old,_account_report=False,head_branch='main',event='schedule',path='refresh.yml',display_title='Recurring refresh')
            newer=dict(core,id=43,conclusion='success',created_at=later['created_at'],updated_at=later['updated_at'])
            self.assertIsNone(m.verified_recovery(m.REPOS[1],core,failed,[newer]))

    def test_watch_recovery_requires_the_score_step_in_both_reporting_paths(self):
        old = self.run_record(_account_report=True, head_branch='main',
                              path='.github/workflows/live_bonus_watch.yml', conclusion='cancelled')
        later = dict(old, id=43, conclusion='success', created_at='2026-11-14T10:00:00Z',
                     updated_at='2026-11-14T11:03:00Z')
        repeat = dict(old, id=44, created_at='2026-11-14T12:00:00Z', updated_at='2026-11-14T12:02:00Z')
        for repo in (m.DAILY_REPO, m.FAFL_REPO):
            for result in ('skipped', None, 'success'):
                steps = [dict(name='Select football season including January playoffs', conclusion='success')]
                if result:
                    steps.append(dict(name='Refresh public MFL live scores', conclusion=result))
                completed = [dict(name='watch', conclusion='success', steps=steps)]
                entry = dict(failed_at=old['updated_at'], failed_steps=['Workflow ended with cancelled'])
                with self.subTest(repo=repo, result=result), patch.object(m, 'jobs', return_value=completed):
                    self.assertEqual(bool(m.verified_recovery(repo, old, [], [later])), result == 'success')
                    self.assertEqual(m.entry_recovered(repo, repeat, entry, [later]), result == 'success')
                    self.assertEqual('resolved_at' in entry, result == 'success')

    def test_cancelled_queued_watch_requires_fresh_real_publication_not_an_active_job(self):
        now=datetime(2026,11,16,5,10,tzinfo=timezone.utc)
        run=self.run_record(path='.github/workflows/live_bonus_watch.yml',conclusion='cancelled')
        snapshot=dict(league='ADL',season=2026,week=10,fetchedAt='2026-11-16T05:09:00Z',
            source='MFL fresh live raw stats with liveScoring fallback',teams=[{'id':str(i)} for i in range(32)])
        def check(value=snapshot, **changes):
            item={'content':base64.b64encode(json.dumps(value).encode()).decode()}
            def api(repo,path):
                return {'object':{'sha':'pinned-head'}} if path.startswith('git/ref/') else item
            return catalog.recovered_live_watch_cancellation('TheMathNinja/ADL-GM-Dashboard',dict(run,**changes),[],api,now)
        self.assertTrue(check())
        for value in (dict(snapshot,league='FAFL'),dict(snapshot,teams=[]),
                      dict(snapshot,fetchedAt='2026-11-16T04:00:00Z'),dict(snapshot,fetchedAt='2026-11-16T05:11:00Z')):
            self.assertFalse(check(value))
        self.assertFalse(check(conclusion='failure'))
        self.assertFalse(catalog.recovered_live_watch_cancellation('TheMathNinja/ADL-GM-Dashboard',run,self.job(),lambda *_: None,now))
        def large_api(repo,path):
            if path.startswith('git/ref/'):
                return {'object':{'sha':'pinned-head'}}
            if path == 'contents/live.json?ref=pinned-head':
                return {'encoding':'none','sha':'exact-large-blob'}
            self.assertEqual(path,'git/blobs/exact-large-blob')
            return {'content':base64.b64encode(json.dumps(snapshot).encode()).decode()}
        self.assertTrue(catalog.recovered_live_watch_cancellation('TheMathNinja/ADL-GM-Dashboard',run,[],large_api,now))

    def test_queued_schedule_replaced_by_verified_live_scoring_with_cached_inputs(self):
        now = datetime(2026, 12, 25, 3, 30, tzinfo=timezone.utc)
        run = self.run_record(path='.github/workflows/live_bonus_watch.yml', conclusion='cancelled',
                              head_branch='main', updated_at='2026-12-25T03:22:08Z')
        fetched = '2026-12-25T03:28:08Z'
        generated = '2026-12-24T19:57:28Z'
        index = dict(league='FAFL', season=2026, currentWeek=16, generatedAt=generated)
        teams = [dict(id=f'{i:04d}', score=3, projectedScore=5, starters=[dict(id='p',score=3,liveProjection=5)],
                      liveMatchups={}, opponentIds=[]) for i in range(1, 33)]
        for i in range(2):
            other = teams[1-i]['id']
            teams[i].update(postseasonWin=.5, opponentIds=[other], liveMatchups={other:dict(win=.5,tie=0,loss=.5)})
        current = dict(league='FAFL', season=2026, week=16, sourceWeek=16, fetchedAt=fetched,
                       source='MFL live scores with cached forecast inputs', teams=teams,
                       inputsAsOf='2026-12-25T03:18:17Z', publicationGeneratedAt=generated,
                       liveProbabilityModel={'id':'fixture'}, clockDiagnostics={'mflCheckedAt':fetched})
        def check(snapshot=current, publication=index, record=run, jobs=None):
            def api(repo, path):
                if path == 'git/ref/heads/live-bonus-watch':
                    return {'object':{'sha':'head'}}
                data = {'contents/live.json?ref=head':snapshot,
                        'contents/docs/bonus-games/matchups/index.json?ref=main':publication}[path]
                return {'content':base64.b64encode(json.dumps(data).encode()).decode()}
            return catalog.recovered_live_watch_cancellation(
                'TheMathNinja/FAFL-GM-Dashboard',record,jobs or [],api,now)
        self.assertTrue(check())
        for change in (dict(source='unknown'), dict(sourceWeek=15), dict(league='ADL'),
                       dict(clockDiagnostics={}), dict(inputsAsOf='2026-12-25T01:00:00Z'),
                       dict(liveProbabilityModel=None), dict(forecastsPending=True),
                       dict(liveProbabilityUnavailable=True), dict(teams=teams[:-1]),
                       dict(teams=[dict(t,postseasonWin=None) for t in teams])):
            self.assertFalse(check(dict(current,**change)))
        for change in (dict(score=float('nan')), dict(projectedScore=1), dict(liveMatchups={}),
                       dict(id='0002'), dict(starters=[]), dict(liveMatchups={'0002':dict(win=1,tie=0,loss=0)})):
            self.assertFalse(check(dict(current,teams=[dict(teams[0],**change)]+teams[1:])))
        for change in (dict(currentWeek=15),dict(league='ADL'),dict(generatedAt=fetched)):
            self.assertFalse(check(publication=dict(index,**change)))
        for change in (dict(event='workflow_dispatch'), dict(head_branch='test'), dict(conclusion='failure'),
                       dict(updated_at=fetched)):
            self.assertFalse(check(record=dict(run,**change)))
        self.assertFalse(check(jobs=self.job()))

    def invoke(self, state, discovery=None, run_reader=None, alert_owner=''):
        with patch.dict(os.environ, {'ACCOUNT_FAILURE_COVERAGE':'true','PRIVATE_FAILURE_REPORTING_SINCE':'',
                'GUARDIAN_ALERT_OWNER':alert_owner,'GUARDIAN_COVERAGE_RUNNER':'',
                'ACTIONS_BUDGET_MONITOR':'','CHI_FORECAST_REQUEST_MONITOR':'',
                'WEEKLY_REPORT_EMAIL_TO':m.OWNER,'GITHUB_REPOSITORY':m.COMMISSIONER}), \
             patch.object(sys,'argv',['report']),patch.object(m,'REPOS',[]),patch.object(m,'GUARDIAN','TheMathNinja/data'), \
             patch.object(catalog,'repositories',side_effect=discovery or (lambda _: ['TheMathNinja/data'])), \
             patch.object(m,'runs',side_effect=run_reader or (lambda _: [self.run_record()])), \
             patch.object(m,'jobs',return_value=self.job()),patch.object(m,'failure_evidence',return_value=({}, {})), \
             patch.object(m.mail,'document',return_value=state),patch.object(m,'save'), \
             patch.object(m.mail,'deliver_once',side_effect=lambda s,k,send,persist: send()), \
             patch.object(m.mail,'send_email') as send:
            m.main()
            return send.call_count

    def test_full_scan_delivers_once_and_records_inventory_health(self):
        state={'sent':{},'checked':{}}
        self.assertEqual(self.invoke(state),1)
        self.assertEqual(self.invoke(state),0)
        self.assertEqual(state['accountCoverage']['repositories'],['TheMathNinja/data'])
        self.assertTrue(state['healthyAt'])

    def test_required_guardian_delivery_precedes_extended_account_scan(self):
        order=[]
        item={'content':base64.b64encode(b'{"alertOwner":"commissioner-v1"}').decode()}
        with patch.object(m,'api',return_value=item),patch.object(m,'validate_coverage'), \
             patch.object(m,'report_missing_checks',side_effect=lambda *_: order.append('guardian')):
            self.invoke({'sent':{},'checked':{}},alert_owner='commissioner-v1',
                discovery=lambda _: order.append('inventory') or ['TheMathNinja/data'])
        self.assertEqual(order,['guardian','inventory'])

    def test_discovery_and_repository_errors_cannot_claim_healthy_coverage(self):
        for kwargs in ({'discovery':lambda _: (_ for _ in ()).throw(RuntimeError('inventory unavailable'))},
                       {'run_reader':lambda _: (_ for _ in ()).throw(RuntimeError('runs unavailable'))}):
            state={'sent':{},'checked':{}}
            with self.assertRaises(RuntimeError):
                self.invoke(state,**kwargs)
            self.assertNotIn('healthyAt',state)

    def test_all_branch_scan_is_only_enabled_with_account_coverage(self):
        for enabled in ('true',''):
            with patch.dict(os.environ,{'ACCOUNT_FAILURE_COVERAGE':enabled}), \
                 patch.object(m,'api',return_value={'workflow_runs':[]}) as api:
                list(m.runs('TheMathNinja/data'))
            self.assertEqual('branch=main' in api.call_args.args[1],enabled!='true')

    def test_only_completed_exact_attempt_job_evidence_is_reused(self):
        m.COMPLETED_JOB_EVIDENCE.clear()
        run=self.run_record()
        jobs=[dict(self.job('success')[0],status='completed')]
        with patch.object(m,'api',return_value={'jobs':jobs}) as api:
            m.jobs('TheMathNinja/data',run);m.jobs('TheMathNinja/data',run)
            self.assertEqual(api.call_count,1)
            m.jobs('TheMathNinja/data',dict(run,run_attempt=2))
            self.assertEqual(api.call_count,2)
            m.jobs('TheMathNinja/data',dict(run,status='in_progress'))
            self.assertEqual(api.call_count,3)
        m.COMPLETED_JOB_EVIDENCE.clear()

    def test_account_reads_use_existing_cross_repository_credential_not_job_quota(self):
        with patch.dict(os.environ,{'ACCOUNT_FAILURE_COVERAGE':'true','PRIVATE_REPORT_TOKEN':'test-existing-token'}), \
             patch.object(m.urllib.request,'urlopen',return_value=io.BytesIO(b'{}')) as request:
            self.assertEqual(m.api('TheMathNinja/data','actions/runs'),{})
            self.assertEqual(request.call_args.args[0].get_header('Authorization'),'Bearer test-existing-token')
        with patch.dict(os.environ,{'ACCOUNT_FAILURE_COVERAGE':'true','PRIVATE_REPORT_TOKEN':''}), \
             patch.object(m.urllib.request,'urlopen') as request:
            with self.assertRaises(RuntimeError):
                m.api('TheMathNinja/data','actions/runs')
            request.assert_not_called()


if __name__ == '__main__':
    unittest.main()


class HistoryCoverage(unittest.TestCase):
    def test_atomic_history_repair(self):
        complete = {'total_count': 2, 'workflow_runs': [{'id': 2}, {'id': 1}]}
        for ids in ([2], [2, 2]):
            partial = {'total_count': 2, 'workflow_runs': [{'id': i} for i in ids]}
            with patch.object(m.mail.time, 'sleep'), patch.object(m, 'api', side_effect=[partial, complete]) as read:
                self.assertEqual(list(m.runs(m.GUARDIAN)), complete['workflow_runs'])
                self.assertEqual(len({c.args[1].split('created=')[1] for c in read.call_args_list}), 1)
        with patch.object(m, 'api', side_effect=RuntimeError('denied')) as read:
            with self.assertRaises(RuntimeError):
                list(m.runs(m.GUARDIAN))
            self.assertEqual(read.call_count, 1)

    def test_splits_capped_search_newest_first_without_boundary_gap(self):
        results = [{'total_count': 2500, 'workflow_runs': []},
                   {'total_count': 1, 'workflow_runs': [{'id': 2}]},
                   {'total_count': 1, 'workflow_runs': [{'id': 1}]}]
        with patch.object(m, 'api', side_effect=results) as read:
            self.assertEqual([r['id'] for r in m.runs(m.COMMISSIONER)], [2, 1])
        bounds = [call.args[1].split('created=')[1].split('..') for call in read.call_args_list]
        self.assertEqual(bounds[0], [bounds[2][0], bounds[1][1]])
        self.assertEqual(m.gameday_time(bounds[1][0]) - m.gameday_time(bounds[2][1]), m.timedelta(seconds=1))

    def test_short_page_does_not_stamp_coverage(self):
        with patch.object(m, 'api', return_value={'total_count': 2, 'workflow_runs': [{'id': 1}]}):
            with self.assertRaises(RuntimeError):
                list(m.runs(m.COMMISSIONER))

    def test_verified_success_expires_on_retry_status_change_or_window_exit(self):
        run = dict(id=7, run_attempt=1, updated_at='stamp', status='completed', conclusion='success')
        for changes in [dict(run_attempt=2), dict(updated_at='later'), dict(conclusion='failure'),
                        dict(status='in_progress'), None]:
            state = {}
            m.recent_successes(state, 'repo', [])['7:1'] = 'stamp'
            self.assertEqual(m.recent_successes(state, 'repo', [run]), {'7:1': 'stamp'})
            self.assertEqual(m.recent_successes(state, 'other', [run]), {})
            self.assertEqual(m.recent_successes(state, 'repo', [] if changes is None else [dict(run, **changes)]), {})
