"""Mirror only issued owner notices. No policy decisions, public posts or retries."""
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import urllib.parse
import urllib.request

from github_email_receipt import deliver

# Pinned separately from the credentials so swapped bot tokens fail closed.
TEAMS = {'ADL':'T4J248JR0','FAFL':'T6S08BZB8'}
KINDS = {'ADL': {'in-season','offseason'}, 'FAFL': {'login','auction','lineup','review'}}


def queue_fafl(incident, recipients, key):
    directory = os.getenv('INACTIVITY_OUTBOX')
    if not directory:
        return
    try:
        kind = incident['rule'] if incident['status']=='watch' else 'review'
        item = dict(league='FAFL', kind=kind, team=incident['franchise'],
                    recipients=list(recipients), event=hashlib.sha256(key.encode()).hexdigest())
        Path(directory).mkdir(exist_ok=True, mode=0o700)
        with tempfile.NamedTemporaryFile('w', dir=directory, delete=False, suffix='.json') as f:
            json.dump(item,f)
    except Exception:
        print('::warning::FAFL Slack outbox unavailable. Check the owner notice separately.')


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args):
        return None


def slack(method, **data):
    token = os.environ['BYLAWS_BOT_TOKEN']
    if not token.startswith('xoxb-'):
        raise ValueError('bot access required')
    req = urllib.request.Request('https://slack.com/api/'+method,
        data=urllib.parse.urlencode(data).encode(),
        headers={'Authorization':'Bearer '+token})
    with urllib.request.build_opener(NoRedirect()).open(req, timeout=6) as response:
        result = json.load(response)
    if result.get('ok') is not True:
        raise RuntimeError('Slack request failed')
    return result


def message(league, kind, team):
    if kind not in KINDS[league] or not re.fullmatch(r"[\w .&'()-]{1,80}",team):
        raise ValueError('invalid notice')
    title = f'{league} • {team}'
    if league == 'ADL':
        detail = f'Your team received an ADL {kind} inactivity violation. Review the violation and required action in your email.'
    elif kind == 'review':
        detail = 'The commissioners are reviewing a repeat FAFL inactivity infraction. See your email for the notice. No new grace period applies.'
    else:
        action = {'login':'log in to the FAFL league page','auction':'submit an auction bid',
                  'lineup':'submit your current FAFL lineup'}[kind]
        detail = f'Your team is on FAFL inactivity watch. Please {action}. Check the original email for the deadline.'
    return title+'\n'+detail+' This reminder does not change the original notice or its timing.'


def send_notice(league, item, api=slack, claim=deliver):
    if item['league']!=league or not re.fullmatch('[a-f0-9]{64}',item['event']):
        raise ValueError('wrong notice')
    text = message(league,item['kind'],item['team'])
    team = TEAMS[league]
    auth = api('auth.test')
    if auth.get('team_id')!=team or not auth.get('bot_id'):
        raise ValueError('unverified workspace')
    recipients=item['recipients']
    if not isinstance(recipients,list) or not recipients:
        raise ValueError('missing recipient')
    users=set()
    for address in recipients:
        address=address.strip().lower()
        if not re.fullmatch(r'[^\s,;<>@]+@[^\s,;<>@]+\.[^\s,;<>@]+',address):
            raise ValueError('invalid recipient')
        user=api('users.lookupByEmail',email=address)['user']
        uid=user['id']
        if (user.get('team_id')!=team or user.get('deleted') is not False
                or user.get('is_bot') is not False or user.get('is_app_user')
                or user.get('is_stranger') or not re.fullmatch('U[A-Z0-9]{8,}',uid)
                or user['profile']['email'].strip().lower()!=address):
            raise ValueError('unverified member')
        users.add(uid)
    for uid in sorted(users):
        def post():
            result=api('chat.postMessage',channel=uid,text=text,mrkdwn='false',
                       unfurl_links='false',unfurl_media='false')
            if not re.fullmatch('D[A-Z0-9]+',result.get('channel','')) or not result.get('ts'):
                raise RuntimeError('DM receipt unavailable')
        claim('inactivity-dm:'+league+':'+item['event']+':'+uid,post)


def main(league):
    folder=Path(os.environ['INACTIVITY_OUTBOX'])
    failed=0
    for path in folder.glob('*.json'):
        try:
            send_notice(league,json.loads(path.read_text()))
        except Exception:
            failed+=1
        finally:
            path.unlink(missing_ok=True)
    if failed:
        raise SystemExit(f'::error::{league} inactivity Slack delivery unverified for {failed} notice(s). Check bot access, owner matches and receipts. Do not replay email.')


if __name__=='__main__':
    main(sys.argv[1])
