"""Publisher derives exact bytes independently. No generated text or logs are executed."""
import base64, json, os, subprocess
from datetime import datetime, timedelta, timezone
from urllib.request import Request, urlopen
from safe_syntax import REPOS, FILES, fields, ticket, correction
from repair_allowance import admit
from guardian_fallback import private, document

WORKER='private-investigation.yml'
STEP='Investigate offline and prepare a private candidate'
WATCH='.github/workflows/live_bonus_watch.yml'
SCORE='Refresh public MFL live scores'


def heads(api):
    return [api(repo,'git/ref/heads/main')['object']['sha'] for repo in REPOS]


def source(api,i,path,sha):
    item=api(REPOS[i],f'contents/{path}?ref={sha}')
    if item['type']!='file' or item['path']!=path or item.get('encoding')!='base64':
        raise ValueError('Unexpected source')
    return base64.b64decode(item['content'])


def post(repo,path,body,method='POST'):
    req=Request('https://api.github.com/repos/'+repo+'/'+path,method=method,
                headers={'Authorization':'Bearer '+os.environ['PRIVATE_REPORT_TOKEN'],
                         'Content-Type':'application/json'},data=json.dumps(body).encode())
    with urlopen(req,timeout=12) as res:
        return json.loads(res.read() or b'{}')


def allowed(now):
    rows=admit(document('data/actions_budget.json')[0],now,private)
    return rows is not None and sum(r['run_attempt'] for r in rows
        if now-datetime.fromisoformat(r['created_at'])<timedelta(days=1))<2


def dispatch(target,api):
    refs=heads(api)
    post(REPOS[3],f'actions/workflows/{WORKER}/dispatches',
         dict(ref='main',inputs=dict(key=ticket(target,refs),target=target)))


def approved(api,target,refs):
    label='Investigation '+ticket(target,refs)
    runs=api(REPOS[3],f'actions/workflows/{WORKER}/runs?branch=main&per_page=20')['workflow_runs']
    matching=[r for r in runs if r['display_title']==label and r['head_sha']==refs[3]
              and r['event']=='workflow_dispatch' and r['path']=='.github/workflows/'+WORKER]
    if len(matching)!=1:
        return False
    r=matching[0]
    if r['conclusion']!='success' or r['run_attempt']!=1:
        return False
    jobs=api(REPOS[3],f"actions/runs/{r['id']}/attempts/1/jobs")['jobs']
    return (len(jobs)==1 and jobs[0]['conclusion']=='success' and
            [s['conclusion'] for s in jobs[0]['steps'] if s['name']==STEP]==['success'])


def publish(api,target,failed_sha):
    refs=heads(api)
    i,path=fields(target)
    repo=REPOS[i]
    if refs[i]!=failed_sha or not approved(api,target,refs):
        return None
    original=source(api,i,path,refs[i])
    fixed=source(api,1-i,path,refs[1-i])
    if not correction(path,original,fixed):
        return None
    parent=api(repo,'git/commits/'+refs[i])
    tree=post(repo,'git/trees',dict(base_tree=parent['tree']['sha'],
              tree=[dict(path=path,mode='100644',type='blob',content=fixed.decode())]))
    commit=post(repo,'git/commits',dict(tree=tree['sha'],parents=[refs[i]],
                message='Restore reviewed live helper after verified Python syntax failure'))
    sha=commit['sha']
    if source(api,i,path,sha)!=fixed or heads(api)!=refs:
        return None
    post(repo,'git/refs/heads/main',dict(sha=sha,force=False),'PATCH')
    if heads(api)[i]!=sha or source(api,i,path,sha)!=fixed:
        raise ValueError('Unverified publication')
    return sha


def review(repo,run,state,api,jobs,queue,now):
    if (repo not in REPOS[:2] or run.get('path')!=WATCH or run.get('event')!='schedule'
        or run.get('head_branch')!='main' or run.get('conclusion')!='failure'
        or run.get('head_repository',{}).get('full_name')!=repo):
        return None
    age=now-datetime.fromisoformat(run['updated_at'])
    if not timedelta()<=age<timedelta(minutes=45):
        return None
    identity=f"{repo}:{run['id']}:{run['run_attempt']}"
    records=state.setdefault('syntax_repairs',{})
    if identity in records:
        rec=records[identity]
        if rec.get('published'):
            return rec
        if rec.get('attempted'):
            return None
        rec['attempted']=True
        sha=publish(api,rec['target'],run['head_sha'])
        if sha:
            rec.update(published=sha,verified_at=datetime.now(timezone.utc).isoformat())
            return rec
        return None
    if queue or age>=timedelta(minutes=25):
        return None
    failed=[j for j in jobs(repo,run) if j['conclusion']=='failure']
    if len(failed)!=1 or failed[0]['name']!='watch' or [
        s['name'] for s in failed[0]['steps'] if s['conclusion']=='failure']!=[SCORE]:
        return None
    i=REPOS.index(repo)
    refs=heads(api)
    if refs[i]!=run['head_sha']:
        return None
    for idx,path in enumerate(FILES):
        broken=source(api,i,path,refs[i])
        fix=correction(path,broken,source(api,1-i,path,refs[1-i]))
        if not fix:
            continue
        log=subprocess.check_output(['gh','api',f"repos/{repo}/actions/jobs/{failed[0]['id']}/logs"],
                                    timeout=15,stderr=subprocess.DEVNULL).decode(errors='replace')
        if 'SyntaxError:' not in log or f'{path}", line {fix[0]}' not in log or not allowed(now):
            return None
        target=f"fix-{i}-{idx}-{run['id']}-{run['run_attempt']}"
        records[identity]=dict(target=target)
        queue.append(target)
        return records[identity]
    return None
