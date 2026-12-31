import sys, unittest
from pathlib import Path
from unittest.mock import patch
from datetime import datetime, timezone, timedelta
sys.path.insert(0,str(Path(__file__).parents[1]/'scripts'))
import email_workflow_failures as m

class Digest(unittest.TestCase):
    def test_receipt(self):
        now=datetime(2026,12,25,14,tzinfo=timezone.utc)
        batch={f'TheMathNinja/{lg}-GM-Dashboard:123:1':
               dict(failed_at='2026-12-25T07:00:00Z',failed_steps=['refresh: test'])
               for lg in ('ADL','FAFL')}
        state=dict(sent={},checked={})
        with patch.object(m,'save'),patch.object(m.mail,'send_email') as send:
            m.routine_digest(state,batch,now-timedelta(seconds=1),False,[])
            m.routine_digest(state,batch,now,True,[])
            send.assert_not_called()
            m.routine_digest(state,batch,now,False,[])
            self.assertEqual(set(state['sent']),set(batch))
            m.routine_digest(state,batch,now,False,[])
            send.assert_called_once()
            self.assertEqual(send.call_args.args[1].count('https://github.com/'),2)
    def test_ambiguous(self):
        now=datetime(2026,7,25,13,tzinfo=timezone.utc)
        state=dict(sent={},checked={'resolved':True})
        entry=dict(failed_at='2026-07-25T05:00:00Z',failed_steps=['refresh: test'])
        errors=[]
        with patch.object(m,'save'),patch.object(m.mail,'send_email',side_effect=TimeoutError) as send:
            for day in (0,1):
                m.routine_digest(state,{'resolved':entry,'a:2:1':entry},now+timedelta(days=day),False,errors)
            send.assert_called_once()
            self.assertFalse(state['sent'])
            self.assertEqual(len(errors),2)
    def test_scope(self):
        run=dict(event='schedule',head_branch='main',conclusion='failure',path='.github/workflows/refresh_matchup_editorial.yml')
        for league in ('ADL','FAFL'):
            repo='TheMathNinja/'+league+'-GM-Dashboard'
            steps=['refresh: Refresh official Game of the Week and archived stakes']
            self.assertTrue(m.routine_candidate(repo,run,steps))
            self.assertFalse(m.routine_candidate(repo,run,steps+['monitor']))
            self.assertFalse(m.routine_candidate(repo,dict(run,event='workflow_dispatch'),steps))
            self.assertFalse(m.routine_candidate(m.GUARDIAN,run,steps))
    def test_model_only(self):
        run=dict(event='push',head_branch='main',conclusion='failure',path='.github/workflows/model_contract_preflight.yml')
        self.assertTrue(m.routine_candidate(m.GUARDIAN,run,['compatibility: Build the current model without publishing or modifying league data']))
        self.assertFalse(m.routine_candidate(m.GUARDIAN,run,['guardian: Run npm run check']))

    def test_chi_schedule_only(self):
        repo='TheMathNinja/ADL-GM-Dashboard'
        run=dict(event='schedule',head_branch='main',conclusion='failure',path='.github/workflows/refresh_chi_play_probability.yml',updated_at='2026-12-27T03:52:55Z')
        steps=['refresh: Refresh the private snapshot']
        self.assertTrue(m.routine_candidate(repo,run,steps))
        self.assertFalse(m.routine_candidate(repo,dict(run,event='workflow_dispatch'),steps))
        self.assertFalse(m.routine_candidate(repo,run,steps+['guardian']))
        for minutes in (18,74,75):
            self.assertEqual(m.routine_investigation_pending(repo,run,steps,m.gameday_time(run['updated_at'])+timedelta(minutes=minutes)),minutes<75)

class Outage(unittest.TestCase):
    def test_related_only_and_keep_every_link(self):
        code=m.fingerprint(['mfl_budget.CoordinationError: MFL coordinator unavailable; request withheld'])
        batch={}
        for i,(league,minute,cause) in enumerate([('ADL',0,code),('FAFL',14,code),('ADL',16,code),('FAFL',10,'unclassified')]):
            batch[f'TheMathNinja/{league}-GM-Dashboard:{100+i}:1']=dict(
                failed_at=f'2026-12-25T07:{minute:02d}:00Z',failed_steps=['refresh: test'],
                incident_key=str(i),cause_codes={'refresh':cause})
        state=dict(sent={},checked={})
        with patch.object(m,'save'),patch.object(m.mail,'send_email') as send:
            m.routine_digest(state,batch,datetime(2026,12,25,14,tzinfo=timezone.utc),False,[])
            body=send.call_args.args[1]
            self.assertIn('2 checks reported the same MFL coordinator error',body)
            for i in range(4):
                self.assertEqual(body.count(f'/runs/{100+i}/attempts/1'),1)
            self.assertEqual(set(state['sent']),set(batch))

class OfflineInvestigation(unittest.TestCase):
    run_info = dict(id=52437959866, event='workflow_dispatch', head_branch='main',
                    path='.github/workflows/private-investigation.yml', conclusion='failure',
                    updated_at='2026-12-29T03:03:57Z')
    failed = ['investigate: Investigate offline and prepare a private candidate']
    curl = 'curl: (22) The requested URL returned error: 502'
    exit22 = '##[error]Process completed with exit code 22.'

    def evidence(self, *lines):
        job = dict(id=162213623743, name='investigate', conclusion='failure')
        with patch.object(m.subprocess, 'run') as command:
            command.return_value.stdout = ''.join(
                f'investigate\tstep\t2026-12-29T03:03:54.8237562Z {line}\n' for line in lines)
            return m.failure_evidence(m.GUARDIAN, self.run_info, [job])

    def test_offline_download_waits_then_goes_to_digest(self):
        codes, diagnoses = self.evidence(self.curl, self.curl, self.exit22)
        self.assertEqual(codes, {'investigate': 'investigation-download-transient'})
        self.assertEqual(diagnoses['investigate'], 'unclassified')  # no private replay
        args = (m.GUARDIAN, self.run_info, self.failed)
        end = m.gameday_time(self.run_info['updated_at'])
        for minutes, expected in [(15, True), (74, True), (75, False)]:
            self.assertEqual(m.routine_investigation_pending(*args, end+timedelta(minutes=minutes), codes), expected)
        self.assertTrue(m.routine_candidate(*args, codes))
        self.assertFalse(m.routine_candidate(*args, None))
        self.assertFalse(m.routine_candidate(m.GUARDIAN, self.run_info, self.failed+['other'], codes))
        for change in [dict(path='.github/workflows/guardian.yml'),dict(head_branch='test'),dict(event='push')]:
            self.assertFalse(m.routine_candidate(m.GUARDIAN, dict(self.run_info, **change), self.failed, codes))

    def test_uncertain_or_other_errors_keep_normal_alert(self):
        for lines in [(), (self.curl,), (self.curl.replace('502','403'), self.exit22),
                      (self.curl,'model.gguf: FAILED', self.exit22),
                      ('Error: other', self.curl, self.exit22),
                      (self.curl, self.exit22.replace('22.', '1.'))]:
            codes, _ = self.evidence(*lines)
            self.assertNotEqual(codes.get('investigate'), 'investigation-download-transient')

class RosterDigest(unittest.TestCase):
    def test_coordinator_outage_explains_ext_impact(self):
        key='TheMathNinja/ADL-GM-Dashboard:52274690867:1'
        entry=dict(failed_at='2026-12-28T10:21:47Z',
                   failed_steps=['compare: Run python3 scripts/check_ext_rosters.py'],
                   cause_codes={'compare':m.fingerprint(['mfl_budget.CoordinationError: MFL coordinator unavailable; request withheld'])})
        with patch.object(m,'save'),patch.object(m.mail,'send_email') as send:
            m.routine_digest(dict(sent={},checked={}),{key:entry},datetime(2026,12,28,14,11,tzinfo=timezone.utc),False,[])
            body=send.call_args.args[1]
            self.assertIn('EXT Calculator',body)
            self.assertIn('coordinator unavailable',body)
            self.assertIn('/52274690867/attempts/1',body)

class PagesGrace(unittest.TestCase):
    def test_verifier_only(self):
        run=dict(name='Verify GM Dashboard on Pages',head_branch='main',event='workflow_dispatch',
                 conclusion='failure',path=m.GM_DASHBOARD_DEPLOY_PATH,updated_at='2026-12-31T04:00:00Z')
        steps=['verify: Run python3 scripts/verify_ext_pages.py --war']
        end=m.gameday_time(run['updated_at'])
        self.assertTrue(m.routine_investigation_pending(m.DAILY_REPO,run,steps,end+timedelta(minutes=74)))
        self.assertFalse(m.routine_investigation_pending(m.DAILY_REPO,run,steps,end+timedelta(minutes=75)))
        for other in [steps+['guardian: check'],['deploy: Deploy reviewed dashboard snapshot'],['rebuild: Validate confirmed EXT score rebuild offline']]:
            self.assertFalse(m.routine_candidate(m.DAILY_REPO,run,other))

class SharedDigest(unittest.TestCase):
    def test_dec30_distinct_causes_preserved(self):
        batch={}
        for number,hour,reason in [(52530669015,'13','Shared rollover did not verify full player coverage'),
                                  (52596965356,'19','Shared publication is stale or inconsistent'),
                                  (52679950325,'23','Shared publication is stale or inconsistent')]:
            batch[f'{m.DAILY_REPO}:{number}:1']=dict(incident_key='shared',
                failed_at=f'2026-12-29T{hour}:00:00Z',repair_disposition='no_safe_retry',
                failed_steps=['refresh: Refresh the private snapshot'],
                cause_codes={'refresh':m.fingerprint(['RuntimeError: '+reason])})
        state=dict(sent={},checked={})
        with patch.object(m,'save'),patch.object(m.mail,'send_email') as send:
            m.routine_digest(state,batch,datetime(2026,12,30,14,12,tzinfo=timezone.utc),False,[])
            subject,body=send.call_args.args[:2]
            self.assertIn('ADL and FAFL',subject)
            self.assertIn('play probabilities',subject)
            for phrase in ('every targeted player','two shared views','2 failed runs','official injury reports',
                           'could not safely rerun','52530669015','52679950325','06:00 PM ET'):
                self.assertIn(phrase,body)
            self.assertNotIn('private snapshot',body)
            self.assertEqual(body.count('official injury reports'),1)
            self.assertEqual(body.count('https://github.com/'),2)
            self.assertEqual(set(state['sent']),set(batch))
