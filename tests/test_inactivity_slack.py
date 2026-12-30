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
        self.item=dict(league='ADL',kind='in-season',team='Denver',event='a'*64,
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
        self.assertIn('No new grace',dm.message('FAFL','review','Test'))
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
            notice(lambda *a,**kw:None)
            self.item=json.loads(next(Path(d).iterdir()).read_text())
            self.member['team_id']=self.team=dm.TEAMS['FAFL']
            self.send()
            self.assertIn('FAFL lineup',self.posts[0]['text'])
