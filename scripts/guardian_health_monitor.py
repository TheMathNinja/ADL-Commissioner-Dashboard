"""Deadline assessment from a private, allowlisted timestamp ledger.

This module does not fetch Guardian source, roster snapshots or projections.
All fetched state and calculated details remain in memory or the private repo.
"""
if __package__:
    from .mfl_budget import CoordinationError, guarded_open
else:
    from mfl_budget import CoordinationError, guarded_open
import base64
import copy
import json
import os
import re
import ssl
import time
from datetime import datetime, timedelta, timezone
from http.client import IncompleteRead
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo
from guardian_check_policy import GRACE, monitor_missing

REPO = 'TheMathNinja/Chicago-Bears-Lineup-Guardian'
STATE = 'data/guardian_coverage.json'
LEDGER = 'data/guardian_health.json'
SCHEDULE_ERRORS = (OSError, IncompleteRead, ValueError, KeyError, TypeError)
SCHEDULE_REARM = timedelta(hours=1)
LEAGUE_ROSTER_HOSTS = {
    ('ADL', '60206'): 'www46.myfantasyleague.com',
    ('FAFL', '22686'): 'www43.myfantasyleague.com',
}


class ScheduleReadFailed(RuntimeError):
    def __init__(self, week):
        super().__init__('Verified roster week has no live kickoff response')
        self.week = week


def stamp(value):
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        raise ValueError('Timezone required')
    return parsed.astimezone(timezone.utc)


def decode(value):
    return json.loads(base64.b64decode(value['content'], validate=False))


def validate(ledger, now):
    required = {'schemaVersion', 'generatedAt', 'leagues', 'checks'}
    if not required <= set(ledger) or set(ledger) - required - {'publicInputs'} or ledger['schemaVersion'] != 1:
        raise ValueError('Unsupported health ledger schema')
    if stamp(ledger['generatedAt']) > now:
        raise ValueError('Future health ledger')
    if {row['key'] for row in ledger['leagues']} != {'ADL', 'FAFL'} or len(ledger['leagues']) != 2:
        raise ValueError('Both leagues required')
    for row in ledger['leagues']:
        if set(row) != {'key', 'leagueId', 'franchiseId'} or not all(str(row[k]).isdigit() for k in ('leagueId', 'franchiseId')):
            raise ValueError('Unexpected league metadata')
    for row in ledger['checks']:
        if (set(row) != {'league', 'week', 'mode', 'checkedAt'} or row['league'] not in {'ADL', 'FAFL'}
                or type(row['week']) is not int or not 1 <= row['week'] <= 18
                or row['mode'] not in {'initial', 'monitor'} or stamp(row['checkedAt']) > now):
            raise ValueError('Invalid health receipt')
    for league, row in ledger.get('publicInputs', {}).items():
        if (league not in {'ADL', 'FAFL'} or not {'week', 'checkedAt', 'fingerprint'} <= set(row)
                or set(row) - {'week', 'checkedAt', 'fingerprint', 'nextCheckAt'}
                or type(row['week']) is not int or not 1 <= row['week'] <= 18
                or stamp(row['checkedAt']) > now or not re.fullmatch('[a-f0-9]{64}', row['fingerprint'])):
            raise ValueError('Invalid public-input fingerprint receipt')
        if row.get('nextCheckAt'):
            stamp(row['nextCheckAt'])
    return ledger


def transient_read(error):
    if isinstance(error, HTTPError):
        return error.code in {408, 429, 500, 502, 503, 504}
    return (isinstance(error, (OSError, IncompleteRead, json.JSONDecodeError))
            and not isinstance(getattr(error, 'reason', error), ssl.SSLCertVerificationError))


def public_json(url):
    # URL is constructed here from fixed MFL hosts and numeric metadata only.
    request = Request(url, headers={'User-Agent': 'League-health-monitor'})
    for attempt, timeout in enumerate((8, 10, 12)):
        try:
            with guarded_open(urlopen, request, timeout=timeout) as response:
                return json.load(response)
        except (OSError, IncompleteRead, json.JSONDecodeError) as error:
            if attempt == 2 or not transient_read(error):
                raise
            time.sleep(2 ** attempt)


def schedule(row, now):
    season = now.year if now.month > 2 else now.year - 1
    path = (f'/{season}/export?JSON=1&TYPE=rosters'
            f'&L={row["leagueId"]}&FRANCHISE={row["franchiseId"]}')
    try:
        payload = public_json('https://api.myfantasyleague.com' + path)
    except SCHEDULE_ERRORS as error:
        alternate = LEAGUE_ROSTER_HOSTS.get((row['key'], str(row['leagueId'])))
        if not alternate or not transient_read(error):
            raise
        payload = public_json('https://' + alternate + path)
    roster = payload['rosters']['franchise']
    roster = roster if isinstance(roster, list) else [roster]
    team, = [team for team in roster if str(team['id']) == row['franchiseId']]
    week = int(team['week'])
    if not 1 <= week <= 18:
        raise ValueError('Invalid active week')
    try:
        return nfl_week_schedule(week, now)
    except SCHEDULE_ERRORS as error:
        if not transient_read(error):
            raise
        raise ScheduleReadFailed(week) from error


def nfl_week_schedule(week, now):
    season = now.year if now.month > 2 else now.year - 1
    url = f'https://api.myfantasyleague.com/{season}/export?JSON=1&TYPE=nflSchedule&W={week}'
    feed = public_json(url)['nflSchedule']
    if int(feed['week']) != week:
        raise ValueError('Schedule week mismatch')
    rows = feed['matchup'] if isinstance(feed['matchup'], list) else [feed['matchup']]
    times = sorted({datetime.fromtimestamp(int(item['kickoff']), timezone.utc) for item in rows})
    if not times or any(t.year not in (season, season + 1) for t in times):
        raise ValueError('Invalid kickoff schedule')
    return {'week': week, 'kickoffs': [t.isoformat() for t in times]}


def assess(checks, schedules, now, activated):
    problems = []
    for league, info in schedules.items():
        week = info['week']
        kickoffs = sorted(stamp(k) for k in info['kickoffs'])
        if not kickoffs:
            raise ValueError('Empty schedule')
        def verified(mode, end):
            return [stamp(c['checkedAt']) for c in checks if c['league'] == league and c['week'] == week
                    and c['mode'] == mode and stamp(c['checkedAt']) <= end]
        for kickoff in kickoffs:
            start = kickoff - timedelta(minutes=90)
            if kickoff < activated or now < max(start, activated) + GRACE:
                continue
            end = min(now, kickoff)
            checked = verified('monitor', end)
            recent = [c for c in checked if c >= start]
            last = max(recent, default=max(start, activated))
            if monitor_missing(recent, start, end, activated):
                episode = max(checked, default=activated).isoformat()
                problems.append({'key': f'{league}:{week}:monitor:{episode}', 'league': league,
                                 'week': week, 'mode': 'monitor', 'kickoff': kickoff.isoformat(),
                                 'lastVerified': last.isoformat() if recent else None})
        first = kickoffs[0].astimezone(ZoneInfo('America/New_York')).replace(hour=6, minute=0, second=0, microsecond=0)
        first = first.astimezone(timezone.utc)
        if first >= activated and now >= first + GRACE:
            if not any(first <= c < first + timedelta(hours=1) for c in verified('initial', now)):
                problems.append({'key': f'{league}:{week}:initial:{first.isoformat()}', 'league': league,
                                 'week': week, 'mode': 'initial', 'kickoff': first.isoformat(), 'lastVerified': None})
    return problems


def evaluate(ledger, original, now, get_schedule=schedule, get_week_schedule=nfl_week_schedule):
    validate(ledger, now)
    state = copy.deepcopy(original)
    state.setdefault('schedule_history', {})
    schedules = state.setdefault('schedules', {})
    failed_since = state.setdefault('scheduleFailures', {})
    recovery_since = state.setdefault('scheduleRecoverySince', {})
    open_schedules = {item['league']: item for item in state.get('incidents', {}).values()
                      if item['mode'] == 'schedule' and item['status'] == 'open'}
    problems = []
    observed, failures = {}, {}
    for row in ledger['leagues']:
        key = row['key']
        try:
            observed[key] = get_schedule(row, now)
        except (*SCHEDULE_ERRORS, ScheduleReadFailed, CoordinationError) as error:
            failures[key] = error
    calendars = {info['week']: info for info in observed.values()}
    for key, error in failures.items():
        week = error.week if isinstance(error, ScheduleReadFailed) else None
        if week is None and transient_read(error):
            # Never infer a league's current roster week from the other league.
            recent = [c for c in ledger['checks'] if c['league'] == key
                      and timedelta(0) <= now - stamp(c['checkedAt']) <= GRACE]
            if recent and len({c['week'] for c in recent}) == 1:
                week = recent[0]['week']
        if week is not None:
            try:
                if week not in calendars:
                    alternate = get_week_schedule(week, now)
                    if alternate['week'] != week or not alternate['kickoffs']:
                        raise ValueError('Fallback kickoff week does not match')
                    calendars[week] = alternate
                observed[key] = calendars[week]
                print(f'Guardian schedule verified for {key} Week {week} from independently checked inputs.')
                continue
            except (*SCHEDULE_ERRORS, CoordinationError):
                pass
        if key not in observed:
            print(f'Guardian schedule source unavailable for {key} ({type(error).__name__}); retaining verified schedule if present.')
            recovery_since.pop(key, None)
            failed = failed_since.setdefault(key, now.isoformat())
            if key in open_schedules:
                problems.append(open_schedules[key])
            elif now - stamp(failed) >= GRACE:
                problems.append({'key': key + ':schedule:' + failed, 'league': key, 'week': 0,
                                 'mode': 'schedule', 'kickoff': failed, 'lastVerified': None})
    for key, info in observed.items():
        old = schedules.get(key)
        if old and old['week'] != info['week']:
            state['schedule_history'][key + ':' + str(old['week'])] = {'league': key, 'schedule': old}
        schedules[key] = info
        failed_since.pop(key, None)
        if key in open_schedules:
            # One successful poll does not end a flapping schedule incident.
            recovered = recovery_since.setdefault(key, now.isoformat())
            if now - stamp(recovered) < SCHEDULE_REARM:
                problems.append(open_schedules[key])
            else:
                recovery_since.pop(key, None)
    activated = stamp(state['activatedAt'])
    problems.extend(assess(ledger['checks'], state['schedules'], now, activated))
    for item in state['schedule_history'].values():
        problems.extend(assess(ledger['checks'], {item['league']: item['schedule']}, now, activated))
    current = {p['key']: p for p in problems}
    incidents = state.setdefault('incidents', {})
    for key, item in incidents.items():
        if key not in current and item['status'] == 'open':
            item.update(status='resolved', resolvedAt=now.isoformat())
    for key, problem in current.items():
        if key not in incidents or incidents[key]['status'] == 'resolved':
            incidents[key] = dict(problem, status='open', openedAt=now.isoformat(), delivery='pending')
    state.update(checkedAt=now.isoformat(), alertOwner='commissioner-v1', assessor='public-reporter-v1')
    return state


def persist(path, original, value):
    token = os.environ['PRIVATE_REPORT_TOKEN']
    body = {'message': 'Record private health assessment', 'sha': original['sha'],
            'content': base64.b64encode((json.dumps(value, indent=2) + '\n').encode()).decode(), 'branch': 'main'}
    if body['sha'] is None:
        del body['sha']
    request = Request(f'https://api.github.com/repos/{REPO}/contents/{path}', method='PUT',
                      headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json',
                               'Accept': 'application/vnd.github+json'}, data=json.dumps(body).encode())
    with guarded_open(urlopen, request, timeout=30) as response:
        json.load(response)


def persist_verified(api, original, value):
    """Resolve an ambiguous write from its exact read-back and original SHA."""
    for attempt in range(2):
        try:
            persist(STATE, original, value)
            return
        except (OSError, IncompleteRead, json.JSONDecodeError) as error:
            if isinstance(error, HTTPError) and error.code not in {408, 409, 500, 502, 503, 504}:
                raise
            confirmed = api(REPO, 'contents/' + STATE + '?ref=main')
            if decode(confirmed) == value:
                return
            if attempt or confirmed['sha'] != original['sha']:
                raise
            # Only retry the same compare-and-swap; never overwrite a changed receipt.


def refresh(api, now, dry=False):
    path = LEDGER
    if os.environ.get('GUARDIAN_BASIC_OWNER') == 'public-basic-v1':
        from guardian_basic import HEALTH
        path = HEALTH
    ledger = decode(api(REPO, 'contents/' + path + '?ref=main'))
    original = api(REPO, 'contents/' + STATE + '?ref=main')
    import guardian_budget as budget
    exhausted = False
    if budget.enabled():
        # Public checks remain historical coverage, never private write evidence.
        from guardian_basic import HEALTH
        basic = validate(decode(api(REPO, 'contents/' + HEALTH + '?ref=main')), now)
        validate(ledger, now)
        if basic['leagues'] != ledger['leagues']:
            raise ValueError('Guardian owner league mismatch')
        ledger = dict(ledger, checks=ledger['checks'] + basic['checks'])
        exhausted = budget.current(lambda: decode(api(REPO, 'contents/' + budget.PATH + '?ref=main')), now) == 2000
    state = evaluate(ledger, decode(original), now)
    if budget.enabled():
        state['checkScope'] = ('public basic fallback' if exhausted else 'private Guardian with historical basic receipts')
    if path != LEDGER:
        from guardian_basic import WARNINGS
        warning = decode(api(REPO, 'contents/' + WARNINGS + '?ref=main'))
        state.update(checkScope='read-only basic MFL checks; no private rankings or automatic replacements',
                     basicActivatedAt=warning['activatedAt'])
    if not dry:
        persist_verified(api, original, state)
    return state
