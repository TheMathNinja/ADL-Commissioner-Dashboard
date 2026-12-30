"""Manual read-only directory check. Only a sealed report leaves this job."""
import collections
import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

from fafl_inactivity import MFL, recipient_addresses, rows
from inactivity_slack import TEAMS, NoRedirect

LEAGUES = {'ADL': '60206', 'FAFL': '22686'}


def slack(token, method, **params):
    if method not in ('auth.test', 'users.list', 'users.lookupByEmail'):
        raise ValueError('read only')
    request = urllib.request.Request('https://slack.com/api/' + method,
        data=urllib.parse.urlencode(params).encode(),
        headers={'Authorization': 'Bearer ' + token})
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=12) as response:
        result = json.load(response)
        scopes = response.headers.get('X-OAuth-Scopes', '')
        return result, set(map(str.strip, scopes.split(',')))


def member(user, workspace):
    if (user.get('team_id') != workspace or user.get('deleted') is not False
            or user.get('is_bot') is not False or user.get('is_app_user')
            or user.get('is_stranger') or not re.fullmatch('U[A-Z0-9]{8,}', user.get('id',''))):
        return None
    p = user.get('profile') or {}
    return dict(id=user['id'], username=user.get('name',''), display=p.get('display_name',''),
                email=p.get('email','').strip().lower())


def directory(client, league):
    time.sleep(1)
    query = urllib.parse.urlencode(dict(TYPE='league', L=LEAGUES[league], JSON='1'))
    data = json.loads(client.read(f'https://api.myfantasyleague.com/2026/export?{query}'))['league']
    teams = rows(data['franchises']['franchise'])
    if (str(data.get('id')) != LEAGUES[league] or len(teams) != 32
            or {f['id'] for f in teams} != {f'{i:04}' for i in range(1,33)}):
        raise ValueError('league identity or coverage')
    result = []
    for f in teams:
        try:
            emails = recipient_addresses(f.get('email','').replace(';',','))
        except ValueError:
            emails = []
        result.append(dict(id=f['id'], name=f['name'], emails=emails))
    return result


def compare(teams, members):
    index = collections.defaultdict(list)
    for m in members:
        if m['email']:
            index[m['email']].append(m['id'])
    counts = collections.Counter(e for team in teams for e in team['emails'])
    for team in teams:
        addresses = team['emails']
        team['matches'] = {e:index[e] for e in addresses}
        if not addresses:
            status = 'missing owner email'
        elif any(counts[e] > 1 or len(index[e]) > 1 for e in addresses):
            status = 'ambiguous'
        elif not all(index[e] for e in addresses):
            status = 'partial' if any(index[e] for e in addresses) else 'unmatched'
        else:
            status = 'exact' if len(addresses) == 1 else 'multiple recipients'
        team['status'] = status


def audit(league, report, call=slack):
    token = os.getenv(league + '_BYLAWS_BOT_TOKEN','').strip()
    if not token.startswith('xoxb-'):
        report['slack'] = 'missing bot token'
        return
    auth, scopes = call(token, 'auth.test')
    if not auth.get('ok') or not auth.get('bot_id') or auth.get('team_id') != TEAMS[league]:
        report['slack'] = 'authentication or workspace mismatch'
        return
    report['scopes'] = {k:k in scopes for k in ('users:read','users:read.email','chat:write')}
    members = {}
    cursor = ''
    for _ in range(5):
        page, _ = call(token, 'users.list', limit=200, cursor=cursor)
        if not page.get('ok'):
            if page.get('error') == 'missing_scope' and report['scopes']['users:read.email']:
                report['lookupOnly'] = True
                for email in sorted({e for f in report.get('teams',[]) for e in f['emails']}):
                    result, _ = call(token, 'users.lookupByEmail', email=email)
                    if result.get('error') == 'users_not_found':
                        continue
                    m = member(result['user'], TEAMS[league])
                    if not m or m['email'] != email:
                        raise ValueError('unverified lookup')
                    members[m['id']] = m
                break
            report['slack'] = 'membership access denied'
            return
        for u in page['members']:
            m = member(u, TEAMS[league])
            if m:
                members[m['id']] = m
        cursor = page.get('response_metadata',{}).get('next_cursor')
        if not cursor:
            break
    else:
        raise ValueError('incomplete pagination')
    report['members'] = list(members.values())
    if not any(m['email'] for m in members.values()):
        report['slack'] = 'no readable member emails'
        return
    report['slack'] = 'verified'
    compare(report.get('teams',[]), report['members'])


def main():
    report = dict(at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                  revision=os.environ['GITHUB_SHA'], run=os.environ['GITHUB_RUN_ID'])
    client = MFL()
    try:
        client.login()
    except Exception:
        client = None
    for league in LEAGUES:
        row = report[league] = {}
        if client:
            try:
                row['teams'] = directory(client, league)
            except Exception as exc:
                row['directory_error'] = type(exc).__name__
        else:
            row['directory_error'] = 'MFL login unavailable'
        try:
            audit(league, row)
        except urllib.error.HTTPError as exc:
            row['slack'] = 'HTTP ' + str(exc.code)
        except Exception as exc:
            row['slack'] = type(exc).__name__
    target = Path(os.environ['RUNNER_TEMP'])/'directory.cms'
    subprocess.run(['openssl','cms','-encrypt','-binary','-aes-256-gcm','-outform','DER',
                    '-out',str(target),'contracts/slack-audit-public.pem'],
                   input=json.dumps(report).encode(), check=True)
    print('Sealed audit ready. Inspect both league results privately before confirming coverage.')


if __name__ == '__main__':
    main()
