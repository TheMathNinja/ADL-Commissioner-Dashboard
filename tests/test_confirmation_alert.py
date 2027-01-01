import sys, unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).parents[1]/'scripts'))
import email_workflow_failures as m

class Confirmation(unittest.TestCase):
    def check(self,state,accepted=False):
        def doc(repo,path):
            if path==m.mail.STATE_PATH:
                return {'sent':{'corrections:ADL-101':{'sent_at':'ok'}}} if accepted else {}
            if path.endswith('/corrections.json'):
                adl=repo==m.REPOS[0]
                return dict(season=2026,week=16,league_id='60206' if adl else '22686',process='corrections',
                    status='success',payouts_verified=True,bonus_mfl_verified=True,
                    run_id='101' if adl else '102',completed_at='2026-12-31T20:00:00Z')
            return {}
        daily=dict(display_title='Daily ADL League Maintenance',status='completed',created_at='2026-12-31T10:18:00Z')
        def api(repo,path):
            if '/jobs' in path:
                return {'jobs':[dict(name='refresh',conclusion='success',steps=[
                    dict(name=m.mail.POSTSEASON_RESULTS_STEP,conclusion='skipped'),
                    dict(name='Enter and verify next postseason schedule in MFL',conclusion='skipped')])]}
            return {'workflow_runs':[daily]}
        with patch.object(m,'api',side_effect=api),patch.object(m,'save'),patch.object(m.mail,'send_email') as send,patch.object(m.mail,'document',side_effect=doc),patch.object(m,'check_final_lineup'),patch.object(m,'check_due_bonus'):
            m.check_deadlines(state,False,m.datetime.fromisoformat('2027-01-01T04:55:00+00:00'))
            return send
    def test_combined(self):
        state={'sent':{}}
        send=self.check(state)
        send.assert_called_once()
        body=send.call_args.args[1]
        for term in ('runs/101','runs/102','results','schedule'):self.assertIn(term,body)
        self.check(state,True).assert_not_called()
        self.check(state).assert_not_called()
    def test_single(self):
        send=self.check({'sent':{}},True)
        send.assert_called_once()
        self.assertIn('FAFL-GM-Dashboard',send.call_args.args[0])
        self.assertNotIn('runs/101',send.call_args.args[1])
    def test_prior_legacy(self):
        key=f'deadline:{m.REPOS[0]}:2026-12-31:Week 16 corrections confirmation email'
        send=self.check({'sent':{key:{}}})
        send.assert_called_once()
        self.assertNotIn('runs/101',send.call_args.args[1])
    def test_uncertain_does_not_resend_as_single(self):
        key='failure:deadline:both:2026-12-31:Week 16 corrections confirmation email'
        state={'sent':{},'delivery_receipts':{key:{'status':'uncertain'}}}
        with self.assertRaises(RuntimeError):
            self.check(state,True)
        self.assertEqual(list(state['delivery_receipts']),[key])
    def test_lookup_unavailable_still_reports(self):
        with patch.object(m,'api',side_effect=RuntimeError):
            result=m.confirmation_detail(m.REPOS[0],'ADL','corrections',16,dict(run_id=101))
            self.assertIn('runs/101',result)
            self.assertIn('unavailable',result)
