import copy,json,sys,unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parents[1]/'scripts'))
import fafl_inactivity as m
from unittest.mock import Mock,patch

class InactivityTests(unittest.TestCase):
    def test_state_save_conflict_retries_only_unchanged_state(self):
        def item(state,sha='old'):
            return {'sha':sha,'content':m.base64.b64encode(json.dumps(state).encode()).decode()}
        conflict=m.urllib.error.HTTPError('url',409,'Conflict',{},None)
        api=Mock(side_effect=[item({}),conflict,item({},'fresh'),{}])
        m.save_watch_state({'checked':'now'},'owner/repo',api,sleep=Mock())
        self.assertEqual(api.call_args.args[1]['sha'],'fresh')
        api=Mock(side_effect=[item({}),conflict,item({'receipt':'another worker'})])
        with self.assertRaisesRegex(RuntimeError,'changed concurrently'):
            m.save_watch_state({'checked':'now'},'owner/repo',api,sleep=Mock())
        self.assertEqual(api.call_count,3)

    def test_state_save_recognizes_accepted_write_and_bounds_conflicts(self):
        def item(state):return {'sha':'sha','content':m.base64.b64encode(json.dumps(state).encode()).decode()}
        conflict=m.urllib.error.HTTPError('url',409,'Conflict',{},None)
        api=Mock(side_effect=[item({}),conflict,item({'checked':'now'})])
        m.save_watch_state({'checked':'now'},'owner/repo',api,sleep=Mock())
        self.assertEqual(api.call_count,3)
        api=Mock(side_effect=[item({}),conflict]*4)
        with self.assertRaises(m.urllib.error.HTTPError):
            m.save_watch_state({'checked':'now'},'owner/repo',api,sleep=Mock())
        self.assertEqual(api.call_count,8)

    def test_login_retries_connection_timeout_then_authenticates(self):
        response=Mock();response.__enter__=Mock(return_value=response);response.__exit__=Mock(return_value=False)
        response.read.return_value=b'<status MFL_USER_ID="session"/>'
        with patch.dict(m.os.environ,{'MFL_USERNAME':'test','MFL_PASSWORD':'secret'}),patch.object(m.urllib.request,'urlopen',side_effect=[m.urllib.error.URLError(TimeoutError('timed out')),response])as opened,patch.object(m.time,'sleep')as sleep:
            client=m.MFL();client.login()
        self.assertEqual(client.cookie,'session');self.assertEqual(opened.call_count,2);sleep.assert_called_once_with(2)

    def test_login_timeout_retries_are_bounded(self):
        with patch.dict(m.os.environ,{'MFL_USERNAME':'test','MFL_PASSWORD':'secret'}),patch.object(m.urllib.request,'urlopen',side_effect=TimeoutError('timed out'))as opened,patch.object(m.time,'sleep')as sleep:
            with self.assertRaises(TimeoutError):m.MFL().login()
        self.assertEqual(opened.call_count,3);self.assertEqual([c.args[0]for c in sleep.call_args_list],[2,4])

    def test_login_auth_failure_and_unsafe_posts_are_not_retried(self):
        forbidden=m.urllib.error.HTTPError('https://example.test',403,'Forbidden',{},None)
        with patch.object(m.urllib.request,'urlopen',side_effect=forbidden)as opened,patch.object(m.time,'sleep')as sleep:
            with self.assertRaises(m.urllib.error.HTTPError):m.MFL().read('https://example.test',{'password':'secret'},retry_safe=True)
            self.assertEqual(opened.call_count,1);sleep.assert_not_called()
        with patch.object(m.urllib.request,'urlopen',side_effect=TimeoutError('timed out'))as opened,patch.object(m.time,'sleep')as sleep:
            with self.assertRaises(TimeoutError):m.MFL().read('https://example.test',{'write':'yes'})
            self.assertEqual(opened.call_count,1);sleep.assert_not_called()

    def test_league_export_recovers_after_two_handshake_timeouts(self):
        timeout=m.urllib.error.URLError(TimeoutError('TLS handshake timed out'))
        response=Mock()
        response.__enter__=Mock(return_value=response)
        response.__exit__=Mock(return_value=False)
        response.read.return_value=b'{"league":{"franchises":{}}}'
        with patch.object(m.urllib.request,'urlopen',side_effect=[timeout,timeout,response])as opened,patch.object(m.time,'sleep')as sleep:
            self.assertEqual(m.MFL().export('league'),{'franchises':{}})
        self.assertEqual([call.kwargs['timeout']for call in opened.call_args_list],[12,16,20])
        self.assertEqual([call.args[0]for call in sleep.call_args_list],[1,2,4])

    def test_league_export_persistent_timeout_and_permanent_errors_fail_closed(self):
        timeout=m.urllib.error.URLError(TimeoutError('TLS handshake timed out'))
        denied=m.urllib.error.HTTPError('https://example.test',403,'Forbidden',{},None)
        certificate=m.urllib.error.URLError(m.ssl.SSLCertVerificationError('invalid certificate'))
        for error,attempts in ((timeout,3),(denied,1),(certificate,1)):
            with self.subTest(error=error),patch.object(m.urllib.request,'urlopen',side_effect=error)as opened,patch.object(m.time,'sleep'):
                with self.assertRaises(type(error)):m.MFL().export('league')
                self.assertEqual(opened.call_count,attempts)

    def setUp(self):
        self.now=datetime.fromisoformat('2026-10-30T00:00:00+00:00')
        self.f={'id':'0001','name':'Test Franchise','owner_name':'Test Owner','username':'owner','email':'owner@example.com','lastVisit':str(int((self.now-timedelta(hours=1)).timestamp()))}
        self.config={'season':2026,'lineup_tracking_from_week':8,'initial_auction':{'starts_at':None,'ends_at':None}}
        self.windows={1:{'first':self.now-timedelta(days=50),'close':self.now-timedelta(days=45)},8:{'first':self.now-timedelta(hours=1),'close':self.now+timedelta(days=4)},13:{'first':self.now+timedelta(days=60),'close':self.now+timedelta(days=65)}}
        self.lineups={8:{'0001':{'status':'submitted','submitted_at':m.iso(self.now-timedelta(minutes=30))}}}
    def run_check(self,state=None,now=None,bids=None):
        return m.evaluate(state or{},[self.f],self.lineups,self.windows,bids,self.config,now or self.now)
    def stale(self):self.f['lastVisit']=str(int((self.now-timedelta(days=7)).timestamp()))
    def test_final_lineup_audit_includes_13_but_no_postseason(self):
        schedule={'fullNflSchedule':{'nflSchedule':[
            {'week':w,'matchup':{'kickoff':str(int((self.now+timedelta(weeks=w-8)).timestamp()))}}
            for w in range(1,18)]}}
        self.windows=m.week_windows(schedule)
        self.assertEqual(set(self.windows),set(range(1,14)))
        self.lineups={13:{'0001':{'status':'missing'}}}
        state=self.run_check({'audited_weeks':list(range(8,13))},now=self.windows[13]['close']+timedelta(hours=1))
        self.assertIn(13,state['audited_weeks'])
        self.assertEqual([(i['rule'],i['episode']) for i in state['incidents'].values()],[('lineup',13)])

    def test_after_final_audit_no_mfl_or_delivery_for_either_trigger(self):
        import email_weekly_completion as mail
        for event in ('schedule','workflow_dispatch'):
            with patch.dict(m.os.environ,{'EVENT_NAME':event}),patch.object(sys,'argv',['watch']), \
                 patch.object(m,'STATE_PATH','data/fixture-absent.json'), \
                 patch.object(mail,'document',return_value={'audited_weeks':[13,14,15,16]}), \
                 patch.object(m,'MFL',side_effect=AssertionError('postseason login')), \
                 patch.object(mail,'send_email') as send,patch.object(m,'save_watch_state') as save:
                m.main()
                send.assert_not_called()
                save.assert_not_called()

    def test_seven_days_exact_threshold_and_no_early_violation(self):
        self.f['lastVisit']=str(int((self.now-timedelta(days=7)+timedelta(seconds=1)).timestamp()))
        self.assertFalse(self.run_check()['incidents']);self.stale()
        self.assertEqual(len(self.run_check()['incidents']),1)
    def test_repeated_checks_are_one_incident_and_timer_waits_for_delivery(self):
        self.stale();first=self.run_check();again=self.run_check(first,self.now+timedelta(hours=8))
        self.assertEqual(len(again['incidents']),1);incident=next(iter(again['incidents'].values()))
        self.assertEqual(incident['count'],1);self.assertNotIn('deadline',incident)
    def test_login_recovers_and_new_episode_gets_another_warning_not_immediate_forfeiture(self):
        self.stale();state=self.run_check();self.f['lastVisit']=str(int(self.now.timestamp()))
        state=self.run_check(state,self.now+timedelta(seconds=1));self.assertEqual(next(iter(state['incidents'].values()))['status'],'resolved')
        state=self.run_check(state,self.now+timedelta(days=7));self.assertEqual(len(state['incidents']),2)
        self.assertTrue(any(i['count']==2 and i['status']=='pending_notice'for i in state['incidents'].values()))
    def test_overdue_requires_fresh_evidence_and_late_login_is_not_silently_cleared(self):
        self.stale();state=self.run_check();incident=next(iter(state['incidents'].values()));incident.update(status='watch',deadline=m.iso(self.now+timedelta(hours=120)))
        later=self.now+timedelta(hours=121);self.f['lastVisit']=''
        unknown=self.run_check(state,later);self.assertEqual(next(iter(unknown['incidents'].values()))['status'],'watch');self.assertTrue(unknown['coverage'])
        self.f['lastVisit']=str(int((later-timedelta(minutes=10)).timestamp()))
        late=self.run_check(state,later);self.assertEqual(next(iter(late['incidents'].values()))['status'],'resolved_late')
    def test_upcoming_missing_lineup_is_not_an_infraction(self):
        self.lineups[8]['0001']={'status':'missing','submitted_at':None}
        self.assertFalse(self.run_check()['incidents'])
    def test_completed_missing_lineup_is_one_infraction(self):
        self.lineups[8]['0001']={'status':'missing','submitted_at':None}
        state=self.run_check(now=self.now+timedelta(days=5));self.assertEqual(len(state['incidents']),1)
        again=self.run_check(state,self.now+timedelta(days=6));self.assertEqual(len(again['incidents']),1)
    def test_auction_and_lineup_counts_are_separate(self):
        self.config['initial_auction']={'starts_at':m.iso(self.now-timedelta(hours=24)),'ends_at':m.iso(self.now+timedelta(days=10))}
        state=self.run_check(bids=[]);self.assertEqual(next(iter(state['incidents'].values()))['rule'],'auction')
        self.lineups[8]['0001']={'status':'missing','submitted_at':None};self.config['initial_auction']={'starts_at':None,'ends_at':None}
        state=self.run_check(state,self.now+timedelta(days=5));lineup=next(i for i in state['incidents'].values()if i['rule']=='lineup')
        self.assertEqual(lineup['count'],1);self.assertNotEqual(lineup['status'],'review')
    def test_losing_auction_bid_resets_activity_and_unknown_history_does_not_accuse(self):
        self.config['initial_auction']={'starts_at':m.iso(self.now-timedelta(days=3)),'ends_at':m.iso(self.now+timedelta(days=3))}
        bid={'franchise':'0001','timestamp':str(int((self.now-timedelta(hours=1)).timestamp())),'type':'AUCTION_BID'}
        self.assertFalse(self.run_check(bids=[bid])['incidents'])
        unknown=self.run_check(bids=None);self.assertFalse(unknown['incidents']);self.assertTrue(unknown['coverage'])
    def test_initial_auction_inactive_has_no_retroactive_bid_check(self):
        self.assertFalse(self.run_check(bids=[])['incidents'])
    def test_second_same_rule_requires_review_even_if_rectified(self):
        self.lineups[8]['0001']={'status':'missing','submitted_at':None}
        state=self.run_check(now=self.now+timedelta(days=5));self.windows[9]={'first':self.now+timedelta(days=6),'close':self.now+timedelta(days=11)}
        self.lineups[9]={'0001':{'status':'missing','submitted_at':None}}
        state=self.run_check(state,self.now+timedelta(days=12));second=next(i for i in state['incidents'].values()if i['rule']=='lineup'and i['count']==2)
        self.assertEqual(second['status'],'review')
        self.lineups[13]={'0001':{'status':'submitted','submitted_at':m.iso(self.now+timedelta(days=12,minutes=1))}}
        state=self.run_check(state,self.now+timedelta(days=12,minutes=2));self.assertTrue(any(i['count']==2 and i['status']=='review'for i in state['incidents'].values()))
    def test_missing_source_is_unknown_not_a_violation(self):
        self.f['lastVisit']='0';self.lineups={}
        state=self.run_check(now=self.now+timedelta(days=5));self.assertFalse(state['incidents']);self.assertTrue(state['coverage'])
    def test_owner_replacement_does_not_inherit_old_counts(self):
        self.stale();state=self.run_check();self.f['username']='replacement'
        state=self.run_check(state,self.now+timedelta(hours=1));self.assertTrue(all(i['status']=='retired_owner'for i in state['incidents'].values()))
    def test_120_hours_is_elapsed_time_across_dst(self):
        issued=datetime.fromisoformat('2026-10-30T20:00:00+00:00');deadline=issued+timedelta(hours=120)
        self.assertEqual((deadline-issued).total_seconds(),432000)
        self.assertNotEqual(issued.astimezone(m.EASTERN).hour,deadline.astimezone(m.EASTERN).hour)
    def test_owner_warning_text_uses_correct_grace_and_repeat_policy(self):
        incident={'franchise':'Team','rule':'auction','count':1,'observed':'No bid'}
        _,body=m.owner_message(incident,m.iso(self.now+timedelta(hours=24)));self.assertIn('24 hours',body)
        incident.update(rule='lineup',episode=8);_,body=m.owner_message(incident,m.iso(self.now+timedelta(hours=120)));self.assertIn('120 hours',body)
        incident['count']=2;_,body=m.owner_message(incident,None);self.assertIn('without an additional warning period',body);self.assertNotIn('Rectification deadline',body)
    def test_commissioner_recipient_resolution_is_exact_and_owner_email_is_separate(self):
        commissioners=[dict(self.f,owner_name=name,email=email)for name,email in [('Mike Filicicchia','m@example.com'),('Russ Mataya','r@example.com'),('Tim Shields','t@example.com')]]
        self.assertEqual(m.commissioner_addresses(commissioners),['m@example.com','r@example.com','t@example.com'])
        with self.assertRaises(ValueError):m.commissioner_addresses(commissioners[:2])

    def test_digest_explains_login_rule_and_remedy_without_internal_labels(self):
        self.stale();state=self.run_check();incident=next(iter(state['incidents'].values()))
        incident.update(status='watch',deadline=m.iso(self.now+timedelta(hours=120)),notice={'status':'accepted'})
        body='\n'.join(m.digest_incident_lines(incident,self.now))
        self.assertIn('No league login for 7 consecutive days',body)
        self.assertIn('(7 days ago)',body)
        self.assertIn('Please log in to the FAFL league page by',body)
        self.assertNotIn('Owner notice:',body);self.assertNotIn(' | ',body)
        incident.update(status='resolved',resolved_at=m.iso(self.now))
        body='\n'.join(m.digest_incident_lines(incident,self.now))
        self.assertIn('owner has addressed',body);self.assertNotIn('Please log in',body)

    def test_late_login_alone_is_not_a_followup_and_new_digest_waits_24_hours(self):
        changed=self.now+timedelta(hours=7)
        pit={'franchise':'Pittsburgh Steelers','rule':'login','status':'overdue',
             'activity_at':m.iso(self.now-timedelta(days=12)), 'deadline':m.iso(self.now)}
        state={'coverage':[], 'incidents':{'pit':pit}}
        messages=[]
        send=lambda subject, body, key, **kwargs: messages.append(body)
        save=lambda:None
        recipients=['commissioner@example.com']
        self.assertTrue(m.deliver_action_digest(state,[],recipients,self.now,send,save))
        prior=state['digest_signature']
        state['delivery_receipts'][m.ACTION_DIGEST_PREFIX+prior]['accepted_at']=m.iso(self.now)
        pit.update(status='resolved_late',resolved_at=m.iso(changed))
        eligible=self.now+timedelta(hours=24)
        self.assertFalse(m.deliver_action_digest(state,[],recipients,eligible,send,save))
        # Another team becomes actionable while the digest is cooling down.
        state['incidents']['other']={'franchise':'Other Team','rule':'lineup','episode':12,
                                    'status':'overdue','deadline':m.iso(changed)}
        self.assertFalse(m.deliver_action_digest(state,[],recipients,changed,send,save))
        self.assertEqual(state['digest_signature'],prior)
        self.assertTrue(m.deliver_action_digest(state,[],recipients,eligible,send,save))
        self.assertIn('after the warning deadline',messages[1])
        self.assertIn('Other Team',messages[1])
        self.assertFalse(m.deliver_action_digest(state,[],recipients,eligible+timedelta(days=1),send,save))
        self.assertEqual(len(messages),2)

    def test_uncertain_action_delivery_also_counts_against_the_daily_limit(self):
        state={'coverage':['source unavailable'],'incidents':{},
               'delivery_receipts':{m.ACTION_DIGEST_PREFIX+'prior':{
                   'status':'uncertain','attempted_at':m.iso(self.now),
               }}}
        def forbidden(*args,**kwargs):
            self.fail('Do not send or write during cooldown')
        self.assertFalse(m.deliver_action_digest(state,[],['commissioner@example.com'],
                         self.now+timedelta(hours=23),forbidden,forbidden))

    def test_owner_delivery_starts_timer_only_after_acceptance_and_does_not_repeat(self):
        self.stale();state=self.run_check();send=Mock();saved=[]
        def save():saved.append(copy.deepcopy(state))
        m.deliver_owner_notices(state,[self.f],send,save,clock=lambda:self.now,commissioners=['m@example.com','r@example.com','t@example.com'])
        first=next(iter(saved[0]['incidents'].values()));final=next(iter(state['incidents'].values()))
        self.assertEqual(first['notice']['status'],'sending');self.assertNotIn('deadline',first)
        self.assertEqual(final['deadline'],m.iso(self.now+timedelta(hours=120)))
        self.assertEqual(send.call_args.kwargs['to'],'owner@example.com')
        self.assertEqual(send.call_args.kwargs['cc'],'m@example.com,r@example.com,t@example.com')
        m.deliver_owner_notices(state,[self.f],send,save,clock=lambda:self.now);self.assertEqual(send.call_count,1)

    def test_uncertain_delivery_has_no_deadline_or_automatic_duplicate(self):
        self.stale();state=self.run_check();send=Mock(side_effect=TimeoutError('lost SMTP acknowledgement'))
        problems=m.deliver_owner_notices(state,[self.f],send,lambda:None,clock=lambda:self.now)
        incident=next(iter(state['incidents'].values()));self.assertNotIn('deadline',incident)
        self.assertEqual(incident['notice']['status'],'delivery_uncertain');self.assertTrue(problems)
        m.deliver_owner_notices(state,[self.f],send,lambda:None,clock=lambda:self.now);self.assertEqual(send.call_count,1)

class ParsingTests(unittest.TestCase):
    def html(self,message):return '<table><caption><a href="options?F=0001">Team</a> Week 8 lineup</caption><tr><td>'+message+'</td></tr></table>'
    def test_inherited_lineup_with_submission_timestamp_is_still_missing(self):
        raw='No starting lineup submitted - Initial lineup set same as last week 7<br/>Lineup copied from previous week<br/><b>Lineup submitted at</b> Mon Oct 26 11:50:46 p.m. ET 2026'
        self.assertEqual(m.parse_lineups(self.html(raw),2026,8)['0001']['status'],'missing')
    def test_real_submission_and_unknown_and_commissioner_set(self):
        stamp='Lineup submitted at Wed Oct 28 10:41:00 p.m. ET 2026'
        parsed=m.parse_lineups(self.html(stamp),2026,8)['0001'];self.assertEqual(parsed['status'],'submitted');self.assertIsNotNone(parsed['submitted_at'])
        self.assertEqual(m.parse_lineups(self.html('21 starters'),2026,8)['0001']['status'],'unknown')
        self.assertEqual(m.parse_lineups(self.html('Set by commissioner '+stamp),2026,8)['0001']['status'],'review')
    def test_duplicate_lineup_reports_are_rejected(self):
        with self.assertRaises(ValueError):m.parse_lineups(self.html('No lineup submitted')*2,2026,8)

    def test_postseason_bye_placeholders_are_not_franchises(self):
        real = self.html('No lineup submitted')
        bye = real.replace('F=0001', 'F=BYE')
        self.assertNotEqual(bye, real)
        self.assertEqual(m.parse_lineups(real + bye * 4, 2026, 8),
                         m.parse_lineups(real, 2026, 8))
    def test_lineup_downgrade_restarts_only_original_secure_get(self):
        url='https://www46.myfantasyleague.com/2026/options?L=22686&O=06&W=8'
        client=m.MFL()
        response=Mock()
        response.read.return_value=self.html('No lineup submitted').encode()
        from unittest.mock import MagicMock
        ok=MagicMock()
        ok.__enter__.return_value=response
        def reject(opener,req,**kwargs):
            req.redirect_dict={'http://www46.myfantasyleague.com/unsafe':1}
            raise m.CoordinationError('MFL requires HTTPS')
        sleep=Mock()
        with patch.object(m,'guarded_open',side_effect=[m.CoordinationError('MFL requires HTTPS'),ok]) as gate:
            report=m.read_complete_lineups(client,url,2026,8,{'0001'},sleep)
        self.assertEqual(set(report),{'0001'})
        sleep.assert_called_once_with(15)
        self.assertEqual(gate.call_count,2)
        for call in gate.call_args_list:
            req=call.args[1]
            self.assertEqual(req.get_method(),'GET')
            self.assertEqual(req.full_url.split('&_inactivity_retry=')[0],url)
        with patch.object(m,'guarded_open',side_effect=reject) as gate:
            with self.assertRaises(m.CoordinationError):
                m.read_complete_lineups(m.MFL(),url,2026,8,{'0001'},Mock())
            self.assertEqual(gate.call_count,2)

    def test_no_lineup_restart_on_other_errors_or_hosts(self):
        for url,reason in [('https://example.com/','MFL requires HTTPS'),
                           ('https://www46.myfantasyleague.com/2026/options?L=22686&O=06&W=8','MFL denied')]:
            client=Mock()
            client.read.side_effect=m.CoordinationError(reason)
            with self.assertRaises(m.CoordinationError):
                m.read_complete_lineups(client,url,2026,8,{'0001'},Mock())
            self.assertEqual(client.read.call_count,1)

    def test_incomplete_http_success_retries_then_recovers(self):
        client=Mock();client.read.side_effect=['<html>Temporarily unavailable</html>',self.html('No lineup submitted')]
        sleep=Mock()
        result=m.read_complete_lineups(client,'https://example.com/?W=8',2026,8,{'0001'},sleep)
        self.assertEqual(result['0001']['status'],'missing')
        self.assertEqual(client.read.call_count,2);sleep.assert_called_once_with(2)
        self.assertIn('_inactivity_retry=',client.read.call_args.args[0])
    def test_empty_week_recovers_after_short_retries_exhausted(self):
        client=Mock();sleep=Mock()
        client.read.side_effect=['<html></html>']*4+[self.html('No lineup submitted')]
        report=m.read_complete_lineups(client,'https://example.com/?W=8',2026,8,{'0001'},sleep)
        self.assertEqual(set(report),{'0001'})
        self.assertEqual([c.args[0] for c in sleep.call_args_list],[2,4,15,30])

    def test_empty_week_still_fails_closed(self):
        client=Mock();client.read.return_value='<html></html>'
        with self.assertRaisesRegex(ValueError,'after 5 attempts'):
            m.read_complete_lineups(client,'https://example.com/?W=8',2026,8,{'0001'},Mock())
        self.assertEqual(client.read.call_count,5)

    def test_persistently_incomplete_report_fails_closed_with_bounded_retries(self):
        client=Mock();client.read.return_value=self.html('No lineup submitted');sleep=Mock()
        with self.assertRaisesRegex(ValueError,'after 3 attempts'):
            m.read_complete_lineups(client,'https://example.com/?W=8',2026,8,{'0001','0002'},sleep)
        self.assertEqual(client.read.call_count,3);self.assertEqual(sleep.call_count,2)
    def test_complete_report_needs_no_retry(self):
        client=Mock();client.read.return_value=self.html('No lineup submitted');sleep=Mock()
        m.read_complete_lineups(client,'https://example.com/?W=8',2026,8,{'0001'},sleep)
        client.read.assert_called_once();sleep.assert_not_called()

if __name__=='__main__':unittest.main()

class ReceiptReadTests(unittest.TestCase):
    def test_wait_for_accepted_receipt_before_digest_save(self):
        def item(status):
            return dict(sha=status, content=m.base64.b64encode(json.dumps({'receipt':status}).encode()).decode())
        api=Mock(side_effect=[item('sending'),item('accepted'),{}])
        m.save_watch_state({'receipt':'accepted','digest':'done'},'owner/repo',api,
                           sleep=Mock(),expected={'receipt':'accepted'})
        self.assertEqual(api.call_args.args[1]['sha'],'accepted')
        self.assertEqual([c.kwargs.get('method','GET') for c in api.call_args_list],['GET','GET','PUT'])

    def test_never_adopt_another_workers_baseline(self):
        api=Mock(return_value=dict(sha='other',content=m.base64.b64encode(b'{"other":true}').decode()))
        with self.assertRaisesRegex(RuntimeError,'changed concurrently'):
            m.save_watch_state({'digest':'done'},'owner/repo',api,sleep=Mock(),expected={'receipt':'accepted'})
        self.assertEqual(api.call_count,4)
        self.assertTrue(all('method' not in c.kwargs for c in api.call_args_list))

class AtomicDigestTests(unittest.TestCase):
    def test_digest_claim_then_atomic_acceptance(self):
        state={'incidents':{},'coverage':['fixture']}
        saved=[]
        send=Mock()
        def run():
            return m.deliver_action_digest(state,[],['test@example.invalid'],datetime(2026,1,1,tzinfo=timezone.utc),
                                           send,lambda:saved.append(copy.deepcopy(state)))
        self.assertTrue(run())
        self.assertEqual(len(saved),2)
        self.assertNotIn('digest_signature',saved[0])
        key=m.ACTION_DIGEST_PREFIX+saved[1]['digest_signature']
        self.assertEqual(saved[0]['delivery_receipts'][key]['status'],'sending')
        self.assertEqual(saved[1]['delivery_receipts'][key]['status'],'accepted')
        self.assertFalse(run())
        send.assert_called_once()

    def test_confirmed_revision_avoids_stale_get_and_rejects_competing_update(self):
        api=Mock(return_value={'content':{'sha':'accepted'}})
        sha=m.save_watch_state({'status':'accepted'},'owner/repo',api,expected={'status':'sending'},confirmed_sha='claim')
        self.assertEqual(sha,'accepted')
        self.assertEqual(api.call_count,1)
        self.assertEqual(api.call_args.args[1]['sha'],'claim')
        conflict=m.urllib.error.HTTPError('url',409,'Conflict',{},None)
        api=Mock(side_effect=[conflict,{'sha':'other','content':m.base64.b64encode(b'{"different":1}').decode()}])
        with self.assertRaisesRegex(RuntimeError,'changed concurrently'):
            m.save_watch_state({'status':'accepted'},'owner/repo',api,sleep=Mock(),expected={'status':'sending'},confirmed_sha='claim')
        self.assertEqual(api.call_count,2)
