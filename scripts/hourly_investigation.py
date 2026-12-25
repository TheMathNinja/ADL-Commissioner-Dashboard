"""Free hourly triage. Pass only opaque run identifiers to the private worker."""
import hashlib
import json
import os
from datetime import datetime, timezone, timedelta
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from guardian_fallback import document, private, get_json, REPO
import guardian_budget

REPOS = ['TheMathNinja/'+name for name in (
    'ADL-GM-Dashboard','FAFL-GM-Dashboard','ADL-Commissioner-Dashboard')] + [REPO]
WORKER = 'private-investigation.yml'
SCAN = 'hourly-investigation.yml'


from repair_allowance import affordable, admit


def candidates(now, read):
    since = (now-timedelta(hours=48)).strftime('%Y-%m-%dT%H:%M:%SZ')
    found = {}
    for idx, repo in enumerate(REPOS):
        runs = read(repo, 'actions/runs?branch=main&status=failure&per_page=100&created=%3E%3D'+since)
        for run in runs['workflow_runs']:
            path = run['path']
            if (path.split('/')[-1] in (WORKER, SCAN) or run['event'] in ('pull_request','pull_request_target')
                    or run['head_repository']['full_name'] != repo
                    or now-datetime.fromisoformat(run['updated_at']) < timedelta(0)):
                continue
            rid, attempt = run['id'], run['run_attempt']
            jobs = read(repo, f'actions/runs/{rid}/attempts/{attempt}/jobs?per_page=100')
            for job in jobs['jobs']:
                if job['conclusion'] != 'failure':
                    continue
                steps = [s['name'] for s in job.get('steps',[]) if s['conclusion']=='failure']
                key = hashlib.sha256(json.dumps([repo,path,job['name'],steps]).encode()).hexdigest()[:24]
                found.setdefault(key, (run['updated_at'],idx,rid,attempt,job['id']))
    return found


def select(found, history, now):
    # Two bounded jobs per rolling day, including failed and cancelled attempts.
    if len(history)>=100 or sum(now-datetime.fromisoformat(r['created_at']) < timedelta(days=1)
                               for r in history)>=2:
        return
    for key, (_,idx,rid,attempt,jid) in sorted(found.items(),key=lambda item:item[1],reverse=True):
        if not any(r['display_title']=='Investigation '+key for r in history):
            if idx == -1:
                return dict(key=key,target=rid)
            return dict(key=key, target=f'{idx}-{rid}-{attempt}-{jid}')


def snapshot(league):
    base=f'https://themathninja.github.io/{league}-GM-Dashboard/bonus-games/matchups/'
    index=get_json(base+'index.json')
    week=index['currentWeek']
    if not isinstance(week,int) or week not in index['weeks']:
        return False
    value=get_json(base+f'week-{week}.json')
    teams=value['teams']
    if isinstance(teams,dict):
        teams=list(teams.values())
    return (index['league']==league and value['generatedAt']==index['generatedAt']
            and len(teams)==32 and all(t.get('projectedScore') is not None and
            t.get('score') is not None for t in teams))


def backstop(state, now, runs, save, dispatch):
    """Serialized production reporter owns one extra request per UTC hour."""
    slot = now.replace(minute=0, second=0, microsecond=0)
    if state.get('hourlyBackstop') == slot.isoformat():
        return
    for row in runs:
        if row['status'] != 'completed':
            return
        if (row['conclusion'] == 'success' and
                datetime.fromisoformat(row['created_at']) >= slot):
            return
    state['hourlyBackstop'] = slot.isoformat()
    save(state)
    dispatch()


def request_scan():
    # Never post private evidence or choose the ref from a failed run.
    req = Request(f'https://api.github.com/repos/{REPOS[2]}/actions/workflows/{SCAN}/dispatches',
                  headers={'Authorization':'Bearer '+os.environ['PRIVATE_REPORT_TOKEN'],
                           'Content-Type':'application/json'},
                  data=b'{"ref":"main"}')
    with urlopen(req,timeout=10):
        print('Requested hourly investigation; awaiting completion.')


def reporter_state():
    """Two GETs at most. The ledger exceeds the Contents API's inline JSON limit."""
    path = 'data/workflow_failure_email_state.json'
    primary = Request(f'https://raw.githubusercontent.com/{REPOS[2]}/main/{path}')
    try:
        with urlopen(primary, timeout=8) as response:
            return json.load(response)
    except HTTPError as error:
        error.close()
        if error.code not in (408, 500, 502, 503, 504) or (error.headers or {}).get('Retry-After'):
            raise
    except (URLError, TimeoutError, ConnectionError, json.JSONDecodeError):
        pass
    print('Reporter ledger read unavailable. Checking GitHub Contents API.')
    alternate = Request(f'https://api.github.com/repos/{REPOS[2]}/contents/{path}?ref=main',
                        headers={'Accept': 'application/vnd.github.raw+json',
                                 'Authorization': 'Bearer ' + os.environ['PRIVATE_REPORT_TOKEN']})
    with urlopen(alternate, timeout=12) as response:
        return json.load(response)


def main():
    now = datetime.now(timezone.utc)
    def read(repo,path):
        return private(path) if repo==REPO else get_json(f'https://api.github.com/repos/{repo}/{path}',private=True)
    found = candidates(now,read)
    def flag(label):
        found[hashlib.sha256(label.encode()).hexdigest()[:24]]=(now.isoformat(),-1,label,0,0)
        print('Review needed:',label)
    for league in ('ADL','FAFL'):
        try:
            if not snapshot(league):
                flag(league+'-snapshot')
        except (OSError, ValueError, KeyError, TypeError):
            flag(league+'-snapshot')
    report=reporter_state()
    coverage=document('data/guardian_coverage.json')[0]
    if any(now-datetime.fromisoformat(ts)>timedelta(minutes=45)
           for ts in (report['healthyAt'],coverage['checkedAt'])):
        flag('heartbeat')
    print('Checked both GM dashboards, shared Commissioner and Guardian.')
    if not found:
        return
    history = admit(document(guardian_budget.PATH)[0],now,private)
    if history is None:
        print('Private work deferred by reserve policy.')
        return
    # Keep one of the two daily slots available for an actual repair.
    if any(now-datetime.fromisoformat(r['created_at'])<timedelta(days=1)
           and not r['display_title'].startswith('Investigation fix-') for r in history):
        print('Private diagnosis slot used; preserving the repair slot.')
        return
    inputs = select(found,[r for r in history if now-datetime.fromisoformat(r['created_at']) < timedelta(hours=49)],now)
    if not inputs:
        print('No additional eligible investigation.')
        return
    req = Request(f'https://api.github.com/repos/{REPO}/actions/workflows/{WORKER}/dispatches',
                  headers={'Authorization':'Bearer '+os.environ['PRIVATE_REPORT_TOKEN'],
                           'Content-Type':'application/json'},
                  data=json.dumps({'ref':'main','inputs':inputs}).encode())
    with urlopen(req,timeout=15) as response:
        print('Requested private review. Completion tracked privately.')


if __name__ == '__main__':
    main()
