import json,os,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import inactivity_slack as dm
import fafl_inactivity as fa
from email_delivery_state import deliver_once

class Reminders(unittest.TestCase):
    def setUp(self):
        self.posts=[]
        self.state={}
        self.team=dm.TEAMS['ADL']
        self.member=dict(id='U12345678',deleted=False,is_bot=False,team_id=self.team,
                         profile={'email':'owner@example.org'})
        self.item=dict(league='ADL',kind='in-season',team='Denver',body='ADL Roster Violation - Denver\n\nViolation details',event='a'*64,
                       recipients=['owner@example.org'])
    def api(self,method,**data):
        if method=='auth.test':return dict(team_id=self.team,bot_id='B123')
        if method=='users.lookupByEmail':return dict(user=self.member)
        self.assertEqual(method,'chat.postMessage')
        self.posts.append(data)
        return {'channel':'D1234','ts':'123'}
    def send(self):
        dm.send_notice(self.item['league'],self.item,self.api,
                       lambda k,cb:deliver_once(self.state,k,cb,lambda:None))
    def test_duplicate_and_recipient_isolation(self):
        self.send();self.send()
        self.assertEqual(len(self.posts),1)
        self.assertEqual(self.posts[0]['channel'],'U12345678')
        self.assertNotIn('example.org',str(self.posts))
        self.assertNotIn('FAFL',str(self.posts))
    def test_wrong_workspace(self):
        self.team=dm.TEAMS['FAFL']
        with self.assertRaises(ValueError):self.send()
        self.assertFalse(self.posts)
    def test_bad_identity(self):
        for delta in [dict(id='C12345678'),dict(is_bot=True),dict(deleted=True),
                      dict(profile={'email':'other@example.org'}),dict(team_id=dm.TEAMS['FAFL'])]:
            with patch.dict(self.member,delta),self.assertRaises(ValueError):self.send()
        self.assertFalse(self.posts)
    def test_league_rules(self):
        for name in ('auction','lineup','login','review'):
            with self.assertRaises(ValueError):dm.message('ADL',name,'Test')
        for name in ('in-season','offseason'):
            with self.assertRaises(ValueError):dm.message('FAFL',name,'Test')
        with self.assertRaises(ValueError):dm.message('FAFL','review','Test')
        self.assertEqual(dm.message('FAFL','review','Subject\n\nActual violation'), 'Actual violation')
        self.assertEqual(fa.LAST_WEEK,13)
    def test_fafl_issue_only_after_acceptance(self):
        with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,INACTIVITY_OUTBOX=d):
            franchise=dict(id='1',email='owner@example.org')
            def notice(send):
                item=dict(status='pending_notice',rule='lineup',count=1,episode=5,
                          franchise='Denver',franchise_id='1')
                fa.deliver_owner_notices(dict(incidents={'test':item}),[franchise],send,lambda:None)
            def broken(*a,**kw):raise TimeoutError
            notice(broken)
            self.assertFalse(list(Path(d).iterdir()))
            accepted=[]
            notice(lambda title,body,*a,**kw:accepted.append(body))
            self.item=json.loads(next(Path(d).iterdir()).read_text())
            self.member['team_id']=self.team=dm.TEAMS['FAFL']
            self.send()
            self.assertEqual(self.posts[0]['text'],accepted[0].split('\n',1)[1].strip())
            self.assertTrue(self.posts[0]['text'].startswith('Rule violated: No lineup submitted for Week 5.'))
            self.assertIn('Please submit',self.posts[0]['text'])
            self.assertNotIn('Check the original email',self.posts[0]['text'])

    def test_confirmed_alias_bound_to_workspace_owner_and_member(self):
        import hashlib
        self.item.update(team='LAR',recipients=['original@example.org'])
        def digest(value):
            return hashlib.sha256(('ADL|LAR|'+value).encode()).hexdigest()
        route=(digest('original@example.org'),digest('U12345678|owner@example.org'))
        def api(method,**params):
            if method=='users.list':
                return {'members':[self.member]}
            return self.api(method,**params)
        with patch.dict(dm.PINNED,{('ADL','LAR'):route},clear=True):
            self.assertEqual(dm.confirmed_address('FAFL','LAR',self.item['recipients'],api),self.item['recipients'])
            dm.send_notice('ADL',self.item,api,lambda k,cb:cb())
            self.assertEqual(len(self.posts),1)
            with patch.dict(self.member,id='U11111111'),self.assertRaises(ValueError):
                dm.send_notice('ADL',self.item,api,lambda k,cb:cb())
            self.item['recipients']=['new@example.org']
            with self.assertRaises(ValueError):
                dm.send_notice('ADL',self.item,api,lambda k,cb:cb())
            self.assertEqual(len(self.posts),1)

    def test_email_only_and_owner_change(self):
        import hashlib
        team='Tampa Bay Buccaneers'
        fingerprint=hashlib.sha256(('FAFL|'+team+'|owner@example.org').encode()).hexdigest()
        with patch.dict(dm.PINNED,{('FAFL',team):(fingerprint,None)}):
            self.assertEqual(dm.confirmed_address('FAFL',team,['owner@example.org'],self.api),[])
            with self.assertRaises(ValueError):
                dm.confirmed_address('FAFL',team,['new@example.org'],self.api)

    def test_complete_email_details_without_title(self):
        body='Subject\r\n\r\nFirst violation\r\n\r\nSecond violation\r\nhttps://example.org/'
        for kind in ('in-season','offseason'):
            self.assertEqual(dm.message('ADL',kind,body),'First violation\n\nSecond violation\nhttps://example.org/')
        item=dict(franchise='Test',rule='lineup',episode=12,count=2)
        _,text=fa.owner_message(item,None)
        review=dm.message('FAFL','review',text)
        self.assertTrue(review.startswith('Rule violated: No lineup submitted for Week 12.'))
        self.assertIn('without an additional warning period',review)
        self.assertNotIn('Please submit',review)

    def test_drain_during_email_and_final_failure_check(self):
        import with_inactivity_delivery as wrapper
        from unittest.mock import Mock
        for league in ['ADL','FAFL']:
            with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,
                    INACTIVITY_OUTBOX=d,BYLAWS_BOT_TOKEN='test',MFL_PASSWORD='test'):
                child=Mock(returncode=0)
                child.poll.side_effect=[None,0]
                calls=[]
                def launch(command):
                    self.assertNotIn('BYLAWS_BOT_TOKEN',os.environ)
                    Path(d,'notice.pending').write_text('unfinished')
                    Path(d,'notice.json').write_text('ready')
                    return child
                def drain(actual):
                    self.assertNotIn('MFL_PASSWORD',os.environ)
                    self.assertEqual(os.environ['BYLAWS_BOT_TOKEN'],'test')
                    calls.append((actual,child.poll.call_count))
                    Path(d,'notice.json').unlink()
                    raise SystemExit('simulated failure')
                with patch.object(wrapper.subprocess,'Popen',launch),patch.object(wrapper,'drain',drain):
                    self.assertEqual(wrapper.run(league,['fake']),0)
                self.assertEqual(calls,[(league,1)])
                with self.assertRaises(SystemExit):dm.main(league)
