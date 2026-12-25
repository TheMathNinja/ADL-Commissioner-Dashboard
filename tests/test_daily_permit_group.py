import sys, unittest
from pathlib import Path
from unittest.mock import patch
from datetime import datetime, timezone, timedelta
sys.path.insert(0,str(Path(__file__).parents[1]/'scripts'))
import email_workflow_failures as m

class Group(unittest.TestCase):
    def test_christmas_outage(self):
        stamp='2026-12-25T10:21:08Z'
        now=m.gameday_time(stamp)+timedelta(minutes=16)
        run=dict(id=51769503692,updated_at=stamp,head_branch='main',event='workflow_dispatch',
                 conclusion='failure',path='update_dashboard.yml',display_title='Daily maintenance 51769441994 - Commissioner data')
        parent=dict(id=51769441994,status='completed',conclusion='failure',head_branch='main',
                    path='daily_adl_league_maintenance.yml',updated_at='2026-12-25T10:24:09Z')
        spec=m.daily_child(run)[1]
        job=dict(name=spec[1],started_at='2026-12-25T10:19:50Z',completed_at='2026-12-25T10:21:13Z',
                 conclusion='failure',steps=[dict(name=spec[2],conclusion='failure')])
        other=dict(name='Run Commissioner alerts',conclusion='failure')
        def check(code='65eaead71b1390efad830a198454b311b54d2b14694c3daf53ad640e4e47cfc4',at=now):
            return m.permit_parent(run,['build-dashboard: Run SalAdjCurator script'],{'build-dashboard':code},at)
        with patch.object(m,'api',return_value=parent),patch.object(m,'jobs',return_value=[job,other]),patch.object(m,'propagated_child',return_value=str(run['id'])) as link:
            self.assertEqual(check(),('51769441994',1))
            self.assertFalse(check('other'))
            self.assertFalse(check(at=now+timedelta(minutes=10)))
            link.return_value='99'
            self.assertFalse(check())
            link.return_value=str(run['id'])
            other['conclusion']='success'
            self.assertFalse(check())

    def test_empty_failed_log_uses_only_exact_job_and_attempt(self):
        import io, zipfile, subprocess
        parent=dict(id=51769441994,path='daily_adl_league_maintenance.yml',run_attempt=1)
        name,step=m.DAILY_CHILDREN['daily-commissioner-alerts.yml'][1:]
        job=dict(id=23,name=name,steps=[dict(name=step,conclusion='failure')])
        for extra,expected in [('', '51769826454'),('Child workflow 888 completed with conclusion: failure.',None)]:
            buf=io.BytesIO()
            with zipfile.ZipFile(buf,'w') as z:
                z.writestr('1_Run Commissioner alerts.txt','Child workflow 51769826454 completed with conclusion: failure.\n'+extra)
                z.writestr('4_Refresh SalAdj and Commissioner data.txt','Child workflow 51769503692 completed with conclusion: failure.')
            with patch.object(m.subprocess,'run',side_effect=[subprocess.CompletedProcess([],0,''),subprocess.CompletedProcess([],0,buf.getvalue())]) as call:
                self.assertEqual(m.propagated_child(m.DAILY_REPO,parent,job,step),expected)
                self.assertTrue(call.call_args.args[0][-1].endswith('/51769441994/attempts/1/logs'))
