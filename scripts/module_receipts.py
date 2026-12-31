"""Bounded public GETs. Never submit credentials, forms, dispatches or notifications."""
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from urllib.request import urlopen, Request
import json
import math
import time

BASE = 'https://themathninja.github.io/'
RAW = 'https://raw.githubusercontent.com/TheMathNinja/ADL-GM-Dashboard/main/docs/team-tools/board.json'
TOOLS = ['ext/', 'cap/', 'comp/']
PAGES = [league+'-GM-Dashboard/'+path for league in ('ADL','FAFL')
         for path in ['', 'bonus-games/', 'gameday/', 'payouts/', 'playoff-picture/', 'trophy-room/']+
         (['war-room/']+TOOLS if league=='ADL' else ['model.html'])]
PAGES += ['ADL-Commissioner-Dashboard/'+path for path in
          ['', 'commissioner-alerts.html','daily-roster-snapshots.html','nfl-cap.html',
           'nfl-contracts.html','nfl-realism-report.html','salary-cap-accounting.html','saladjcurator.html']]


def equal_money(value, expected):
    return Decimal(str(value)).quantize(Decimal('.01'), rounding=ROUND_HALF_UP) == Decimal(str(expected))


def validate(d, now):
    issues = set()
    teams = {t['id'] for t in d['teams']}
    if len(teams)!=32 or len(d['teams'])!=32 or {q['team'] for q in d['quotes']}!=teams:
        issues.add('team-coverage')
    for t in d['teams']:
        p=t['projection']
        paid=[r['prev_salary'] for r in t['roster'] if r['paid']]
        spending=sum(paid)+max(0,45-len(paid))*d['minimum']+t['adjustment']
        if not paid or not equal_money(spending,t['spend']['spending']):
            issues.add('cap-spending')
        n=p['weeks']
        if (len(t['finals'])!=17 or n not in range(18) or
                any(x is not None for x in t['finals'][n:]) or
                not equal_money((sum(t['finals'][:n])+(17-n)*spending)/17,p['projected_average'])):
            issues.add('cap-projection')
    if len({(q['conference'],q['id']) for q in d['quotes']})!=len(d['quotes']):
        issues.add('duplicate-player')
    for q in d['quotes']:
        if ([row[0] for row in q['prices']]!=list(range(1,7-q['years'])) or
                any(len(row)!=4 or not all(math.isfinite(x) for x in row) or row[1]<2.01
                    for row in q['prices'])):
            issues.add('extension-terms')
    c=d['comp']
    if (len({t['franchise_id'] for t in c['teams']})!=32 or
            any(not c['conferences'][k]['display'] for k in ('AFC','NFC'))):
        issues.add('comp-board')
    for key,date in [('roster',d['rosterDate']),('comp',c['built_at']),('score',d['scoreDate'])]:
        ts=datetime.fromisoformat(date.removesuffix(' UTC')).replace(tzinfo=timezone.utc)
        age=(now-ts).total_seconds()
        if age < -300 or (now.month in (9,10,11,12) and age > (8*86400 if key=='score' else 36*3600)):
            issues.add(key+'-age-review')
    return sorted(issues)


def fetch(url):
    with urlopen(Request(url,headers={'User-Agent':'League-publication-check'}),timeout=5) as r:
        if r.status!=200 or r.url!=url:
            raise ValueError('unexpected destination')
        return r.read(4000000).decode('utf-8')


def forecast_review(league, snapshot):
    if snapshot.get('league') != league or len(snapshot.get('teams', [])) != 32:
        return ['forecast-coverage']
    if snapshot.get('complete') is True:
        return []
    def number(x):
        return type(x) in (float, int) and math.isfinite(x)
    gaps = set()
    for team in snapshot['teams']:
        opponents = team['opponentIds']
        if not number(team.get('projectedScore')):
            gaps.add('forecast-points')
        for other in opponents:
            win = ((team.get('liveMatchups') or {}).get(other) or {}).get('win')
            if not number(win) or not 0 <= win <= 1:
                gaps.add('forecast-odds')
        if len(opponents) == 2 and snapshot['week'] > 12:
            win = (team.get('postseasonWin') or {}).get('win')
            if not number(win) or not 0 <= win <= 1:
                gaps.add('forecast-series')
    if any(snapshot.get(k) for k in ('forecastsPending','pregameInjuryRefreshPending','liveProbabilityUnavailable')):
        gaps.add('forecast-pending')
    return sorted(gaps)


def run(now, read=fetch):
    results=[]
    for path in dict.fromkeys(['calculation']+PAGES[now.hour%6::6]+
                              [p for p in PAGES if p.endswith('/gameday/')]):
        start=time.monotonic()
        try:
            if path=='calculation':
                review=validate(json.loads(read(RAW)),now)
            else:
                html=read(BASE+path).lower()
                review=[] if '<title' in html and len(html)>500 else ['document']
                if path.endswith('/gameday/'):
                    repo=path.split('/')[0]
                    url=f'https://raw.githubusercontent.com/TheMathNinja/{repo}/live-bonus-watch/live.json'
                    review.extend(forecast_review(repo.split('-')[0],json.loads(read(url))))
                if path.split('/')[-2] in ('ext','cap','comp') and '../team-tools/tools.js' not in html:
                    review.append('missing-script')
        except Exception as exc:
            review=[type(exc).__name__]
        elapsed=round(time.monotonic()-start,2)
        if elapsed>4:
            review.append('latency-review')
        results.append(dict(path=path,at=now.isoformat(),seconds=elapsed,review=review))
    return results


if __name__=='__main__':
    for record in run(datetime.now(timezone.utc)):
        print('MODULE_RECEIPT',json.dumps(record,sort_keys=True))
        if record['review']:
            print('::warning::Module requires independent confirmation: '+record['path'])
