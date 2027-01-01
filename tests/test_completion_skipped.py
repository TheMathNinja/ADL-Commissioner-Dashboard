import sys,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import email_weekly_completion as m

class Skips(unittest.TestCase):
    def test_skips_identify_both_missing_proofs(self):
        for league in ('ADL','FAFL'):
            steps=[dict(name=name,conclusion='skipped') for name in (m.POSTSEASON_RESULTS_STEP,'Enter and verify next postseason schedule in MFL')]
            job=dict(name='refresh',status='completed',conclusion='success',steps=steps)
            receipt=dict(league_id=m.LEAGUES[league][1],run_id='123',payouts_verified=True,process='corrections',week=16)
            with patch.object(m,'get_json',side_effect=[{'status':'completed'},{'jobs':[job]}]):
                with self.assertRaisesRegex(m.SkippedChecks,'results.*schedule'):
                    m.published(league,receipt)
    def test_each_league_checked_and_no_false_delivery(self):
        receipt=dict(run_id='123',status='success',process='corrections',season=2026,week=16,bonus_mfl_verified=True)
        inputs={lg:{'corrections':receipt} for lg in ('ADL','FAFL')}
        state={'sent':{}}
        for pending in (True,False):
            outcomes=[m.SkippedChecks('results'),None if pending else m.SkippedChecks('schedule')]
            with patch.object(sys,'argv',['check']),patch.object(m,'completion_inputs',return_value=(inputs,state)),patch.object(m,'maybe_send_gotw'),patch.object(m,'published',side_effect=outcomes) as checked,patch.object(m,'save_state') as save:
                if pending:m.main()
                else:
                    with self.assertRaises(SystemExit):m.main()
                self.assertEqual(checked.call_count,2)
                save.assert_not_called()
                self.assertFalse(state['sent'])
