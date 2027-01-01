"""Email the owner only after both leagues' GitHub runs and live sites are ready."""
if __package__:
    from .mfl_budget import guarded_open
else:
    from mfl_budget import guarded_open
import argparse
import base64
import csv
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import format_datetime, getaddresses, parseaddr
from functools import lru_cache
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import smtplib
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

from verify_bonus_receipt import validate_bonus_receipt
from weekly_email_support import ET, mfl, priced_rank, rows, snapshot
from gotw_blurbs import fetch_context, history_games, make_blurb
from smtp_delivery import send_message_with_retries
from email_delivery_state import deliver_once
from weekly_refresh_reliability import inspect_refresh, fetch_job_log

LEAGUES = {
    'ADL': ('TheMathNinja/ADL-GM-Dashboard', '60206', 'refresh_extension_calculator.yml'),
    'FAFL': ('TheMathNinja/FAFL-GM-Dashboard', '22686', 'refresh.yml'),
}
POSTSEASON_RESULTS_STEP = 'Reconcile completed three-team postseason matchups in MFL'
STATE_PATH = 'data/weekly_email_state.json'
FAILURE_REPORT_STATE_PATH = 'data/workflow_failure_email_state.json'
FAILURE_STATE_COMPACTION_BYTES = 950_000
MAX_COMPLETION_EMAIL_AGE = timedelta(hours=6)
GOTW_SEED = {
    'ADL': [
        dict(season=2026, week=4, team_a='Kansas City Chiefs', team_b='Indianapolis Colts'),
        dict(season=2026, week=5, team_a='Tampa Bay Buccaneers', team_b='New Orleans Saints'),
        dict(season=2026, week=6, team_a='Miami Dolphins', team_b='Houston Texans'),
    ],
    'FAFL': [
        dict(season=2026, week=4, team_a='Pittsburgh Steelers', team_b='Tennessee Titans'),
        dict(season=2026, week=5, team_a='Philadelphia Eagles', team_b='New York Giants'),
        dict(season=2026, week=6, team_a='Jacksonville Jaguars', team_b='Denver Broncos'),
    ],
}
NFC_TEAMS = {'ARI', 'ATL', 'CAR', 'CHI', 'DAL', 'DET', 'GBP', 'LAR', 'MIN', 'NOS', 'NYG', 'PHI', 'SEA', 'SFO', 'TBB', 'WAS'}
MFL_FRANCHISE_ORDER = [
    'DAL', 'NYG', 'PHI', 'WAS', 'CHI', 'DET', 'GBP', 'MIN',
    'ATL', 'CAR', 'NOS', 'TBB', 'ARI', 'LAR', 'SFO', 'SEA',
    'BUF', 'MIA', 'NEP', 'NYJ', 'BAL', 'CIN', 'CLE', 'PIT',
    'HOU', 'IND', 'JAC', 'TEN', 'DEN', 'KCC', 'LVR', 'LAC',
]
FRANCHISE_ABBREVIATIONS = {
    'Arizona Cardinals': 'ARI', 'Atlanta Falcons': 'ATL', 'Baltimore Ravens': 'BAL',
    'Buffalo Bills': 'BUF', 'Carolina Panthers': 'CAR', 'Chicago Bears': 'CHI',
    'Cincinnati Bengals': 'CIN', 'Cleveland Browns': 'CLE', 'Dallas Cowboys': 'DAL',
    'Denver Broncos': 'DEN', 'Detroit Lions': 'DET', 'Green Bay Packers': 'GBP',
    'Houston Texans': 'HOU', 'Indianapolis Colts': 'IND', 'Jacksonville Jaguars': 'JAC',
    'Kansas City Chiefs': 'KCC', 'Las Vegas Raiders': 'LVR', 'Los Angeles Chargers': 'LAC',
    'Los Angeles Rams': 'LAR', 'Miami Dolphins': 'MIA', 'Minnesota Vikings': 'MIN',
    'New England Patriots': 'NEP', 'New Orleans Saints': 'NOS', 'New York Giants': 'NYG',
    'New York Jets': 'NYJ', 'Philadelphia Eagles': 'PHI', 'Pittsburgh Steelers': 'PIT',
    'San Francisco 49ers': 'SFO', 'Seattle Seahawks': 'SEA', 'Tampa Bay Buccaneers': 'TBB',
    'Tennessee Titans': 'TEN', 'Washington Commanders': 'WAS',
}


def get_json(url, payload=None, method=None, *, timeout=45):
    headers = {'User-Agent': 'Analytics-Fantasy-Labs-completion-report', 'Accept': 'application/json'}
    if url.startswith('https://api.github.com/'):
        headers['Authorization'] = 'Bearer ' + os.environ['GH_TOKEN']
    data = None if payload is None else json.dumps(payload).encode()
    if data is not None:
        headers['Content-Type'] = 'application/json'
    try:
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        with guarded_open(urllib.request.urlopen, req, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 404 and (method is None or method == 'GET') and payload is None:
            return None
        raise


def contents_bytes(repo, item):
    # Contents omits the inline payload for large files; pin reads to the same SHA
    # used by the optimistic state write so concurrent updates cannot be lost.
    if item.get('encoding') == 'none':
        item = get_json(f'https://api.github.com/repos/{repo}/git/blobs/{item["sha"]}')
        if not item or item.get('encoding') != 'base64':
            raise ValueError('GitHub did not return the requested file blob')
    return base64.b64decode(''.join(item['content'].split()), validate=True)


@lru_cache(maxsize=None)
def document(repo, path):
    item = get_json(f'https://api.github.com/repos/{repo}/contents/{path}?ref=main')
    return json.loads(contents_bytes(repo, item)) if item is not None else None


@lru_cache(maxsize=None)
def text_document(repo, path):
    item = get_json(f'https://api.github.com/repos/{repo}/contents/{path}?ref=main')
    return contents_bytes(repo, item).decode('utf-8') if item is not None else None


def csv_document(repo, path):
    value = text_document(repo, path)
    return list(csv.DictReader(io.StringIO(value))) if value else []


def reliability_notes(league, receipt, run, jobs):
    repo = LEAGUES[league][0]
    base = f'https://api.github.com/repos/{repo}'

    def read_at_ref(path, ref):
        item = get_json(f'{base}/contents/{path}?ref={ref}', timeout=15)
        if item is None:
            raise ValueError('Expected run-matched evidence is missing')
        return contents_bytes(repo, item).decode('utf-8-sig')

    season, week = receipt['season'], min(receipt['week'], 12)
    return inspect_refresh(
        league, receipt, run, jobs,
        api=lambda path: get_json(f'{base}/{path}', timeout=15),
        read_receipt=lambda ref: json.loads(read_at_ref(f'data/refresh_receipts/{receipt["process"]}.json', ref)),
        read_components=lambda ref: list(csv.DictReader(io.StringIO(read_at_ref('data/component_publish_status.csv', ref)))),
        read_certificate=lambda ref: json.loads(read_at_ref(f'data/clinching/{season}/week-{week:02}.json', ref)),
        read_log=lambda job_id: fetch_job_log(repo, job_id),
    )


def orchestration_json(url, payload=None, method=None):
    token = os.environ.get('WEEKLY_ORCHESTRATION_TOKEN', '').strip()
    if not token:
        raise RuntimeError('WEEKLY_ORCHESTRATION_TOKEN is not configured')
    headers = {
        'User-Agent': 'Analytics-Fantasy-Labs-weekly-orchestrator',
        'Accept': 'application/vnd.github+json',
        'Authorization': 'Bearer ' + token,
        'X-GitHub-Api-Version': '2022-11-28',
    }
    data = None if payload is None else json.dumps(payload).encode()
    if data is not None:
        headers['Content-Type'] = 'application/json'
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=45) as response:
        if response.status == 204:
            return None
        return json.load(response)


def ensure_swing_refresh(league, through_week):
    repo, _, workflow = LEAGUES[league]
    runs = orchestration_json(
        f'https://api.github.com/repos/{repo}/actions/workflows/{workflow}/runs?event=workflow_dispatch&per_page=20'
    ) or {}
    preview_title = f'{league} manual preview'
    active = any(
        run.get('status') in ('queued', 'in_progress', 'waiting', 'pending') and
        run.get('display_title') == preview_title
        for run in runs.get('workflow_runs', [])
    )
    if active:
        print(f'{league} Game of the Week: repair refresh already active')
        return False
    common = {
        'ready_week': str(through_week),
        'score_status': 'official',
        'authorize_official_writes': 'false',
    }
    if league == 'ADL':
        common.update(force='true', capture_cap_snapshot='false')
    orchestration_json(
        f'https://api.github.com/repos/{repo}/actions/workflows/{workflow}/dispatches',
        {'ref': 'main', 'inputs': common},
        method='POST',
    )
    print(f'{league} Game of the Week: dispatched calculation-only repair through Week {through_week}')
    return True


def choose_receipts(process, receipts):
    preferred = {league: files.get(process) for league, files in receipts.items()}
    available = [r for r in preferred.values() if r]
    if not available:
        return None
    season, week = max((r['season'], r['week']) for r in available)
    chosen = {}
    for league, files in receipts.items():
        value = files.get(process)
        if not value or (value['season'], value['week']) != (season, week):
            return None  # Both leagues must finish the official Thursday run.
        if not value or (value['season'], value['week']) != (season, week):
            return None
        if value.get('status') != 'success':
            return None
        if process == 'corrections' and not value.get('bonus_mfl_verified'):
            return None
        chosen[league] = value
    return chosen


def postseason_result_checks(week):
    checks = ['Consolation Game 4'] if 13 <= week <= 17 else []
    if week in (15, 16):
        checks.append(f'Fifth-place Game leg {week - 14}')
    return checks


def completed_step(job, name):
    steps = [step for step in job.get('steps', []) if step.get('name') == name]
    return len(steps) == 1 and steps[0].get('conclusion') == 'success'


class SkippedChecks(RuntimeError):
    """A finished publisher skipped a required MFL verification."""


def published(league, receipt):
    if not receipt.get('payouts_verified'):
        return None
    repo, league_id, workflow = LEAGUES[league]
    if receipt.get('league_id') != league_id or not str(receipt.get('run_id', '')).isdigit():
        raise ValueError('Invalid completion receipt')
    run_id = str(receipt['run_id'])
    api = f'https://api.github.com/repos/{repo}'
    run = get_json(f'{api}/actions/runs/{run_id}')
    if not run:
        return None
    # Independent live-watch/personal-tool jobs are outside this report's scope.
    # Require the authoritative publisher, not the aggregate workflow conclusion.
    jobs = get_json(f'{api}/actions/runs/{run_id}/jobs?per_page=100')['jobs']
    publishers = [j for j in jobs if j.get('name') == 'refresh']
    if len(publishers) != 1 or publishers[0]['status'] != 'completed' or publishers[0]['conclusion'] != 'success':
        return None
    # The existing verifier retries once per minute. Anchor the grace period
    # to publisher completion so a second dispatch cannot restart the clock.
    followups = {'Roll Live Bonus Game Watch to the upcoming week / watch',
                 'Personal CHI Team Tools (after league publication)'}
    if any(j.get('name') in followups and j.get('conclusion') is None
           and j.get('status') in ('queued', 'in_progress', 'waiting', 'pending', 'requested')
           for j in jobs):
        finished_at = datetime.fromisoformat(publishers[0]['completed_at'].replace('Z', '+00:00'))
        if timedelta(0) <= datetime.now(timezone.utc) - finished_at < timedelta(minutes=5):
            print(f'{league}: allowing weekly follow-up jobs to finish before the digest')
            return None
    if receipt.get('process') == 'corrections':
        week = receipt['week']
        required = {}
        if postseason_result_checks(week):
            required[POSTSEASON_RESULTS_STEP] = 'results'
        if 12 <= week < 17:
            required['Enter and verify next postseason schedule in MFL'] = 'schedule'
        skipped = [label for name, label in required.items()
                   if [step.get('conclusion') for step in publishers[0].get('steps', [])
                       if step.get('name') == name] == ['skipped']]
        if skipped and run.get('status') == 'completed':
            raise SkippedChecks(f"Week {week} run {run_id} skipped MFL postseason " +
                                " and ".join(skipped) + " verification")
        if 12 <= week < 17 and not completed_step(
                publishers[0], 'Enter and verify next postseason schedule in MFL'):
            return None
        if postseason_result_checks(week) and not completed_step(publishers[0], POSTSEASON_RESULTS_STEP):
            return None
    site = f'https://themathninja.github.io/{repo.split("/")[1]}/'
    marker = get_json(site + 'weekly-refresh-status.json?run=' + run_id)
    if not marker or str(marker.get('run_id')) != run_id:
        return None
    if (marker.get('season'), marker.get('week')) != (receipt['season'], receipt['week']):
        return None
    payout = document(repo, 'data/payouts_sync_metadata.json')
    if not payout or payout.get('status') != 'success' or str(payout.get('run_id')) != run_id or payout.get('through_week') != receipt['week'] or payout.get('season') != receipt['season'] or payout.get('league') != league:
        return None
    if receipt.get('process') == 'corrections':
        if not receipt.get('bonus_mfl_verified'):return None
        bonus=document(repo,'data/bonus_mfl_sync_metadata.json')
        try:validate_bonus_receipt(bonus,league,receipt['season'],receipt['week'],run_id)
        except (ValueError,TypeError,KeyError):return None
    baseline = document(repo, 'data/processed_player_scores.json')
    if not baseline or baseline.get('season') != receipt['season'] or baseline.get('league_id') != league_id:
        return None
    processed = baseline['weeks'].get(str(receipt['week']))
    live = snapshot(mfl('playerScores', receipt['season'], league_id, receipt['week']),
                    receipt['season'], league_id, receipt['week'])
    if not processed or processed['digest'] != live['digest']:
        return None
    started = publishers[0]['started_at']
    finished = publishers[0]['completed_at']
    return dict(league=league, receipt=receipt, started=started, finished=finished,
                created=run['created_at'], url=run['html_url'], site=site,
                verified=datetime.now(timezone.utc).isoformat(),
                reliability=reliability_notes(league, receipt, run, jobs),
                impact=document(repo, 'data/correction_impact.json'))


def local_time(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00')).astimezone(ET).strftime('%a %b %d, %Y %I:%M:%S %p %Z')


def report_key(process, checked):
    return process + ':' + ':'.join(f'{r["league"]}-{r["receipt"]["run_id"]}' for r in checked)


def completion_is_stale(completed_at, now=None):
    completed = datetime.fromisoformat(completed_at.replace('Z', '+00:00'))
    return (now or datetime.now(timezone.utc)) - completed > MAX_COMPLETION_EMAIL_AGE


def competition_rank(values, value, reverse=False):
    rounded = [round(float(v), 6) for v in values]
    target = round(float(value), 6)
    return 1 + sum(v > target if reverse else v < target for v in rounded)


def rank_postseason_gotw(matchups):
    """Rank actual head-to-head pairings from verified team-point estimates."""
    if not matchups:
        raise ValueError("No postseason head-to-head matchups")
    factors = (("combined_elo", True), ("elo_difference", False),
               ("combined_points", True), ("points_difference", False))
    rows = []
    seen = set()
    for matchup in matchups:
        row = dict(matchup)
        a, b = row["team_a_id"], row["team_b_id"]
        if not a or not b or a == b or a in seen or b in seen:
            raise ValueError("Invalid or duplicate postseason pairing")
        seen.update((a, b))
        ae, be, ap, bp = (float(row[key]) for key in
                          ("a_elo", "b_elo", "a_projected_points", "b_projected_points"))
        if not all(math.isfinite(value) for value in (ae, be, ap, bp)) or min(ap, bp) < 0:
            raise ValueError("Invalid postseason Elo or projected points")
        row.update(combined_elo=ae + be, elo_difference=abs(ae - be),
                   combined_points=ap + bp, points_difference=abs(ap - bp))
        rows.append(row)
    for name, reverse in factors:
        values = [row[name] for row in rows]
        for row in rows:
            row[name + "_rank"] = competition_rank(values, row[name], reverse)
    for row in rows:
        row["selection_score"] = sum(len(rows) + 1 - row[name + "_rank"]
                                     for name, _ in factors) / 4
    return sorted(rows, key=lambda row: (-row["selection_score"],
                  *sorted((row["team_a_id"], row["team_b_id"]))))


def postseason_gotw_candidates(league, season, through, projections, elo, bracket, franchises):
    target = through + 1
    points = {r['franchise_id']: float(r['projected_points']) for r in projections
              if (int(r['season']), int(r['through_week']), int(r['target_week'])) ==
              (season, through, target)}
    names = {str(f['id']): f['name'] for f in franchises}
    ratings = {r['franchise_name']: float(r['elo']) for r in elo
               if (int(r['season']), int(r['week'])) == (season, through)}
    if len(projections) != 32 or len(names) != 32 or set(points) != set(names) or set(ratings) != set(names.values()):
        raise ValueError('Incomplete or mismatched postseason team projections or Elo')
    if (bracket.get('league'), bracket.get('season'), bracket.get('completedWeek')) != (league, season, through):
        raise ValueError('Published postseason bracket is not current')
    ids = {name: id for id, name in names.items()}
    candidates = []
    for matchup in bracket['games']:
        if matchup['week'] != target or len(matchup['teams']) != 2:
            continue  # Byes and multi-team contests are not head-to-head.
        a, b = (ids[t['name']] for t in matchup['teams'])
        candidates.append(dict(team_a_id=a, team_b_id=b, team_a=names[a], team_b=names[b],
            a_elo=ratings[names[a]], b_elo=ratings[names[b]],
            a_elo_rank=competition_rank(ratings.values(), ratings[names[a]], reverse=True),
            b_elo_rank=competition_rank(ratings.values(), ratings[names[b]], reverse=True),
            a_record=matchup['teams'][0].get('record', 'unavailable'),
            b_record=matchup['teams'][1].get('record', 'unavailable'),
            a_seed=matchup['teams'][0].get('seed'), b_seed=matchup['teams'][1].get('seed'),
            bracket_title=matchup.get('title'), bracket_category=matchup.get('category'),
            a_projected_points=points[a], b_projected_points=points[b]))
    if target == 17:
        candidates = [r for r in candidates if r['bracket_category'] == 'championship'
                      and r['bracket_title'] == 'Super Bowl']
        if len(candidates) != 1:
            raise ValueError(f'{league} Week 17 requires exactly one Super Bowl matchup')
    return rank_postseason_gotw(candidates)


def postseason_blurb(row):
    a, b = (row[f'team_{side}'].split()[-1] for side in ('a', 'b'))
    if row['bracket_category'] == 'championship':
        if row['points_difference'] < 10:
            return f'The {a} and {b} open {row["bracket_title"].lower()} play with fewer than 10 projected points between them'
        favorite, underdog = (a, b) if row['a_projected_points'] >= row['b_projected_points'] else (b, a)
        return f'The {underdog} look to make the {favorite} sweat in the {row["bracket_title"].lower()}'
    if row['points_difference'] < 10:
        return f'The {a} and {b} meet in the consolation bracket with fewer than 10 projected points between them'
    favorite, underdog = (a, b) if row['a_projected_points'] > row['b_projected_points'] else (b, a)
    return f'The {underdog} look to upset the {favorite} in the consolation bracket'


def maybe_send_postseason_gotw(state, receipts, dry_run, force):
    weeks = {(r.get('season'), r.get('week')) for r in receipts.values()
             if r.get('status') == 'success' and r.get('payouts_verified') is True}
    if len(receipts) != 2 or len(weeks) != 1 or any(r.get('status') != 'success'
            or r.get('payouts_verified') is not True for r in receipts.values()):
        print('Game of the Week: waiting for both postseason publication receipts')
        return False
    season, through = next(iter(weeks))
    if not 12 <= through < 17:
        return False
    target = through + 1
    key = f'gotw:{season}:{target}'
    if key in state['sent'] and not force:
        print('Game of the Week: suggestions already sent')
        return False
    ranked = {}
    seeds = {}
    for league, (repo, lid, _) in LEAGUES.items():
        if str(receipts[league].get('league_id')) != lid:
            raise ValueError(f'{league} postseason receipt belongs to the wrong league')
        projections = csv_document(repo, 'data/postseason_gotw_points.csv')
        if not projections:
            print(f'Game of the Week: waiting for {league} postseason point projections')
            return False
        meta = mfl('league', season, lid, target)
        bracket = document(repo, 'docs/playoff-picture/bracket-data.json') or {}
        ranked[league] = postseason_gotw_candidates(league, season, through, projections,
                                                   gotw_elo(repo, through), bracket,
                                                   rows(meta['franchises']['franchise']))
        games = history_games(fetch_context(season, lid).get('schedule'), through)
        bonus = postseason_bonus_results(repo, league, season)
        seeds[league] = {}
        for row in ranked[league]:
            row['blurb'] = postseason_blurb(row)
            for side in ('a', 'b'):
                team_id = row[f'team_{side}_id']
                seeds[league][team_id] = row[f'{side}_seed']
                row[f'{side}_streak'] = bonus_streak(team_id, through, games, bonus)
    history = gotw_history(state, season, through)
    subject, body = gotw_message(season, target, ranked, seeds, history, postseason=True)
    if dry_run:
        print(body)
        return False
    delivery_key = key + (':manual:' + os.environ['GITHUB_RUN_ID'] if force else '')
    deliver_once(state, delivery_key, lambda: send_email(subject, body, delivery_key), lambda: save_state(state))
    state['sent'][key] = dict(sent_at=datetime.now(timezone.utc).isoformat(), subject=subject)
    save_state(state)
    print('Game of the Week: postseason suggestions submitted to the configured sole recipient')
    return True


def postseason_bonus_results(repo, league, season):
    """Use settled credits in both leagues, including the two Week 12 events."""
    snapshot = document(repo, 'docs/bonus-games/snapshots.json') or {}
    if snapshot.get('season') != season or snapshot.get('league') != league:
        return []
    return [dict(franchise_id=team['id'], event=event['event'], bonus_result=event['credit'])
            for team in snapshot.get('weeks', {}).get('12', [])
            for event in team.get('events', [])
            if event.get('completed') and event.get('credit') in (0, 0.5, 1)]


def bonus_streak(team, through, games, bonus_rows):
    rows = [r for r in bonus_rows if str(r['franchise_id']).zfill(4) == team]
    outcomes = []
    for week in range(1, through + 1):
        result = (games.get((week, team)) or {}).get('result')
        if result != 'BYE':
            outcomes.append(result)
        if week not in (3, 6, 9, 12):
            continue
        events = [(f'Q{week//3}', f'pred_q{week//3}_bonus_wins')]
        if week == 12:
            events.append(('All-Season', 'pred_rs_bonus_wins'))
        for event, field in events:
            values = [r['bonus_result'] for r in rows if r.get('event') == event]
            if not values:
                values = [r[field] for r in rows if field in r]
            outcomes.append({'1': 'W', '1.0': 'W', '0': 'L', '0.0': 'L',
                             '0.5': 'T', '.5': 'T'}.get(str(values[0])) if len(values) == 1 else None)
    count = 0
    for outcome in reversed(outcomes):
        if outcome is None:
            return 'unavailable'
        if outcome != outcomes[-1]:
            break
        count += 1
    return f'{outcomes[-1]}{count}' if count else 'unavailable'


def record_text(record):
    return '-'.join(map(str, record if record[2] else record[:2]))


def gotw_candidates(league, swing, elo, standings, bonus_games=None):
    if len(swing) != 16:
        raise ValueError(f'{league} playoff swing must contain 16 matchups')
    weeks = {int(r['through_week']) for r in swing}
    targets = {int(r['target_week']) for r in swing}
    if len(weeks) != 1 or len(targets) != 1 or next(iter(targets)) != next(iter(weeks)) + 1:
        raise ValueError(f'{league} playoff swing has inconsistent weeks')
    through = next(iter(weeks)); target = next(iter(targets))
    latest = [r for r in elo if int(r['week']) == through]
    ratings = {r['franchise_name']: float(r['elo']) for r in latest}
    if len(ratings) != 32:
        raise ValueError(f'{league} Elo must contain 32 teams for Week {through}')
    franchises = standings.get('franchise', [])
    if isinstance(franchises, dict): franchises = [franchises]
    records = {f['id']: [int(f.get('h2hw', 0)), int(f.get('h2hl', 0)), int(f.get('h2ht', 0))]
               for f in franchises}
    preliminary_bonus = target in (4, 7, 10, 13)
    if preliminary_bonus:
        quarter = (target - 1) // 3
        field = f'pred_q{quarter}_bonus_wins'
        for row in bonus_games or []:
            franchise_id = str(row.get('franchise_id', '')).zfill(4)
            if franchise_id not in records or field not in row:
                continue
            result = float(row[field])
            records[franchise_id][0 if result >= .75 else 2 if result >= .25 else 1] += 1
    rating_values = list(ratings.values())
    enriched = []
    for row in swing:
        a, b = row['team_a'], row['team_b']
        if a not in ratings or b not in ratings:
            raise ValueError(f'{league} swing team missing from Elo: {a} or {b}')
        item = dict(row)
        item.update(a_elo=ratings[a], b_elo=ratings[b],
                    a_elo_rank=competition_rank(rating_values, ratings[a], reverse=True),
                    b_elo_rank=competition_rank(rating_values, ratings[b], reverse=True),
                    combined_elo=ratings[a]+ratings[b],
                    elo_difference=abs(ratings[a]-ratings[b]),
                    a_record=(record_text(records[row['team_a_id']]) + ('*' if preliminary_bonus else ''))
                             if row['team_a_id'] in records else 'record unavailable',
                    b_record=(record_text(records[row['team_b_id']]) + ('*' if preliminary_bonus else ''))
                             if row['team_b_id'] in records else 'record unavailable')
        enriched.append(item)
    combined = [r['combined_elo'] for r in enriched]
    differences = [r['elo_difference'] for r in enriched]
    impacts = [float(r['combined_swing']) for r in enriched]
    seed_impacts = [float(r['combined_seed_swing']) for r in enriched]
    draft_impacts = [float(r['combined_draft_swing']) for r in enriched] if league == 'ADL' else []
    for row in enriched:
        row['combined_rank'] = competition_rank(combined, row['combined_elo'], reverse=True)
        row['difference_rank'] = competition_rank(differences, row['elo_difference'])
        row['impact_rank'] = competition_rank(impacts, row['combined_swing'], reverse=True)
        row['seed_rank'] = competition_rank(seed_impacts, row['combined_seed_swing'], reverse=True)
        if league == 'ADL':
            row['draft_rank'] = competition_rank(draft_impacts,row['combined_draft_swing'],reverse=True)
            row['selection_score'] = .3*(17-row['impact_rank']) + .2*(17-row['seed_rank']) + .2*(17-row['draft_rank']) + .2*(17-row['combined_rank']) + .1*(17-row['difference_rank'])
        else:
            row['selection_score'] = .3*(17-row['impact_rank']) + .2*(17-row['seed_rank']) + .3*(17-row['combined_rank']) + .2*(17-row['difference_rank'])
    return target, sorted(enriched, key=lambda r:(-r['selection_score'], r['impact_rank'], r['difference_rank']))


def gotw_elo(repo, through_week):
    official = csv_document(repo, 'data/elo_ratings.csv')
    if len([row for row in official if int(row['week']) == through_week]) == 32:
        return official
    shadow = csv_document(repo, 'data/elo_shadow_ratings.csv')
    if len([row for row in shadow if int(row['week']) == through_week]) == 32:
        return shadow
    return official


def published_gotw(league, season):
    league_id = LEAGUES[league][1]
    url = f'https://www46.myfantasyleague.com/{season}/home/{league_id}'
    req = urllib.request.Request(url, headers={'User-Agent': 'Analytics-Fantasy-Labs-GoTW-history'})
    for attempt in range(2):
        try:
            with guarded_open(urllib.request.urlopen, req, timeout=15) as response:
                html = response.read().decode('utf-8', errors='replace')
            break
        except (OSError, urllib.error.URLError):
            if attempt == 1:
                raise
            time.sleep(1)
    match = re.search(
        rf'{league} Game of the Week, Week (\d+):\s*([^<"]+?)\s+(?:at|vs\.?)\s+(.+?)(?:\s+[\u2014-]|&mdash;|["<])',
        html, re.IGNORECASE)
    if not match:
        return None
    return dict(season=season, week=int(match.group(1)),
                team_a=match.group(2).strip(), team_b=match.group(3).strip(' .'))


def gotw_history(state, season, through_week):
    stored = state.setdefault('gotw_history', {})
    visible = {}
    for league in LEAGUES:
        rows = list(stored.get(league, []))
        rows.extend(GOTW_SEED.get(league, []))
        known = {int(r['week']) for r in rows if int(r['season']) == season}
        first_week = min(int(r['week']) for r in GOTW_SEED[league])
        # Completed selections are durable history, not a live homepage dependency.
        if set(range(first_week, through_week + 1)) - known:
            try:
                current = published_gotw(league, season)
                if current and current['week'] <= through_week:
                    rows.append(current)
            except (OSError, urllib.error.URLError) as exc:
                print(f'{league} Game of the Week: homepage history check unavailable: {exc}')
        deduped = {(int(r['season']), int(r['week'])): r for r in rows
                   if int(r['season']) == season}
        stored[league] = [deduped[key] for key in sorted(deduped)]
        visible[league] = [row for row in stored[league] if int(row['week']) <= through_week]
    return visible


def gotw_history_lines(league, rows, through_week=None):
    abbreviations = franchise_abbreviations()
    appearances = {}
    conference = {'NFC': 0, 'AFC': 0}
    season = rows[0]['season'] if rows else datetime.now(ET).year
    lines = [f'{season} {league} Game of the Week Archive', '---------------------------------------']
    if through_week is not None:
        first_week = min(int(r['week']) for r in GOTW_SEED[league])
        missing = sorted(set(range(first_week, through_week + 1)) - {int(r['week']) for r in rows})
        if missing:
            lines += ['Archive incomplete: MFL selection unverified for ' + ', '.join(f'Week {w}' for w in missing) + '.',
                      'Feature counts below include verified selections only.', '']
    for row in rows:
        a = abbreviations.get(row['team_a'], row['team_a'])
        b = abbreviations.get(row['team_b'], row['team_b'])
        lines.append(f'Week {row["week"]}: {a} vs. {b}')
        for team in (a, b):
            appearances[team] = appearances.get(team, 0) + 1
            conference['NFC' if team in NFC_TEAMS else 'AFC'] += .5
    order = {team: index for index, team in enumerate(MFL_FRANCHISE_ORDER)}
    lines += ['',
              f'Features: NFC {format_value(conference["NFC"])} | AFC {format_value(conference["AFC"])}',
              'Teams: ' + ', '.join(f'{team} {count}' for team, count in
                                    sorted(appearances.items(), key=lambda item: order.get(item[0], 99))), '']
    return lines


def gotw_seed_lookup(rows):
    seeds = {r['franchise_id']: int(r['seed']) for r in rows}
    if len(rows) != 32 or len(seeds) != 32 or sorted(seeds.values()) != sorted(list(range(1, 17)) * 2):
        raise ValueError('Playoff Picture must contain 32 franchises seeded 1-16 by conference')
    return seeds


def published_gotw_seeds(league, repo, season, target):
    if league == 'FAFL':
        return gotw_seed_lookup(csv_document(repo, f'docs/playoff-picture/week-{target:02d}.csv'))
    # ADL embeds the table data in its week-specific public forecast, not a CSV.
    path = f'docs/playoff-picture/ADL_{season}_W{target:02d}_playoff_and_draft_forecast.html'
    with urllib.request.urlopen(f'https://raw.githubusercontent.com/{repo}/main/{path}', timeout=45) as response:
        page = response.read().decode('utf-8')
    marker = 'const data={"NFC":'
    data, _ = json.JSONDecoder().raw_decode(page[page.index(marker) + len('const data='):])
    return gotw_seed_lookup(data['NFC'] + data['AFC'])


GOTW_REGULAR_SEASON_TEMPLATE = (
    'ADL weights: 30% playoff percentage-point swing, 20% average seed swing, 20% projected draft-order swing, 20% average Elo, and 10% Elo closeness.',
    'FAFL weights: 30% playoff percentage-point swing, 20% average seed swing, 30% average Elo, and 20% Elo closeness.',
    'Seed averages count missed playoffs as seed 8.',
)
GOTW_PLAYOFF_TEMPLATE = (
    'Weights: 25% combined Elo, 25% Elo closeness, 25% combined projected points, and 25% projected-point closeness.',
    'Team points are pre-matchup Playoff Picture projections. Postseason records and seeds are from the published bracket.',
)


def gotw_message(season, target_week, candidates, seeds, history=None, postseason=False):
    postseason = postseason or target_week >= 13
    abbreviations = franchise_abbreviations()
    def scenarios(row, metric, digits):
        teams = []
        for side in ('team_a', 'team_b'):
            team = abbreviations.get(row[side], row[side])
            win, loss = (float(row[f'{side}_{metric}_if_{outcome}']) for outcome in ('win', 'loss'))
            teams.append(f'{team} {win:.{digits}f}/{loss:.{digits}f}')
        return '[' + '; '.join(teams) + ']'
    subject = f'{season} Week {target_week}: ADL & FAFL Game of the Week suggestions'
    template = GOTW_PLAYOFF_TEMPLATE if postseason else GOTW_REGULAR_SEASON_TEMPLATE
    if target_week == 17:
        subject = f'{season} Week 17: ADL & FAFL Game of the Week — Super Bowls'
        template = ('Each league’s Super Bowl is the automatic Week 17 selection.', GOTW_PLAYOFF_TEMPLATE[1])
    lines = [subject, '', *template, '']
    if not postseason and target_week in (4, 7, 10, 13):
        lines += [f'* Records include unofficial Q{(target_week - 1)//3} Bonus Game results.', '']
    for league in ('ADL', 'FAFL'):
        lines += [league, '---']
        if history is not None:
            lines += gotw_history_lines(league, history.get(league, []), target_week - 1)
        total = len(candidates[league])
        for rank, r in enumerate(candidates[league], 1):
            lines += [
                f'{rank}. {r["team_a"]} ({r["a_record"]} | #{r["a_elo_rank"]} Elo: {r["a_elo"]:.0f} | Seed #{seeds[league][r["team_a_id"]]} | Streak: {r.get("a_streak", "unavailable")}) vs. '
                f'{r["team_b"]} ({r["b_record"]} | #{r["b_elo_rank"]} Elo: {r["b_elo"]:.0f} | Seed #{seeds[league][r["team_b_id"]]} | Streak: {r.get("b_streak", "unavailable")})',
                'Blurb: ' + (r.get('blurb') or make_blurb(league, r)['text']),
            ]
            if target_week == 17:
                lines += [f'Projected Points: {r["a_projected_points"]:.1f}/{r["b_projected_points"]:.1f}', '']
                continue
            if postseason:
                lines += [
                    f'Average Elo: {r["combined_elo"]/2:.0f}; Combined Elo: {r["combined_elo"]:.1f} (#{r["combined_elo_rank"]} of {total}); Elo Difference: {r["elo_difference"]:.1f} (#{r["elo_difference_rank"]} of {total}, closest first)',
                    f'Projected Points: {r["a_projected_points"]:.1f}/{r["b_projected_points"]:.1f}; Combined: {r["combined_points"]:.1f} (#{r["combined_points_rank"]} of {total}); Difference: {r["points_difference"]:.1f} (#{r["points_difference_rank"]} of {total}, closest first)',
                ]
                lines.append('')
                continue
            lines += [
                f'Playoff Percentage Points Up For Grabs: {float(r["combined_swing"]):.1f} (#{r["impact_rank"]} of 16) {scenarios(r, "playoff", 0)}',
                f'Playoff Seed Swing: {float(r["combined_seed_swing"]):.2f} slots (#{r["seed_rank"]} of 16) {scenarios(r, "seed", 1)}',
                f'Average Elo: {r["combined_elo"]/2:.0f} (#{r["combined_rank"]} of 16); Elo Difference: {r["elo_difference"]:.1f} (#{r["difference_rank"]} of 16)',
            ]
            if league == 'ADL':
                lines.append(f'Draft-Order Swing: {float(r["combined_draft_swing"]):.2f} slots (#{r["draft_rank"]} of 16) {scenarios(r, "draft", 1)}')
            lines.append('')
        if league == 'ADL' and not postseason:
            lines += ['ADL draft slots are conference-specific projections: non-playoff teams by potential points; playoff-team order is provisional until postseason results. Pick ownership is not included.', '']
    return subject, '\n'.join(lines)


def maybe_send_gotw(state, dry_run=False, force=False):
    receipts = {league: document(repo, 'data/refresh_receipts/preliminary.json') or {}
                for league, (repo, _, _) in LEAGUES.items()}
    if any(type(r.get('week')) is int and r['week'] >= 12 for r in receipts.values()):
        return maybe_send_postseason_gotw(state, receipts, dry_run, force)
    started = time.perf_counter()
    candidates = {}; season = target = None; inputs = {}; standings_inputs = {}
    for league, (repo, league_id, _) in LEAGUES.items():
        swing = csv_document(repo, 'data/playoff_swing.csv')
        through = int(swing[0]['through_week']) if swing else -1
        elo = gotw_elo(repo, through)
        bonus_games = csv_document(repo, 'data/bonus_games.csv')
        inputs[league] = (swing, elo, bonus_games)
    ready = {
        league: (int(swing[0]['season']), int(swing[0]['through_week']), int(swing[0]['target_week']))
        for league, (swing, elo, bonus_games) in inputs.items() if swing and elo
    }
    if len(ready) < len(LEAGUES):
        if ready and not dry_run:
            through = max(value[1] for value in ready.values())
            for league in LEAGUES:
                if league not in ready:
                    ensure_swing_refresh(league, through)
        missing = ', '.join(league for league in LEAGUES if league not in ready)
        print(f'Game of the Week: waiting for swing or Elo data from {missing}')
        return False
    newest = max(ready.values())
    lagging = [league for league, value in ready.items() if value != newest]
    if lagging:
        if not dry_run:
            for league in lagging:
                ensure_swing_refresh(league, newest[1])
        print('Game of the Week: leagues are not aligned; repair requested for ' + ', '.join(lagging))
        return False
    for league, (repo, league_id, _) in LEAGUES.items():
        swing, elo, bonus_games = inputs[league]
        league_season = int(swing[0]['season']); through = int(swing[0]['through_week'])
        standings = mfl('leagueStandings', league_season, league_id, through)
        standings_inputs[league] = standings
        league_target, candidates[league] = gotw_candidates(league, swing, elo, standings, bonus_games)
        if season is None: season, target = league_season, league_target
        elif (season, target) != (league_season, league_target):
            print('Game of the Week: leagues are not aligned'); return False
    key = f'gotw:{season}:{target}'
    if key in state['sent'] and not force:
        print('Game of the Week: suggestions already sent'); return False
    for league, (_, league_id, _) in LEAGUES.items():
        context = fetch_context(season, league_id)
        context['standings'] = standings_inputs[league]
        used_kinds = []
        games = history_games(context.get('schedule'), target - 1)
        bonus = [r for r in inputs[league][2] or [] if int(r['season']) == season]
        for candidate in candidates[league]:
            for side in ('a', 'b'):
                candidate[side + '_streak'] = bonus_streak(candidate[f'team_{side}_id'], target - 1, games, bonus)
            story = make_blurb(league, candidate, context, used_kinds)
            used_kinds.append(story['kind'])
            candidate['blurb'] = story['text']
            print(f'{league} GoTW blurb evidence: ' + json.dumps(story, sort_keys=True))
    prepared = time.perf_counter()
    history = gotw_history(state, season, target - 1)
    seeds = {league: published_gotw_seeds(league, repo, season, target)
             for league, (repo, _, _) in LEAGUES.items()}
    subject, body = gotw_message(season, target, candidates, seeds, history)
    rendered = time.perf_counter()
    if dry_run:
        print(body)
        print(f'Game of the Week timings: inputs/ranking={prepared-started:.3f}s, email preparation={rendered-prepared:.3f}s, total={rendered-started:.3f}s')
        return False
    delivery_key = key + (':manual:' + os.environ['GITHUB_RUN_ID'] if force else '')
    deliver_once(state, delivery_key, lambda: send_email(subject, body, delivery_key), lambda: save_state(state))
    emailed = time.perf_counter()
    state['sent'][key] = dict(sent_at=datetime.now(timezone.utc).isoformat(), subject=subject)
    save_state(state)
    print('Game of the Week: suggestions submitted to the configured sole recipient')
    print(f'Game of the Week timings: inputs/ranking={prepared-started:.3f}s, email preparation={rendered-prepared:.3f}s, SMTP={emailed-rendered:.3f}s, total={emailed-started:.3f}s')
    return True


def format_value(value):
    return str(int(value)) if float(value).is_integer() else str(value)


@lru_cache(maxsize=1)
def franchise_abbreviations():
    return FRANCHISE_ABBREVIATIONS


@lru_cache(maxsize=1)
def player_teams():
    path = Path(__file__).parents[1] / 'data' / 'current_rosters.csv'
    if not path.exists():
        return {}
    with path.open(encoding='utf-8-sig') as source:
        return {row['player_id']: row['player_team'] for row in csv.DictReader(source)}


def correction_section_lines(impact, include_empty=True):
    week = impact['week']
    season = int(impact.get('season', os.environ.get('CURRENT_SEASON', '2026')))
    sections = []
    ext_pr = [row for row in impact.get('ext_pr', [])
              if row.get('old_score') is not None and row.get('new_score') is not None and
              float(row['old_score']) != float(row['new_score']) and
              priced_rank(row['position'], row.get('old_rank'), season) !=
              priced_rank(row['position'], row.get('new_rank'), season)]
    if ext_pr:
        heading = f'Week {week} ADL EXT PR changes (rostered, eligible players only)'
        sections += ['', heading, '-' * len(heading)]
        for row in ext_pr:
            team = row.get('player_team') or player_teams().get(str(row.get('player_id', '')), '')
            identity = ' '.join(part for part in (row['player'], team, row['position']) if part)
            sections.append(
                f'{identity} correction: {format_value(row["old_score"])} to '
                f'{format_value(row["new_score"])} points | 2026 PR update: '
                f'{row["position"]}{format_value(row["old_rank"])} to '
                f'{row["position"]}{format_value(row["new_rank"])}.'
            )
    if impact.get('all_play'):
        sections += ['', f'Week {week} All-Play changes', '-' * len(f'Week {week} All-Play changes')]
        abbreviations = franchise_abbreviations()
        rows = sorted(impact['all_play'], key=lambda row: (
            not bool(row.get('score_corrected')), str(row.get('franchise_id', '')),
            row.get('franchise', '')))
        for row in rows:
            franchise = row.get('franchise_abbr') or abbreviations.get(row['franchise'], row['franchise'])
            marker = '* ' if row.get('score_corrected') else ''
            sections.append(f'{marker}{franchise} correction: {format_value(row["old_wins"])} to {format_value(row["new_wins"])} APW.')
        if any(row.get('score_corrected') for row in rows):
            sections.append('* Team had its own weekly score corrected; unmarked teams changed only because the corrected scores altered All-Play comparisons.')
    if include_empty and not sections:
        return ['No EXT PR or weekly All-Play outcomes changed.']
    return sections


def correction_lines(result):
    impact = result.get('impact') or {}
    if str(impact.get('run_id')) != str(result['receipt']['run_id']):
        return ['Stat-correction impact details were not produced for this run.']
    sections = correction_section_lines(impact, include_empty=False)
    if impact.get('bonus_games'):
        sections += ['', 'Bonus Game changes', '------------------']
        for row in impact['bonus_games']:
            sections.append(f'{row["franchise"]} {row["event"]} Bonus Game changed from {row["old_result"]} to {row["new_result"]}.')
    other_weeks = [week for week in impact.get('other_weeks', [])
                   if correction_section_lines(week, include_empty=False)]
    if other_weeks:
        sections += ['', 'Corrections outside the current week',
                     '------------------------------------']
        for week in other_weeks:
            sections += correction_section_lines(week, include_empty=False)
    if sections:
        return sections
    if result['league'] == 'ADL':
        return ['No EXT PR, weekly All-Play, or completed Bonus Game outcomes changed.']
    return ['No weekly All-Play or completed Bonus Game outcomes changed.']


def scoring_audit_lines(receipt):
    unavailable = ['Scoring audit unavailable for this publication. MFL totals stand.']
    try:
        report = receipt['scoring_audit']
        if report['version'] != 1 or not report['digest'] or report['digest'] != receipt['player_score_digest']:
            return unavailable
        count, total = report['checked'], report['available']
        rows = report['differences']
        if not (0 < count <= total and len(rows) <= count):
            return unavailable
        if 'reconciliation' in report:
            detail = report['reconciliation']
            missing, feed, unknown, gaps = (detail[k] for k in
                ('missingFromMFL','eventFeedOnly','unexplained','unverifiedNotices'))
            if not all(isinstance(x,list) for x in (missing,feed,unknown,gaps)):
                return unavailable
            ids = [int(x['id']) for x in missing+feed+unknown]
            if len(set(ids))!=len(ids) or len(ids)>total:
                return unavailable
            lines = [f"Scoring audit — {count} of {total} player scores checked. MFL totals stand.",
                     f"Corrections missing from MFL scores — {len(missing)}"]
            if missing:
                lines.append("Check MFL application before revising results. Avoid duplicate support requests.")
            def player(row):
                return ' '.join(row['name'].split())[:80]+f" (MFL {int(row['id'])})"
            for group in (missing,feed):
                for r in group:
                    if not all(math.isfinite(r[k]) for k in ('prior','corrected','raw','official')):
                        return unavailable
            for r in missing:
                if r['official']!=r['prior'] or r['official']==r['corrected']:
                    return unavailable
                edits = ', '.join(f'{stat} {old} → {new}' for stat,old,new in r['changes'])
                lines.append(f"- {player(r)} — {edits}, MFL {r['official']:.1f}, expected {r['corrected']:.1f} ({r['corrected']-r['official']:+.1f})")
            if any(r['official']!=r['corrected'] for r in feed):
                return unavailable
            lines.append(f"MFL scores correct, raw event feed behind — {len(feed)}. No scoring action needed.")
            lines.append(f"Unexplained scoring differences — {len(unknown)}")
            for r in unknown:
                if not all(math.isfinite(r[k]) for k in ('official','calculated','difference')):
                    return unavailable
                lines.append(f"- Investigate {player(r)} — MFL {r['official']:.1f}, calculation {r['calculated']:.1f} ({r['difference']:+.1f})")
            if gaps:
                lines.append("Not classified, verify source or player identity — "+', '.join(' '.join(x.split())[:80] for x in gaps))
            if count<total:
                lines.append(f'{total-count} scores lacked comparable event or position data.')
            return lines
        lines = [f'Scoring audit of published inputs — {count} of {total} player scores checked, '
                 f'{len(rows)} discrepancies. MFL totals stand.']
        if receipt.get('process')=='corrections':
            lines.append('No verified correction comparison for this receipt. Raw differences alone do not establish an MFL scoring error.')
        if count < total:
            lines.append(f'{total-count} scores lacked comparable event or position data.')
        for row in rows:
            name = ' '.join(str(row['name']).split())[:80]
            lines.append(f"- {name} (MFL {int(row['id'])}) — official {row['official']:.1f}, "
                         f"event calculation {row['calculated']:.1f} ({row['difference']:+.1f})")
        return lines
    except Exception:
        return unavailable


def message(process, checked):
    receipt = checked[0]['receipt']
    league = checked[0]['league']
    if process == 'preliminary':
        label = 'Preliminary dashboard publication'
        scope = [
            'Weekly records and Elo ratings',
            'Playoff forecast and bracket',
            'Bonus Games dashboard',
            'Payouts winners and balances',
        ]
        if league == 'ADL':
            scope += ['Extension Calculator data',
                      'Official salary cap snapshot and Contract Admin Cap Rollover update']
        intro = (f'The Week {receipt["week"]} {league} preliminary dashboard is live. '
                 'This confirms dashboard publication, not official MFL Bonus Games entry.')
    else:
        label = 'Thursday correction publication complete'
        scope = [
            'Corrected weekly records and Elo ratings, where applicable',
            'Playoff and Bonus Games outputs',
            'Payouts winners and balances',
        ]
        if league == 'ADL':
            scope.append('Extension Calculator data, where applicable')
        intro = (f'The Week {receipt["week"]} {league} Thursday correction publication '
                 'completed successfully and the live dashboard was verified.')
    issues = [issue for result in checked for issue in result.get('reliability', [])]
    if issues:
        label += ' with reliability notices'
        intro = f'The Week {receipt["week"]} {league} publication is live. Review these reliability notices.'
    subject = f'{league} {receipt["season"]} Week {receipt["week"]}: {label}'
    lines = [subject, '', intro, '']
    if issues:
        lines += ['Reliability notices', *[f'- {issue}' for issue in issues], '']
    lines += ['Weekly publication scope:' if issues else 'Reconciled and verified:',
             *[f'- {item}' for item in scope], '',
             'All times are Eastern.', '']
    for result in checked:
        r = result['receipt']
        if process == 'corrections' and r['process'] != 'corrections':
            lines.append('No player-score changes requiring a new refresh; the existing published scores match MFL.')
            lines.append('Most recent completed refresh: ' + local_time(result['finished']))
        else:
            if r.get('triggered_at'):
                lines.append('MFL check triggered GitHub: ' + local_time(r['triggered_at']))
            else:
                lines.append('Manual refresh created in GitHub: ' + local_time(result['created']) + ' (no MFL-check trigger)')
            lines += ['GitHub job started: ' + local_time(result['started']),
                      'GitHub job completed: ' + local_time(result['finished'])]
            begin = datetime.fromisoformat(result['started'].replace('Z', '+00:00'))
            end = datetime.fromisoformat(result['finished'].replace('Z', '+00:00'))
            lines.append(f'Run duration: {(end-begin).total_seconds()/60:.1f} minutes')
        if process == 'corrections':
            if r.get('player_scores_captured_at'):
                lines.append('MFL player scores captured: ' + local_time(r['player_scores_captured_at']))
            if r.get('player_scores_verified_at'):
                lines.append('Same player-score revision verified after publication: ' + local_time(r['player_scores_verified_at']))
            lines.append('Due Bonus Games entries in MFL verified.')
            if r['process'] == 'corrections':
                for check in postseason_result_checks(r['week']):
                    lines.append(f'Week {r["week"]} {check} results match MFL in both conferences after stat corrections.')
            if 12 <= r['week'] < 17:
                lines.append(f'Week {r["week"] + 1} matchups verified in MFL.')

        lines += ['Payouts winners and balances verified; team-logo refresh queued separately.',
                  'Live site verified: ' + local_time(result['verified']),
                  'GitHub run: ' + result['url'],
                  'Dashboard: ' + result['site'], '']
        lines += scoring_audit_lines(r) + ['']
        if process == 'corrections' and r['process'] == 'corrections':
            lines += correction_lines(result) + ['']
    return subject, '\n'.join(lines)


def send_email(subject, body, key, to=None, cc=None, *, html=False):
    to = to or os.environ['WEEKLY_REPORT_EMAIL_TO']
    addresses = getaddresses([to])
    recipients = [address for _, address in addresses if address]
    if not recipients or any('\n' in address or '\r' in address for address in recipients):
        raise ValueError('At least one valid report recipient is required')
    sender = os.environ['ADL_ALERT_EMAIL_FROM']
    msg = EmailMessage()
    msg['From'], msg['To'], msg['Subject'] = sender, ', '.join(recipients), subject
    if cc:
        copied = [address for _, address in getaddresses([cc]) if address]
        if not copied or any('\n' in address or '\r' in address for address in copied):
            raise ValueError('Invalid CC recipient')
        msg['Cc'] = ', '.join(copied)
        recipients = list(dict.fromkeys(recipients + copied))
    msg['Date'] = format_datetime(datetime.now(timezone.utc))
    msg['Message-ID'] = '<' + hashlib.sha256(key.encode()).hexdigest() + '@analyticsfantasylabs.github.io>'
    msg.set_content(body, subtype='html' if html else 'plain')
    server = os.environ['ADL_SMTP_SERVER']
    parsed = urllib.parse.urlsplit(server if '://' in server else 'smtp://' + server)
    secure = parsed.scheme == 'smtps' or parsed.port == 465
    context = ssl.create_default_context()
    username = os.environ['ADL_SMTP_USERNAME'].strip()
    password = os.environ['ADL_SMTP_PASSWORD'].strip()
    # Gmail displays app passwords in four spaced groups; spaces are cosmetic.
    if re.fullmatch(r'(?:[a-z]{4} ){3}[a-z]{4}', password):
        password = password.replace(' ', '')
    factory = smtplib.SMTP_SSL if secure else smtplib.SMTP
    kwargs = {'context': context} if secure else {}
    with factory(parsed.hostname, parsed.port or (465 if secure else 587), timeout=45, **kwargs) as smtp:
        if not secure:
            smtp.starttls(context=context)
        # Some submission servers close the connection on an inline AUTH PLAIN
        # response. Prefer the challenge/response LOGIN flow when advertised.
        smtp.ehlo()
        if 'LOGIN' in smtp.esmtp_features.get('auth', '').upper().split():
            smtp.user = username
            smtp.password = password
            smtp.auth('LOGIN', smtp.auth_login, initial_response_ok=False)
        else:
            smtp.login(username, password, initial_response_ok=False)
        send_message_with_retries(smtp, msg, parseaddr(sender)[1], recipients)


def save_state(state, path=None):
    path = path or STATE_PATH
    repo = os.environ['GITHUB_REPOSITORY']
    url = f'https://api.github.com/repos/{repo}/contents/{path}'
    for attempt in range(4):
        try:
            # A failed PUT response may hide an accepted write. Re-read before
            # retrying, and preserve records committed by another writer.
            current = get_json(url + '?ref=main')
            remote = json.loads(contents_bytes(repo, current)) if current is not None else {}
            merged = dict(remote)
            for key, value in state.items():
                merged[key] = ({**remote.get(key, {}), **value}
                               if isinstance(value, dict) and isinstance(remote.get(key, {}), dict)
                               else value)
            encoded = (json.dumps(merged, separators=(',', ':'))+'\n').encode()
            if (path == FAILURE_REPORT_STATE_PATH and len(encoded) >= FAILURE_STATE_COMPACTION_BYTES
                    and isinstance(merged.get('checked'), dict)):
                # Routine successes are not incident or delivery evidence.
                merged['checked'] = {key: result for key, result in merged['checked'].items()
                                     if result != 'success'}
                encoded = (json.dumps(merged, separators=(',', ':'))+'\n').encode()
            if current and remote == merged and current.get('encoding') != 'none':
                state.update(merged)
                return
            payload = dict(message='Record league email reporting state',
                           content=base64.b64encode(encoded).decode(),
                           branch='main')
            if current:
                payload['sha'] = current['sha']
            get_json(url, payload, method='PUT')
            state.update(merged)
            return
        except urllib.error.HTTPError as exc:
            if exc.code not in (408, 409, 429, 500, 502, 503, 504) or attempt == 3:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt == 3:
                raise
        time.sleep(2 ** (attempt + 1))


def completion_inputs(*, retry=True):
    """Finish the read-only phase before any email or state mutation."""
    for attempt in range(3):
        try:
            receipts = {league: {process: document(repo, f'data/refresh_receipts/{process}.json')
                                 for process in ('preliminary', 'corrections')}
                        for league, (repo, _, _) in LEAGUES.items()}
            state = document(os.environ['GITHUB_REPOSITORY'], STATE_PATH) or {'sent': {}}
            return receipts, state
        except urllib.error.HTTPError as exc:
            headers = exc.headers or {}
            limited = exc.code == 429 or (exc.code == 403 and (
                headers.get('X-RateLimit-Remaining') == '0' or headers.get('Retry-After')))
            if limited:
                print('Error: GitHub quota exhausted during weekly receipt verification.', flush=True)
                delay = 60
                if str(headers.get('Retry-After')).isdigit():
                    delay = int(headers['Retry-After'])
                elif str(headers.get('X-RateLimit-Reset')).isdigit():
                    delay = int(headers['X-RateLimit-Reset']) - int(time.time()) + 2
            elif exc.code in (408, 500, 502, 503, 504):
                delay = 5 * (attempt + 1)
            elif exc.code == 403:
                print('Weekly receipt read denied before delivery.', flush=True)
                raise
            else:
                raise
            if not retry or attempt == 2 or delay > 90:
                print('Weekly receipt read deferred before delivery.', flush=True)
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if not retry or attempt == 2:
                print('Weekly receipt read deferred before delivery.', flush=True)
                raise
            delay = 5 * (attempt + 1)
        time.sleep(max(1, delay))
        # Do not mix inputs from before and after a quota reset.
        document.cache_clear()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--league', choices=LEAGUES)
    parser.add_argument('--process', choices=('preliminary', 'corrections'))
    parser.add_argument('--recipient-override')
    parser.add_argument('--force-resend', action='store_true')
    parser.add_argument('--force-gotw', action='store_true')
    args = parser.parse_args()
    targeted = any((args.league, args.process, args.recipient_override, args.force_resend))
    if args.force_gotw and targeted:
        parser.error('--force-gotw cannot be combined with targeted completion-report delivery')
    if targeted and not all((args.league, args.process, args.recipient_override)):
        parser.error('targeted delivery requires --league, --process, and --recipient-override')
    if args.force_resend and not targeted:
        parser.error('--force-resend is only available for targeted delivery')
    receipts, state = completion_inputs()
    if not targeted:
        maybe_send_gotw(state, args.dry_run, args.force_gotw)
    if args.force_gotw:
        return
    skipped_checks = pending = False
    for process in ('preliminary', 'corrections'):
        for league, files in receipts.items():
            if targeted and (league != args.league or process != args.process):
                continue
            receipt = files.get(process)
            if not receipt or receipt.get('status') != 'success' or \
                    process == 'corrections' and not receipt.get('bonus_mfl_verified'):
                print(f'{league} {process}: waiting for completion receipt')
                continue
            key = report_key(process, [dict(league=league, receipt=receipt)])
            if key in state['sent'] and not args.force_resend:
                print(f'{league} {process}: report already sent')
                continue
            try:
                result = published(league, receipt)
            except SkippedChecks as exc:
                skipped_checks = True
                print(f'::error::{league} {exc}. Check the official verification receipt before any replay.')
                continue
            if not result:
                pending = True
                print(f'{league} {process}: waiting for successful job, live site, or score corrections')
                continue
            if completion_is_stale(result['finished']):
                print(f'{league} {process}: stale completion receipt suppressed')
                if not args.dry_run and not args.force_resend:
                    state['sent'][key] = dict(
                        suppressed_at=datetime.now(timezone.utc).isoformat(),
                        reason='stale_completion_receipt',
                    )
                    save_state(state)
                continue
            subject, body = message(process, [result])
            if args.dry_run:
                print(body)
                continue
            recipient = args.recipient_override or (os.environ['ADL_WEEKLY_REPORT_EMAIL_TO'] if league == 'ADL'
                                                    else os.environ['FAFL_WEEKLY_REPORT_EMAIL_TO'])
            delivery_key = key + (':manual:' + os.environ['GITHUB_RUN_ID'] if args.force_resend else '')
            deliver_once(state, delivery_key, lambda: send_email(subject, body, delivery_key, recipient), lambda: save_state(state))
            if not args.force_resend:
                state['sent'][key] = dict(sent_at=datetime.now(timezone.utc).isoformat(), subject=subject)
                save_state(state)
            print(f'{league} {process}: report submitted')

    # Preserve the workflow's ordinary retry window for independent pending work.
    if skipped_checks and not pending:
        raise SystemExit('Required postseason checks skipped. Completion unverified.')


if __name__ == '__main__':
    main()
