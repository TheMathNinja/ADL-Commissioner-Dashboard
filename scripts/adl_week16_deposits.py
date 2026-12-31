"""Reconcile binding Week 16 ADL deposits. Never mark an advance paid."""
import csv
import json
import os
import re
import sys
from collections import Counter
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import adl_deposit_report as draft
from fafl_inactivity import MFL, recipient_addresses
from github_email_receipt import deliver
from inactivity_slack import slack, verified_users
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


def notice(code, year, reasons, fee, earned, due, link):
    amount = draft.dollars(fee)
    when = f'{due:%A, %B} {due.day}, {due.year} at {due:%I:%M %p} ET'.replace(' at 0', ' at ')
    subject = f'ADL {year} league fee deposit for {code} — due {due:%B} {due.day}'
    body = (f'Hi {code},\n\n'
            f'At the Week 16 salary snapshot, your team had ' + ' and '.join(reasons.values()) + '. '
            f'Under ADL § XIV-D, your {amount} deposit is due by the first Sunday kickoff of Week 17 on '
            f'{when}. This nonrefundable advance covers your full {year} league fee. '
            'Only one deposit is required, even if multiple criteria apply.\n\n'
            f'Pay {amount} through LeagueSafe for ADL {year}:\n{link}\n\n')
    if earned >= fee:
        body += (f'You’ve secured {draft.dollars(earned)} in winnings. To avoid LeagueSafe fees, '
                 f'you can instead ask the commissioners by the same deadline to apply {amount} '
                 'of those winnings to your deposit. Please reply to the email or DM Mike directly. '
                 'We’ll only withhold it if you ask.\n\n')
    else:
        body += (f'You’ve secured {draft.dollars(earned)} in winnings, below the {amount} '
                 'required to cover the deposit from winnings.\n\n')
    body += ('Missing the deadline without an approved exception means forfeiting this season’s '
             'earnings and losing the ability to trade future picks. If you’ve already paid, '
             'please let Mike know so we can reconcile the record.\n\n'
             f'ADL Commissioners\nBylaws § XIV-D: {draft.SECTION}\nPayouts: {draft.PAYOUTS}')
    return subject, body


def routes(franchises, teams, pending):
    contacts = {teams[f['id']]: recipient_addresses(f.get('email','').replace(';',','))
                for f in franchises if teams[f['id']] in set(pending) | {'CHI'}}
    routes = {}
    for code, emails in contacts.items():
        users = verified_users('ADL', code, emails, slack)
        # CHI has multiple MFL addresses. verified_users checks the entire
        # approved address set and resolves it to the commissioner's single DM.
        if code == 'CHI':
            emails = [draft.OWNER]
        require(len(users) == 1 and len(emails) == 1, 'Review owner mapping for '+code)
        routes[code] = emails[0], users[0]
    require(len({u for _, u in routes.values()}) == len(routes)
            and routes['CHI'][1] == 'U4JQ0T3NZ', 'Check ADL commissioner route')
    return routes


def dm(uid, body):
    result = slack('chat.postMessage', channel=uid, text=body,
                   unfurl_links='false', unfurl_media='false')
    require(re.fullmatch('D[A-Z0-9]+', result.get('channel','')) and result.get('ts'),
            'Missing private DM receipt')


def send(year, code, subject, body, directory):
    email, uid = directory[code]
    owner = directory['CHI'][1]
    key = f'adl-week16-deposit:{year}:{code}:'
    msg = f'*{subject}*\n\n{body}'
    tasks = [('email', lambda: draft.mail.send_email(subject, body, key+'email', to=email,
                      cc=draft.OWNER if email != draft.OWNER else None)),
             ('dm', lambda: dm(uid, msg))]
    if uid != owner:
        tasks.append(('copy', lambda: dm(owner, f'Commissioner copy for {code}\n'+msg)))
    failures = []
    for channel, callback in tasks:
        try:
            accepted = deliver(key+channel, callback)
            print(channel, 'accepted' if accepted else 'already accepted')
        except Exception as e:
            failures.append(channel+' '+type(e).__name__)
    return failures


def main(write):
    now = datetime.now(ET)
    season = now.year - (now.month == 1)
    root = Path('data/cap_accounting') / str(season)
    prefix = f'{season}w16_ADLsalarycap'
    marker = root / (prefix+'complete.csv')
    if not marker.exists() and os.getenv('GITHUB_EVENT_NAME') == 'schedule':
        print('Waiting for certified Week 16 results')
        return
    with marker.open() as f:
        record, = csv.DictReader(f)
    cutoff = datetime.fromisoformat(record['completed_at_utc'])
    require(record['season'] == str(season) and record['week'] == '16'
            and cutoff <= now, 'Incorrect completion marker')
    due = deadline(draft.mfl(season, 'nflSchedule', W=17))
    if now >= due:
        print('Collection window closed. No automatic late notices.')
        return
    require(0 < (due-cutoff).days < 12, 'Review deposit timing')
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
    if not pending:
        return
    ledger = json.loads(draft.read(draft.PAYOUTS+'payouts-data.json'))
    require((ledger['season'], ledger['league'], ledger['throughWeek'], ledger['scoreStatus'])
            == (season, 'ADL', 16, 'official'), 'Waiting for official Week 16 payouts')
    earned = {row['code']: money(row['earned']) for row in ledger['teams']}
    require(earned.keys() == MFL_TEAMS and len(ledger['teams']) == 32, 'Incomplete payouts')
    directory = routes(franchises, teams, pending)
    failures = []
    for code, reasons in pending.items():
        subject, body = notice(code, season+1, reasons, fee, earned[code], due, link)
        if write:
            require(datetime.now(ET) < due, 'Deadline passed')
            failures.extend(send(season+1, code, subject, body, directory))
        else:
            print('Verified LeagueSafe, deposit, GM and commissioner routes. Dry run only.')
    require(not failures, 'Review delivery receipts: '+', '.join(failures))


if __name__ == '__main__':
    main(sys.argv[1:] == ['--send'])
