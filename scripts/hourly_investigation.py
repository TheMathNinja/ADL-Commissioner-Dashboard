"""Free hourly triage. Pass only opaque run identifiers to the private worker."""
import hashlib
import json
import os
from datetime import datetime, timezone, timedelta
from urllib.request import Request, urlopen
from guardian_fallback import document, private, get_json, REPO
import guardian_budget

REPOS = ['TheMathNinja/'+name for name in (
    'ADL-GM-Dashboard','FAFL-GM-Dashboard','ADL-Commissioner-Dashboard')] + [REPO]
WORKER = 'private-investigation.yml'
SCAN = 'hourly-investigation.yml'


def affordable(record, now):
    try:
        b = record['billing']
        return (guardian_budget.tier(record, now) == 0 and record['forecastVerified'] is True
                and record['discretionaryPaused'] is False and b['plan'] == 'free'
                and b['billedActionsUSD'] == 0
                and now - datetime.fromisoformat(b['checkedAt']) <= timedelta(hours=12)
                and record['projectedMonthEnd'] + 60 <= min(1500, b['includedMinutes']-500)
                and b['remainingLinuxEquivalentMinutes'] >= 560)
    except (KeyError, TypeError, ValueError):
        return False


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
    report=get_json('https://raw.githubusercontent.com/'+REPOS[2]+'/main/data/workflow_failure_email_state.json')
    coverage=document('data/guardian_coverage.json')[0]
    if any(now-datetime.fromisoformat(ts)>timedelta(minutes=45)
           for ts in (report['healthyAt'],coverage['checkedAt'])):
        flag('heartbeat')
    print('Checked both GM dashboards, shared Commissioner and Guardian.')
    if not found:
        return
    if not affordable(document(guardian_budget.PATH)[0],now):
        print('Private work deferred by reserve policy.')
        return
    since = (now-timedelta(hours=49)).strftime('%Y-%m-%dT%H:%M:%SZ')
    history = private(f'actions/workflows/{WORKER}/runs?per_page=100&created=%3E%3D'+since)
    inputs = select(found,history['workflow_runs'],now)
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
