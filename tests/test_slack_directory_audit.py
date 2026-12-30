import sys, unittest, os
from unittest.mock import patch
sys.path.insert(0,'scripts')
import slack_directory_audit as a


class Audit(unittest.TestCase):
    def test_counts(self):
        teams = [dict(emails=v) for v in [['a'],['b','c'],['d'],['d'],[],['e'],['f','g']]]
        a.compare(teams,[dict(email=v,id=v) for v in 'abdfg'])
        self.assertEqual([t['status'] for t in teams],
            ['exact','partial','ambiguous','ambiguous','missing owner email','unmatched','multiple recipients'])

    @patch.dict(os.environ,ADL_BYLAWS_BOT_TOKEN='xoxb-test')
    def test_read_only(self):
        ws = a.TEAMS['ADL']
        def call(token, method, **kw):
            if method == 'auth.test':
                return dict(ok=True,team_id=ws,bot_id='B'), {'chat:write','users:read.email'}
            self.assertEqual(method,'users.list')
            user=dict(id='U12345678',team_id=ws,deleted=False,is_bot=False,profile=dict(email='A@B.com'))
            if not kw['cursor']:
                return dict(ok=True,members=[dict(user,deleted=True)],response_metadata=dict(next_cursor='second')),set()
            return dict(ok=True,members=[user]),set()
        r=dict(teams=[dict(emails=['a@b.com'])])
        a.audit('ADL',r,call)
        self.assertEqual(r['teams'][0]['status'],'exact')
        self.assertEqual(len(r['members']),1)
        r={}
        a.audit('ADL',r,lambda *args:(dict(ok=True,team_id=a.TEAMS['FAFL'],bot_id='B'),set()))
        self.assertNotIn('members',r)
        with self.assertRaises(ValueError):
            a.slack('test','chat.postMessage')
