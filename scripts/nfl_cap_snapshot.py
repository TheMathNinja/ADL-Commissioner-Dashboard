"""Read-only NFL research feed. No ADL team data or league credentials."""
import argparse
import csv
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import hashlib
import io
import json
from pathlib import Path
import tempfile
import time
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

import duckdb
import openpyxl

from nfl_teams import MFL_TEAMS, mfl_team

ROOT = Path(__file__).resolve().parents[1] / 'data' / 'nfl_cap'
ET = ZoneInfo('America/New_York')
RELEASES = 'https://github.com/nflverse/nflverse-data/releases/download'
TEAM_FILE = 'https://raw.githubusercontent.com/nflverse/nflverse-pbp/master/teams_colors_logos.csv'
PUBLIC_REPORT = 'https://nflpa.com/reports/public-salary-cap-report'
REPORT_SERVICE = 'https://nflpawebapi.azure-api.net/papi/v2/reports'
STATUSES = {'ACT': 'active', 'INA': 'inactive', 'DEV': 'practice_squad',
            'RES': 'reserve', 'PUP': 'reserve', 'EXE': 'exempt', 'SUS': 'suspended'}
OL = {'OL', 'LT', 'RT', 'LG', 'RG', 'G', 'C', 'T', 'OT', 'OG', 'OC'}
FIELDS = ['team', 'week', 'status', 'status_code', 'player', 'position', 'depth_position',
          'gsis_id', 'otc_id', 'cap_usd', 'bucket', 'match']


def cycle(day):
    """Tuesday to Monday, including New Year's Day."""
    return day - timedelta(days=(day.weekday() - 1) % 7)


def request(url, body=None):
    req = urllib.request.Request(url, None if body is None else json.dumps(body).encode(),
                                 {'User-Agent': 'ADL-NFL-cap-research/1.0',
                                  'Content-Type': 'application/json'} if body is not None else {})
    with urllib.request.urlopen(req, timeout=70) as response:
        return response.read()


def retry(fn):
    for attempt in range(3):
        try:
            return fn()
        except (OSError, TimeoutError, json.JSONDecodeError) as exc:
            if attempt == 2 or (isinstance(exc, urllib.error.HTTPError) and exc.code in (403, 404)):
                raise
            time.sleep(5 * (attempt + 1))


def nflpa():
    # The same public Telerik report and export as the NFLPA report viewer.
    def api(path, body=None):
        return json.loads(request(REPORT_SERVICE + path, body))
    client = '/clients/' + api('/clients', {})['clientId']
    report = {'report': 'PublicLeagueCapReport.trdp', 'parameterValues': {}}
    instance = client + '/instances/' + api(client + '/instances', report)['instanceId']
    export = {'format': 'XLSX', 'deviceInfo': {}, 'parameterValues': {}}
    doc = instance + '/documents/' + api(instance + '/documents', export)['documentId']
    for _ in range(15):
        time.sleep(2)
        if api(doc + '/info').get('documentReady'):
            return request(REPORT_SERVICE + doc)
    raise TimeoutError('NFLPA export did not finish')


def team_keys(raw):
    # nflverse supplies the English name and contract nickname. All joins use MFL codes.
    names = {}
    for row in csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))):
        code = mfl_team(row['team_abbr'], strict=True)
        for name in (row['team_name'], row['team_nick']):
            if names.setdefault(name, code) != code:
                raise ValueError('Ambiguous team name: ' + name)
    if set(names.values()) != MFL_TEAMS:
        raise ValueError('Incomplete NFL team dictionary')
    return names


def parse_report(raw, names):
    ws = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True).active
    rows = list(ws.values)
    year, base = int(rows[1][1]), int(rows[2][1])
    labels = ['Team', 'Current Contracts', 'Previous Year Carryover', 'Team Cap', 'Cap Room']
    if list(rows[3][:5]) != labels or not 100_000_000 < base < 1_000_000_000:
        raise ValueError('Unexpected NFLPA report structure')
    options = defaultdict(list)
    for name, count, carry, charge, room, *_ in rows[4:]:
        if not name or name in ('TOTAL', 'AVERAGE/TEAM'):
            continue
        options[names[name]].append((round(charge, 2), round(room, 2), int(count), round(carry or 0, 2)))
    if set(options) != MFL_TEAMS:
        raise ValueError('NFLPA report must cover all 32 teams')
    out = {}
    for team, choices in options.items():
        charge, room, count, carry = max(choices)
        if len(choices) > 2 or any(abs(c+r-charge-room) > 1 or (n,b) != (count,carry)
                                   for c,r,n,b in choices):
            raise ValueError('Inconsistent NFLPA rows for ' + team)
        out[team] = dict(contracts=count, carryover=carry, adjusted_limit=round(charge+room, 2),
                         team_charge=charge, room=room,
                         alternate_charge=min(choices)[0] if len(choices)>1 else None,
                         alternate_room=min(choices)[1] if len(choices)>1 else None)
    return year, base, out


def published(path):
    rows = duckdb.execute("SELECT decode(value) FROM parquet_kv_metadata(?) WHERE decode(key)='nflverse_timestamp'",
                          [str(path)]).fetchall()
    return rows[0][0] if rows else None


def contract_rows(path, year, names):
    # season_history repeats for each deal, sometimes with a different listed position.
    rows = duckdb.execute("""
        SELECT DISTINCT otc_id, gsis_id, player, h.team, round(h.cap_number * 1000000)::BIGINT
        FROM (SELECT otc_id, gsis_id, player, unnest(season_history) h FROM read_parquet(?))
        WHERE h.year=? AND h.cap_number IS NOT NULL ORDER BY 1, 4
    """, [str(path), str(year)]).fetchall()
    contracts = {}
    for otc, gsis, player, nickname, amount in rows:
        key = names[nickname], otc
        if not otc or amount < 0 or (key in contracts and contracts[key][-1] != amount):
            raise ValueError(f'Invalid or conflicting seasonal cap for {key}')
        contracts[key] = (gsis, player, amount)
    if {k[0] for k in contracts} != MFL_TEAMS:
        raise ValueError('Contracts missing clubs')
    return contracts


def roster_rows(path, year, weekly):
    # A bye team may have no entry for the most recent week. Preserve the actual week.
    rows = duckdb.execute("""
        SELECT team, week, status, status_description_abbr, full_name, position, depth_chart_position, gsis_id
        FROM read_parquet(?) WHERE season=?
        """ + (' QUALIFY week=max(week) OVER (PARTITION BY team)' if weekly else '') +
        ' ORDER BY team, full_name, gsis_id', [str(path), year]).fetchall()
    return [(mfl_team(r[0], strict=True), *r[1:]) for r in rows if r[2] in STATUSES]


def classify(status, pos, depth):
    if status == 'practice_squad':
        return 'practice_squad'
    if 'LS' in (pos, depth):
        return 'LS'
    if pos in OL or depth in OL:
        return "OL"
    if not pos or pos in ('UNK', 'UNMAPPED'):
        return 'unclassified'
    return 'eligible'


def match(roster, contracts):
    by_id = defaultdict(list)
    for (team, otc), (gsis, _, amount) in contracts.items():
        if gsis:
            by_id[team, gsis].append((otc, amount))
    seen, used, players = set(), set(), []
    for team, week, code, detail, name, pos, depth, gsis in roster:
        identity = (team, gsis or name)
        if identity in seen:
            raise ValueError('Duplicate player on one roster: ' + str(identity))
        seen.add(identity)
        choices = by_id.get((team, gsis), [])
        otc, amount = None, None
        reason = 'ambiguous' if choices else 'no_matching_contract'
        if len(choices) == 1:
            otc, amount = choices[0]
            used.add((team, otc))
            reason = 'team_and_gsis'
        status = STATUSES[code]
        players.append(dict(zip(FIELDS, (team, week, status, detail, name, pos, depth, gsis, otc,
                                         amount, classify(status, pos, depth), reason))))
    pending = [dict(team=t, otc_id=o, gsis_id=g, player=p, contract_cap_usd=a)
               for (t,o),(g,p,a) in contracts.items() if (t,o) not in used]
    return players, pending


def summarize(players, official):
    groups = defaultdict(list)
    for row in players:
        groups[row['team']].append(row)
    if set(groups) != MFL_TEAMS:
        raise ValueError('Expected 32 rosters')
    teams = []
    for team in sorted(groups):
        group = groups[team]
        priced = [row for row in group if row['cap_usd'] is not None]
        if len(group) < 35 or len(priced) < len(group)*0.6:
            raise ValueError('Insufficient coverage for ' + team)
        total = sum(row['cap_usd'] for row in priced)
        item = dict(team=team, roster_week=max((r['week'] or 0) for r in group), **official[team],
                    roster_rows=len(group), matched=len(priced), missing=len(group)-len(priced),
                    roster_cap=total, unreconciled=round(official[team]['team_charge']-total, 2))
        for k in ('eligible','practice_squad','OL','LS','unclassified'):
            item[k] = sum(row['cap_usd'] for row in priced if row['bucket']==k)
        item['reserves'] = sum(row['cap_usd'] for row in priced if row['status']=='reserve')
        item['squad_missing'] = sum(row['cap_usd'] is None and row['bucket']=='practice_squad' for row in group)
        teams.append(item)
    return teams


def digest(data):
    return hashlib.sha256(data).hexdigest()


def csv_bytes(rows, columns):
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=columns, lineterminator='\n')
    writer.writeheader()
    for row in rows:
        writer.writerow({k: ("'" + v if isinstance(v,str) and v.lstrip().startswith(('=', '+', '-', '@')) else v)
                         for k,v in row.items()})
    return output.getvalue().encode()


def json_bytes(obj):
    return (json.dumps(obj, indent=2, allow_nan=False) + '\n').encode()


def existing(root, day):
    if not (root/'index.json').exists():
        return []
    history = json.loads((root/'index.json').read_text())
    for record in history:
        if record['cycle'] == str(cycle(day)):
            base = root/str(record['season'])/record['date']
            manifest = json.loads((base/'manifest.json').read_text())
            if manifest['summary'] != record or any(digest((base/file).read_bytes()) != sha
                                                    for file,sha in manifest['files'].items()):
                raise ValueError('Existing NFL snapshot failed verification')
    return history


def capture(root, now, fetch=request, export=nflpa):
    day = now.astimezone(ET).date()
    history = existing(root, day)
    if any(row['cycle']==str(cycle(day)) for row in history):
        print('This Tuesday cycle already has a verified capture.')
        return False
    sources = {}
    def get(key, url, reader=None):
        raw = retry(reader or (lambda: fetch(url)))
        sources[key] = dict(url=url, sha256=digest(raw))
        return raw
    names = team_keys(get('teams', TEAM_FILE))
    year, base, official = parse_report(get('nflpa', PUBLIC_REPORT, export), names)
    if year not in ({day.year, day.year-1} if day.month <= 4 else {day.year}):
        raise ValueError('Unexpected NFLPA league year')
    with tempfile.TemporaryDirectory() as tmp:
        def parquet(key, artifact):
            path = Path(tmp)/f'{key}.parquet'
            path.write_bytes(get(key, RELEASES + '/' + artifact + '.parquet'))
            sources[key]['as_of'] = published(path)
            return path
        contracts = contract_rows(parquet('contracts', 'contracts/historical_contracts'), year, names)
        weekly = day.month in (1, 9, 10, 11, 12)
        if weekly:
            try:
                path = parquet('roster', f'weekly_rosters/roster_weekly_{year}')
            except urllib.error.HTTPError as exc:
                if exc.code != 404 or day.month != 9:
                    raise
                weekly = False
        if not weekly:
            path = parquet('roster', f'rosters/roster_{year}')
        roster = roster_rows(path, year, weekly)
    players, pending = match(roster, contracts)
    teams = summarize(players, official)
    files = {
        'teams.csv': csv_bytes(teams, list(teams[0])),
        'players.csv': csv_bytes(players, FIELDS),
        'unmatched_contracts.csv': csv_bytes(pending, ['team','otc_id','gsis_id','player','contract_cap_usd'])
    }
    warnings = []
    for key in ('roster','contracts'):
        value = sources[key]['as_of']
        if not value or value[:10] < str(day - timedelta(days=7)):
            warnings.append(f'{key} release is undated or over one week old')
        if history and sources[key]['sha256'] == history[0]['sources'][key]['sha256']:
            warnings.append(f'{key} file unchanged since last capture')
    if any(t['alternate_charge'] is not None for t in teams):
        warnings.append('NFLPA reports two rows. Higher charge shown, both saved.')
    if pending:
        warnings.append(f'{len(pending)} contract rows outside the matched roster excluded from subtotals.')
    summary = dict(season=year, date=str(day), cycle=str(cycle(day)), captured_at=now.isoformat(),
                   base_cap=base, roster_feed='weekly' if weekly else 'season', sources=sources,
                   clubs=len(teams), players=len(players), matched=sum(r['matched'] for r in teams),
                   squad_missing=sum(r['squad_missing'] for r in teams), warnings=warnings,
                   means={k: round(sum(row[k] for row in teams)/len(teams),2) for k in
                          ('team_charge','adjusted_limit','room','carryover','roster_cap','unreconciled',
                           'practice_squad','OL','LS','eligible','reserves')})
    manifest = dict(summary=summary, files={name:digest(content) for name,content in files.items()})
    dest = root/str(year)/str(day)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        raise ValueError('Refusing to overwrite an unindexed archive')
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        stage = Path(tmp)/'capture'
        stage.mkdir()
        for name, raw in files.items():
            (stage/name).write_bytes(raw)
        (stage/'manifest.json').write_bytes(json_bytes(manifest))
        index = Path(tmp)/'index.json'
        index.write_bytes(json_bytes([summary] + history))
        stage.rename(dest)
        index.replace(root/'index.json')
    existing(root, day)
    print(f"{day}: {len(teams)} clubs, {summary['matched']}/{len(players)} priced. {dest}")
    for warning in warnings:
        print('::warning::' + warning)
    return True


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='Check cycle without contacting sources')
    args = parser.parse_args()
    now = datetime.now(timezone.utc)
    if args.check:
        today = now.astimezone(ET).date()
        print('done' if any(r['cycle']==str(cycle(today)) for r in existing(ROOT, today)) else 'due')
    else:
        capture(ROOT, now)
