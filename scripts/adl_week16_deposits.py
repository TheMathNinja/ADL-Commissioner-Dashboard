"""Reconcile binding Week 16 ADL deposits. Never mark an advance paid."""
import csv
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from html import escape
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import adl_deposit_report as draft
from fafl_inactivity import MFL, recipient_addresses
from github_email_receipt import deliver
from inactivity_slack import slack, verified_profiles
from nfl_teams import MFL_TEAMS

ET = draft.ET


def require(test, message):
    if not test:
        raise ValueError(message)


def deadline(schedule):
    games = [datetime.fromtimestamp(int(g['kickoff']), ET) for g in schedule['matchup']]
    sundays = [t for t in games if t.weekday() == 6]
    require(str(schedule['week']) == '17' and len(games) == 16
            and len({t.date() for t in sundays}) == 1, 'Incomplete Week 17 schedule')
    return min(sundays)


def active_years(rows, codes):
    years = Counter()
    for row in rows:
        if row['ROSTER'] == 'ACTIVE_ROSTER':
            value = int(row['YEARS'])
            require(value >= 0, 'Negative contract years')
            years[codes[row['FRANCHISE']]] += value
    require(years.keys() == MFL_TEAMS, 'Incomplete active roster coverage')
    return years


def pick_counts(season, teams, inventory):
    counts = Counter((teams[holder], year, rd) for (year, rd, _), holder in inventory.items())
    return {code: [counts[code, year, rd] for year in (season+1, season+2)
                   for rd in (1, 2, 3)] for code in teams.values()}


def criteria(picks, years, penalty, limit):
    points = sum(n * weight for n, weight in zip(picks, [2, 1, .5]*2, strict=True))
    reasons = {}
    if points < 6:
        reasons['DC'] = f'{points:g} draft capital points (below 6)'
    if years > 100:
        reasons['CY'] = f'{years} active roster contract years (over 100)'
    if penalty > limit:
        reasons["CP"] = f"${penalty:.2f}m in future cap penalties (over ${limit:.2f}m)"
    return points, reasons


class Ledger:
    def __init__(self):
        from google.auth.transport.requests import AuthorizedSession
        from google.oauth2.service_account import Credentials
        info = json.loads(os.environ['GOOGLE_SERVICE_ACCOUNT_JSON'])
        self.session = AuthorizedSession(Credentials.from_service_account_info(
            info, scopes=['https://www.googleapis.com/auth/spreadsheets']))
        self.url = ('https://sheets.googleapis.com/v4/spreadsheets/'
                    + os.environ['CONTRACT_ADMIN_SHEET_ID'] + '/values')

    def get(self, *ranges, mode='UNFORMATTED_VALUE'):
        r = self.session.get(self.url+':batchGet', params={'ranges': ranges,
                             'valueRenderOption': mode}, timeout=30)
        r.raise_for_status()
        return [v['values'] for v in r.json()['valueRanges']]

    def update(self, entries):
        r = self.session.post(self.url+':batchUpdate', json={'valueInputOption': 'RAW',
            'data': [{'range': 'Deposits!'+key, 'values': rows}
                     for key, rows in entries.items()]}, timeout=30)
        r.raise_for_status()


def payment_link(formula, year, fee):
    match = re.fullmatch(r'=HYPERLINK\("(https://www\.leaguesafe\.com/join/\d+/analytics-dynasty-league-'
                         + str(year) + r')",\s*"' + str(year) + r'"\)', formula, re.I)
    require(match, 'Set Deposits A1 to the new ADL LeagueSafe hyperlink and year')
    link = match[1]
    require(f'Pay your ${fee:.2f} fantasy league dues for Analytics Dynasty League {year} now!'
            in draft.read(link), 'LeagueSafe title, season or fee mismatch')
    return link


def money(value):
    require(type(value) in (float, int), 'Missing or invalid amount')
    return Decimal(str(value)).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)


def reconcile(book, season, years, picks, write):
    rows, cap, nfc, afc = book.get('Deposits!A1:Q34', "'FT/5YO $'!L4",
                                 "'NFC Sal Adj'!I1:J1", "'AFC Sal Adj'!I1:J1")
    year = season+1
    require(nfc == afc == [[f'{season} PEN', f'{year} PEN']], 'Review Contract Admin season')
    limit = (money(cap[0][0]) / 10).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
    require(limit > 0 and str(rows[0][0]) == str(year) and rows[0][15] == 'Deposit Paid',
            'Check Deposits year, cap and columns')
    frozen = len(rows[0]) > 16 and rows[0][16] == year
    teams = [r[0] for r in rows[2:]]
    require(len(teams) == 32 and set(teams) == MFL_TEAMS, 'Check Deposits team identities')
    changes = {}
    if not frozen:
        changes = {'Q1': [[year]], 'Q3:Q34': [[float(money(r[11]))] for r in rows[2:]]}
    for key, expected, start, end in [('B3:G34', [picks[c] for c in teams], 1, 7),
                                      ('J3:J34', [[years[c]] for c in teams], 9, 10)]:
        if [r[start:end] for r in rows[2:]] != expected:
            changes[key] = expected
    if changes and write:
        book.update(changes)
        rows, = book.get('Deposits!A1:Q34')
        require(rows[0][16] == year and teams == [r[0] for r in rows[2:]], 'Snapshot write failed')
    pending = {}
    for r in rows[2:]:
        code = r[0]
        paid = r[15] if len(r) > 15 else ''
        require(paid in ('', 0, 1), 'Unexpected payment marker')
        penalty = money(r[11])
        points, reasons = criteria(picks[code], years[code], penalty, limit)
        if write or not changes:
            flags = ['YES' if key in reasons else 'No'.upper() for key in ('DC', 'CY', 'CP')]
            require(r[1:7] == picks[code] and r[7] == points and r[9] == years[code]
                    and money(r[16]) == penalty and [r[8], r[10], r[12]] == flags
                    and r[13] == ('YES' if reasons else 'No'.upper())
                    and r[14] == (', '.join(reasons) or 'N/A'), 'Check Deposits formulas for '+code)
        if reasons and not paid:
            pending[code] = reasons
    if season == 2026:
        require(set(pending) <= {'SEA', 'BUF'}, 'Unexpected 2026 collection list')
    print('Reviewed 32 teams. Unpaid count:', len(pending), 'Snapshot changes:', len(changes))
    return pending


@dataclass(frozen=True)
class Recipient:
    email: str
    uid: str
    first_name: str


@dataclass(frozen=True)
class Notice:
    subject: str
    email_html: str
    slack_text: str


def first_name(profile, franchise):
    # Use the verified GM's profile, never an email prefix or a team nickname.
    for value in (profile.get('first_name'), profile.get('real_name'), franchise.get('owner_name')):
        words = (value or '').split()
        if not words:
            continue
        name = words[0]
        if name.endswith(',') and len(words) > 1:
            name = words[1]
        if (name.upper() not in MFL_TEAMS and len(name) <= 40
                and name[0].isalpha() and all(c.isalpha() or c in ".'’-" for c in name)):
            return name
    return 'there'


def notice(name, year, reasons, fee, earned, due, link):
    amount = draft.dollars(fee)
    when = f'{due:%A, %B} {due.day}, {due.year} at {due:%I:%M %p} ET'.replace(' at 0', ' at ')
    subject = f'ADL {year} league fee deposit due {due:%B} {due.day}'
    reason = escape(' and '.join(reasons.values()), quote=False)

    def render(html):
        def anchor(url, label):
            if html:
                return f'<a href="{escape(url)}">{label}</a>'
            return f'<{url}|{label}>'

        rule = anchor(draft.SECTION, 'ADL § XIV-D')
        payment = anchor(link, f'{amount} deposit')
        paragraphs = [
            f'Hi {escape(name, quote=False)},',
            f'At the Week 16 salary snapshot, your team had {reason}. '
            f'Under {rule}, your {payment} is due {when}.',
        ]
        if earned >= fee:
            paragraphs.append(f'You’ve secured {draft.dollars(earned)} in winnings. '
                              f'If you’d like us to apply {amount} of those winnings to your deposit, '
                              'please let Mike know by the deadline.')
        paragraphs.append('Missing the deadline without an approved exception means forfeiting this season’s '
                          'earnings and losing the ability to trade future picks. If you’ve already paid, '
                          'please let Mike know so we can reconcile the record. '
                          'Please reach out with any questions you may have.\nThanks!\nThe ADL Commissioners')
        if html:
            return '\n'.join('<p>' + p.replace('\n', '<br>') + '</p>' for p in paragraphs)
        return '\n\n'.join(paragraphs)

    return Notice(subject, render(True), render(False))


def routes(franchises, teams, pending):
    wanted = set(pending) | {'CHI'}
    routes = {}
    for franchise in franchises:
        code = teams[franchise['id']]
        if code not in wanted:
            continue
        emails = recipient_addresses(franchise.get('email','').replace(';',','))
        profiles = verified_profiles('ADL', code, emails, slack)
        # CHI's complete set of MFL aliases is verified before choosing the CC address.
        if code == 'CHI':
            emails = [draft.OWNER]
        require(len(profiles) == 1 and len(emails) == 1, 'Review owner mapping for '+code)
        (uid, profile), = profiles.items()
        routes[code] = Recipient(emails[0], uid, first_name(profile, franchise))
    require(routes.keys() == wanted and len({r.uid for r in routes.values()}) == len(routes)
            and routes['CHI'].uid == 'U4JQ0T3NZ', 'Check ADL commissioner route')
    return routes


def dm(uid, body):
    result = slack('chat.postMessage', channel=uid, text=body, mrkdwn='true',
                   unfurl_links='false', unfurl_media='false')
    require(re.fullmatch('D[A-Z0-9]+', result.get('channel','')) and result.get('ts'),
            'Missing private DM receipt')


def send(year, code, message, directory):
    recipient = directory[code]
    owner = directory['CHI'].uid
    key = f'adl-week16-deposit:{year}:{code}:'
    msg = f'*{message.subject}*\n\n{message.slack_text}'
    tasks = [('email', lambda: draft.mail.send_email(
                 message.subject, message.email_html, key+'email', to=recipient.email,
                 cc=draft.OWNER if recipient.email != draft.OWNER else None, html=True)),
             ('dm', lambda: dm(recipient.uid, msg))]
    if recipient.uid != owner:
        tasks.append(('copy', lambda: dm(owner, f'Commissioner copy for {code}\n'+msg)))
    failures = []
    for channel, callback in tasks:
        try:
            accepted = deliver(key+channel, callback)
            print(channel, 'accepted' if accepted else 'already accepted')
        except Exception as e:
            failures.append(channel+' '+type(e).__name__)
    return failures


def issue_time(season, due, week16):
    # The calendar follows fantasy weeks, including Week 17 Sundays in January.
    issue = (due - timedelta(days=6)).replace(hour=23, minute=30, second=0, microsecond=0)
    games = week16['matchup']
    teams = [team['id'] for game in games for team in game['team']]
    times = [datetime.fromtimestamp(int(game['kickoff']), ET) for game in games]
    require(str(week16['week']) == '16' and len(games) == 16 and len(teams) == 32
            and set(teams) == MFL_TEAMS and issue.weekday() == 0
            and issue.year - (issue.month == 1) == season
            and all(-5 <= (t.date() - issue.date()).days <= 0 for t in times)
            and max(times) <= issue, 'Review Week 16 kickoff dates before deposit rollover')
    return issue, max(times)


def prepare_snapshot(now, issue, final_kickoff, write):
    # Start the ordinary immutable cap package before score processing. The GM
    # dashboard already reuses its completion marker on preliminary rollover.
    if (write and os.getenv('GITHUB_EVENT_NAME') == 'schedule'
            and now.date() == issue.date() and now >= max(final_kickoff, issue - timedelta(minutes=45))):
        subprocess.run(['gh', 'workflow', 'run', 'weekly_salary_cap_accounting.yml',
                        '--repo', os.environ['GITHUB_REPOSITORY'], '--ref', 'main',
                        '-f', 'snapshot_week=16', '-f', 'week16_rollover=true',
                        '-f', 'authorize_official_snapshot=true'], check=True, timeout=30)
        print('Requested Week 16 certification. Delivery will resume after writeback.')
        return
    require(now < issue, 'Missing certified Week 16 salary snapshot after issue time')
    print('Waiting for the Week 16 rollover')


def balances(ledger, season):
    require((ledger['season'], ledger['league']) == (season, 'ADL')
            and ledger['throughWeek'] in (15, 16), 'Check ADL payout season and week')
    earned = {row['code']: min(money(row['earned']), money(row['payout'])) for row in ledger['teams']}
    require(earned.keys() == MFL_TEAMS and len(ledger['teams']) == 32, 'Incomplete payouts')
    return earned


def secured_winnings(season, issue):
    # Monday normally still shows official Week 15. If the preliminary refresh
    # has won the race, cap the available balance at the last official awards.
    ledger = json.loads(draft.read(draft.PAYOUTS+'payouts-data.json'))
    available = balances(ledger, season)
    if ledger['scoreStatus'] == 'official':
        print('Confirmed winnings through Week', ledger['throughWeek'])
        return available
    require((ledger['throughWeek'], ledger['scoreStatus']) == (16, 'unofficial'),
            'Unverified payout publication')
    path = 'docs/payouts/payouts-data.json'
    repo = 'TheMathNinja/ADL-GM-Dashboard'
    before = (issue - timedelta(days=1)).astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    commits = json.loads(draft.read(f'https://api.github.com/repos/{repo}/commits?sha=main'
                                    f'&path={path}&until={before}&per_page=1'))
    require(len(commits) == 1 and re.fullmatch('[0-9a-f]{40}', commits[0]['sha']),
            'Missing prior official payout revision')
    previous = json.loads(draft.read(f"https://raw.githubusercontent.com/{repo}/{commits[0]['sha']}/{path}"))
    require((previous['scoreStatus'], previous['throughWeek']) == ('official', 15),
            'Unverified Week 15 winnings')
    confirmed = balances(previous, season)
    print('Using confirmed Week 15 winnings while Week 16 is preliminary')
    return {code: min(confirmed[code], available[code]) for code in MFL_TEAMS}


def main(write):
    now = datetime.now(ET)
    season = now.year - (now.month == 1)
    if now.month not in (12, 1) or (now.month == 12 and now.day < 15) or (now.month == 1 and now.day > 10):
        print('Outside the ADL deposit season')
        return
    due = deadline(draft.mfl(season, 'nflSchedule', W=17))
    if now >= due:
        print('Collection window closed. No automatic late notices.')
        return
    issue, last_kickoff = issue_time(season, due, draft.mfl(season, 'nflSchedule', W=16))
    print('Future League Deposit Requirements Issued:', issue.isoformat(), 'Due:', due.isoformat())
    root = Path('data/cap_accounting') / str(season)
    prefix = f'{season}w16_ADLsalarycap'
    marker = root / (prefix+'complete.csv')
    if not marker.exists():
        if (root / (prefix+'metadata.csv')).exists() or (root/'snapshots'/(prefix+'snapshot.csv')).exists():
            require(now < issue, 'Incomplete Week 16 certification. Check the existing cap package.')
            print('Week 16 capture already exists. Awaiting certification.')
            return
        prepare_snapshot(now, issue, last_kickoff, write)
        return
    with marker.open() as f:
        record, = csv.DictReader(f)
    with (root / (prefix+'metadata.csv')).open() as f:
        metadata, = csv.DictReader(f)
    completed = datetime.fromisoformat(record['completed_at_utc'])
    cutoff = datetime.fromisoformat(metadata['snapshot_taken_at_utc']).replace(tzinfo=timezone.utc)
    require(all(r['season'] == str(season) and r['week'] == '16' for r in (record, metadata))
            and last_kickoff <= cutoff <= completed <= now, 'Incorrect Week 16 snapshot or completion marker')
    # A warm scheduled worker avoids depending on a perfectly punctual cron.
    # Recheck the clock before reading payments and again for each notice.
    if write and timedelta(0) < issue - now <= timedelta(minutes=15):
        time.sleep(max(0, (issue - datetime.now(ET)).total_seconds()))
        now = datetime.now(ET)
    client = MFL(season)
    client.login()
    league = json.loads(client.read(
        f'https://api.myfantasyleague.com/{season}/export?TYPE=league&L=60206&JSON=1'))['league']
    teams = draft.franchises(league)
    require(str(league['id']) == '60206', 'Wrong MFL league')
    franchises = league['franchises']['franchise']
    with (root/'snapshots'/(prefix+'snapshot.csv')).open() as f:
        years = active_years(csv.DictReader(f), {r['name']: teams[r['id']] for r in franchises})
    inventory = draft.cutoff_inventory(season, teams, draft.mfl(season, 'futureDraftPicks', L=60206),
                                       draft.mfl(season, 'transactions', L=60206), cutoff)
    book = Ledger()
    formula, = book.get('Deposits!A1', mode='FORMULA')
    rules = ' '.join(draft.read(draft.BYLAWS+'/export?format=txt').split())
    fee = Decimal(re.search(r'pay an annual \$(\d+(?:\.\d+)?) ADL fantasy football league fee', rules)[1])
    require(all(phrase in rules for phrase in ('exceeding 100 Contract Years on their Active Roster',
            'exceeding 10% of the present ADL Salary Cap', 'less than 6', 'First Kickoff, Sunday of Week 17')),
            'Review ADL deposit rules')
    link = payment_link(formula[0][0], season+1, fee)
    pending = reconcile(book, season, years, pick_counts(season, teams, inventory), write)
    if not pending or now < issue:
        return
    earned = secured_winnings(season, issue)
    directory = routes(franchises, teams, pending)
    failures = []
    for code, reasons in pending.items():
        message = notice(directory[code].first_name, season+1, reasons, fee, earned[code], due, link)
        if write:
            require(issue <= datetime.now(ET) < due, 'Outside deposit issue window')
            failures.extend(send(season+1, code, message, directory))
        else:
            require(f'href="{escape(link)}"' in message.email_html and f'<{link}|' in message.slack_text
                    and draft.SECTION in message.email_html and draft.SECTION in message.slack_text,
                    'Missing deposit or bylaws link')
            print('Verified both notice formats and recipient routes. Dry run only.',
                  'Neutral greeting.' if directory[code].first_name == 'there' else 'First name resolved.')
    require(not failures, 'Review delivery receipts: '+', '.join(failures))


if __name__ == '__main__':
    main(sys.argv[1:] == ['--send'])
