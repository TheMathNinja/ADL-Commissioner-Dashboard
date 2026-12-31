"""One dated request. No inputs, email, policy records or retries."""
import csv
import hashlib
import os
from datetime import datetime, timezone
from pathlib import Path

from inactivity_slack import send_notice, slack
from slack_directory_audit import audit

PINS = {'ADLCHI': '5a29109bd5e1df73ac822e3c51e3d15cc3df3c1555054c54f8a2bd1214f4cfa1', 'FAFLCHI': '3d859a170bab14447d8defe0534118c400037d3d7b31f9de1959756b3b68bd25', 'ADLDAL': '2ead48d64861a4dd8e6fb371248922eda7a65707cfe41deab6acf980cb9159f3', 'ADLLAR': '5ed3204571d78cd978d798ca8ae11c43bde1e5f212da8d6ed1c84879ea667601'}
PREVIEW = 'TEST ONLY — No inactivity violation or action required. Sample message follows.\n\n'


def pin(league, member):
    return hashlib.sha256('|'.join([league, member['id'], member['email'], member['username']]).encode()).hexdigest()


def verify(league, report):
    if report.get('slack') != 'verified' or not all(report['scopes'][s] for s in
            ('users:read', 'users:read.email', 'chat:write')):
        raise ValueError('Bot permissions unavailable')
    return {pin(league,m):m['email'] for m in report['members'] if m['email']}


def deliver_one(league, team, address, api=slack, send=send_notice):
    def checked(method, **params):
        if method == 'chat.postMessage' and team == 'CHI':
            params['text'] = PREVIEW + params['text']
        return api(method, **params)
    os.environ['BYLAWS_BOT_TOKEN'] = os.environ[league+'_BYLAWS_BOT_TOKEN']
    event = hashlib.sha256(f'dec31-2026-{league}-{team}'.encode()).hexdigest()
    item = dict(league=league,team=team,kind='in-season' if league=='ADL' else 'lineup',
                recipients=[address],event=event)
    send(league,item,api=checked)


def main():
    if datetime.now(timezone.utc).date().isoformat()!='2026-12-31':
        raise SystemExit('Request expired')
    with Path('data/inseason_inactivity/issued_violations_2026.csv').open() as f:
        issued = {r['violation_key'] for r in csv.DictReader(f)
                  if not r['rescinded_at'] and r['issued_at'].startswith('2026-12-29 ')}
    members = {}
    for league in ('ADL','FAFL'):
        report = {}
        audit(league,report)
        members[league] = verify(league,report)
        print(league,'workspace and scopes verified')
    for league,team in [('ADL','CHI'),('FAFL','CHI'),('ADL','DAL'),('ADL','LAR')]:
        if team!='CHI' and f'illegal_lineup|2026|{team}|16' not in issued:
            raise ValueError('Prior violation unavailable')
        deliver_one(league,team,members[league][PINS[league+team]])
        print(league, 'preview' if team=='CHI' else 'owner reminder', 'receipt confirmed')


if __name__ == '__main__':
    main()
