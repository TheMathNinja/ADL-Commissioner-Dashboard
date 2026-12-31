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


def queue_fafl(incident, recipients, key, body):
    directory = os.getenv('INACTIVITY_OUTBOX')
    if not directory:
        return
    try:
        kind = incident['rule'] if incident['status']=='watch' else 'review'
        item = dict(league='FAFL', kind=kind, team=incident['franchise'],
                    body=body, recipients=list(recipients), event=hashlib.sha256(key.encode()).hexdigest())
        Path(directory).mkdir(exist_ok=True, mode=0o700)
        with tempfile.NamedTemporaryFile('w', dir=directory, delete=False, suffix='.pending') as f:
            json.dump(item,f)
        Path(f.name).rename(Path(f.name).with_suffix('.json'))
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


def message(league, kind, body):
    # Only the first line (the redundant owner email subject) is omitted.
    if kind not in KINDS[league] or not isinstance(body,str):
        raise ValueError('invalid owner notice')
    _, _, text = body.replace('\r\n','\n').partition('\n')
    text = text.strip()
    if not text or len(text)>39000:
        raise ValueError('missing or oversized owner notice')
    return text


PINNED = {('ADL', 'CHI'): ('f43b00e31f55933e9783c7acfeaad26dd8a605b16e9bba4c44aa56e149ad464f',
                  '51fc26deae6de66eb65915a244163a6f63849f4830a38e1592d2870e1bf61cd4'),
 ('ADL', 'CLE'): ('026e554a02f0078b32fb615b43495b827884348f8c16018741119be288d50aee',
                  'a5c179515c06efb2701c2365081c5d103bd35af94723286e45d5c89e051b1eb1'),
 ('ADL', 'HOU'): ('d5fe2f0cdddfefa6343169e8600d53f87c571b139c81d9fba4c1c68af59f21b1',
                  '4dbdb58d4d10e13f2a54f66cb1b3d919b465f48809f8b8b78eb4dde61659d423'),
 ('ADL', 'LAR'): ('4eaf15b66a8d8ad0e188c35dbab2f2ae5796c0e85849ceb7d1687faca0ba90eb',
                  '4dbe5625d94c45beaaf0843a8baa4d1c2c62d66b126d32c611274d9bfc52f059'),
 ('ADL', 'PIT'): ('5f38704254f26b63468f8891f05bbe8cab9dd6419a1de1a0893b140806dd7f49',
                  '941682429fe8972bee2689728db6dfaa11ab3fa04dc741bb4d2dcc4b80ac7a3f')}


PINNED.update({('FAFL', 'Buffalo Bills'): ('1eb49a09b42b5c223940408399de058fd214bf50bbb667d49951eb19f6f929e1',
                             '6fa7ff7e45b6e86bf9d6da25cc3a63d59ac2c8e1a054a7b9a2e87533efe26269'),
 ('FAFL', 'Green Bay Packers'): ('db5b488e4932a1c286e279ad17f4dd9e90d515e8e8bce302f91e2647ce924886',
                                 'f7e8d367bc2fbd2e98e555276079101750424abfbf10c4a9e7de0852f7549a59'),
 ('FAFL', 'Los Angeles Rams'): ('ccf144cfb958b354dc2366c671186ea8c8f1e4a973f0632d719e82d5923b9f72',
                                '7f85887a894def2c1b3e0076b99b468aeb627a49396756790dee656ae8afb294'),
 ('FAFL', 'Tampa Bay Buccaneers'): ('8503f6ca8234368dedf0f6cbd60e5ece21b1020a3cdad8ddf5d0afd8171f15b6', None)})


def confirmed_address(league, team, recipients, api):
    route = PINNED.get((league,team))
    if not route:
        return recipients
    scope = league+'|'+team+'|'
    def digest(value):
        return hashlib.sha256((scope+value).encode()).hexdigest()
    addresses = sorted({address.strip().lower() for address in recipients})
    if digest('|'.join(addresses)) != route[0]:
        raise ValueError('Owner contacts changed. Recheck the approved mapping.')
    if route[1] is None:
        return []  # Confirmed email-only owner.
    cursor = ''
    for _ in range(5):
        page = api('users.list',limit=200,cursor=cursor)
        for member in page['members']:
            address = (member.get('profile') or {}).get('email','').strip().lower()
            if address and digest(member['id']+'|'+address) == route[1]:
                return [address]
        cursor = (page.get('response_metadata') or {}).get('next_cursor')
        if not cursor:
            break
    raise ValueError('Approved Slack identity unavailable')


def verified_profiles(league, code, recipients, api):
    """Return the profiles from the same workspace and address checks used for DMs."""
    team = TEAMS[league]
    auth = api('auth.test')
    if auth.get('team_id')!=team or not auth.get('bot_id'):
        raise ValueError('unverified workspace')
    if not isinstance(recipients,list) or not recipients:
        raise ValueError('missing recipient')
    profiles = {}
    for address in confirmed_address(league,code,recipients,api):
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
        route = PINNED.get((league,code))
        if route and hashlib.sha256('|'.join([league,code,uid,address]).encode()).hexdigest()!=route[1]:
            raise ValueError('Slack identity changed')
        profiles[uid] = user['profile']
    return profiles


def verified_users(league, code, recipients, api):
    return sorted(verified_profiles(league, code, recipients, api))


def send_notice(league, item, api=slack, claim=deliver):
    if item['league']!=league or not re.fullmatch('[a-f0-9]{64}',item['event']):
        raise ValueError('wrong notice')
    text = message(league,item['kind'],item['body'])
    users = verified_users(league, item['team'], item['recipients'], api)
    for uid in sorted(users):
        def post():
            result=api('chat.postMessage',channel=uid,text=text,mrkdwn='false',parse='none',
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
    if failed or (folder/'.failed').exists():
        raise SystemExit(f'::error::{league} inactivity Slack delivery unverified for {failed} notice(s). Check bot access, owner matches and receipts. Do not replay email.')


if __name__=='__main__':
    main(sys.argv[1])
