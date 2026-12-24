import sys,unittest,base64
from pathlib import Path
from unittest.mock import patch
from hashlib import sha256
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import syntax_release as r


class Publication(unittest.TestCase):
    def setUp(self):
        self.path=next(iter(r.FILES))
        self.fixed=b'def example(p):\n    return p\n'
        self.bad=self.fixed.replace(b':',b'')
        pins=patch.dict(r.FILES,{self.path:sha256(self.fixed).hexdigest()})
        pins.start()
        self.addCleanup(pins.stop)
        self.refs=[c*40 for c in 'abcd']

    def test_candidate_bounds(self):
        self.assertEqual(r.correction(self.path,self.bad,self.fixed),(1,'def example(p):'))
        self.assertIsNone(r.correction(self.path,self.fixed,self.fixed))
        self.assertIsNone(r.correction(self.path,self.bad,self.fixed+b'pass\n'))
        self.assertIsNone(r.correction(self.path,self.bad.replace(b'return',b'raise'),self.fixed))
        with self.assertRaises(ValueError):
            r.ticket('fix-2-1-1-1',self.refs)

    def test_gate_and_publication(self):
        for i in (0,1):
            target=f'fix-{i}-0-1-1'
            repo=r.REPOS[i]
            head=self.refs[i]
            with patch.object(r,'approved',return_value=False),patch.object(r,'heads',return_value=self.refs),patch.object(r,'post') as write:
                self.assertIsNone(r.publish(None,target,head))
                write.assert_not_called()
            def content(api,idx,path,sha):
                self.assertEqual(path,self.path)
                return self.bad if idx==i and sha==head else self.fixed
            next_refs=self.refs.copy()
            next_refs[i]='e'*40
            def api(name,path):
                self.assertEqual(name,repo)
                return {'tree':{'sha':'f'*40}}
            for moved in (True,False):
                with patch.object(r,'approved',return_value=True),patch.object(r,'source',side_effect=content),patch.object(
                  r,'heads',side_effect=[self.refs,next_refs if moved else self.refs,next_refs]),patch.object(
                  r,'post',return_value={'sha':next_refs[i]}) as write:
                    result=r.publish(api,target,head)
                    if moved:
                        self.assertIsNone(result)
                        self.assertEqual(write.call_count,2)
                    else:
                        self.assertEqual(result,next_refs[i])
                        write.assert_called_with(repo,'git/refs/heads/main',{'sha':result,'force':False},'PATCH')

    def test_worker_must_have_run_gate(self):
        target='fix-1-0-4-1'
        row=dict(id=1,display_title='Investigation '+r.ticket(target,self.refs),head_sha=self.refs[3],
                 event='workflow_dispatch',path='.github/workflows/'+r.WORKER,conclusion='success',run_attempt=1)
        step=dict(name=r.STEP,conclusion='skipped')
        def api(repo,path):
            return {'workflow_runs':[row]} if '?' in path else {'jobs':[dict(conclusion='success',steps=[step])]}
        self.assertFalse(r.approved(api,target,self.refs))
        step['conclusion']='success'
        self.assertTrue(r.approved(api,target,self.refs))
        self.assertFalse(r.approved(api,'fix-0-0-4-1',self.refs))

    def test_two_leagues_dispatch_before_alert_only_on_matching_failure(self):
        now=r.datetime.now(r.timezone.utc)
        for i in (0,1):
            repo=r.REPOS[i]
            run=dict(id=101,path=r.WATCH,event='schedule',head_branch='main',conclusion='failure',
                head_repository={'full_name':repo},run_attempt=1,updated_at=now.isoformat(),head_sha=self.refs[i])
            def jobs(*args):
                return [dict(id=2,name='watch',conclusion='failure',steps=[dict(name=r.SCORE,conclusion='failure')])]
            def source(api,idx,path,sha):
                return self.bad if idx==i else self.fixed
            state={};queue=[]
            with patch.object(r,'source',side_effect=source),patch.object(r,'heads',return_value=self.refs), \
                 patch.object(r.subprocess,'check_output',return_value=b'File "scripts/live_unit_status.py", line 1\\nSyntaxError:'), \
                 patch.object(r,'allowed',return_value=False) as budget:
                self.assertIsNone(r.review(repo,run,state,None,jobs,queue,now))
                budget.return_value=True
                self.assertIsNone(r.review(repo,dict(run,event='pull_request'),state,None,jobs,queue,now))
                self.assertTrue(r.review(repo,run,state,None,jobs,queue,now))
                self.assertEqual(queue,[f'fix-{i}-0-101-1'])
                with patch.object(r,'publish',return_value=None) as publish:
                    self.assertIsNone(r.review(repo,run,state,None,jobs,[],now))
                    self.assertIsNone(r.review(repo,run,state,None,jobs,[],now))
                    publish.assert_called_once()
