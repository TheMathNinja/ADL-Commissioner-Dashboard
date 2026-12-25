"""Discover public owner repositories without reading their source or formulas."""
import re
import math
import base64
import json
from datetime import datetime, timedelta

OWNER = 'TheMathNinja'


def repositories(get_json):
    result = set()
    for page in range(1, 101):
        batch = get_json(f'https://api.github.com/users/{OWNER}/repos?type=owner&per_page=100&page={page}')
        if not isinstance(batch, list):
            raise RuntimeError('Account repository inventory unavailable')
        for repo in batch:
            name = repo.get('full_name', '')
            if (repo.get('owner', {}).get('login', '').lower() != OWNER.lower()
                    or not re.fullmatch(OWNER + r'/[A-Za-z0-9_.-]+', name, re.I)
                    or repo.get('private') is not False):
                raise RuntimeError('Unexpected repository in public owner inventory')
            result.add(name)
        if len(batch) < 100:
            if not result:
                raise RuntimeError('Empty account repository inventory')
            return sorted(result)
    raise RuntimeError('Account repository inventory pagination did not finish')


def _verified_cached_forecast(repo, run, snapshot, fetched, api):
    """Only a fresh MFL score sample can replace a queued scheduled Watch."""
    if (run.get('event') != 'schedule' or run.get('head_branch') != 'main'
            or snapshot['source'] != 'MFL live scores with cached forecast inputs'
            or snapshot['clockDiagnostics']['mflCheckedAt'] != snapshot['fetchedAt']
            or snapshot['sourceWeek'] != snapshot['week'] or not snapshot['liveProbabilityModel']
            or snapshot.get('forecastsPending') or snapshot.get('liveProbabilityUnavailable')
            or (snapshot['week'] <= 12 and snapshot.get('liveBonusProbabilityUnavailable'))):
        return False
    origin = datetime.fromisoformat(snapshot['inputsAsOf'].replace('Z', '+00:00'))
    generated = datetime.fromisoformat(snapshot['publicationGeneratedAt'].replace('Z', '+00:00'))
    if not (generated <= origin <= fetched <= origin + timedelta(minutes=30)):
        return False
    if snapshot['week'] in (14, 16) and not any(t.get('postseasonWin') for t in snapshot['teams']):
        return False
    teams = {team['id']: team for team in snapshot['teams']}
    if set(teams) != {f'{i:04d}' for i in range(1, 33)}:
        return False
    scheduled = False
    for team in teams.values():
        if (not isinstance(team['starters'], list)
                or len({p['id'] for p in team['starters']}) != len(team['starters'])):
            return False
        for total, field, tolerance in [('score', 'score', .051), ('projectedScore', 'liveProjection', .000002)]:
            if (type(team[total]) not in (int, float) or not math.isfinite(team[total])
                    or not math.isclose(team[total], sum(p[field] for p in team['starters']), abs_tol=tolerance)):
                return False
        odds = team['liveMatchups']
        if (not isinstance(odds, dict) or not isinstance(team['opponentIds'], list)
                or set(odds) != set(team['opponentIds']) or (not odds and snapshot['week'] <= 12)):
            return False
        for opponent, row in odds.items():
            reverse = teams[opponent]['liveMatchups'][team['id']]
            if (opponent == team['id'] or not all(type(row[k]) in (int, float) and 0 <= row[k] <= 1
                                                 for k in ('win', 'tie', 'loss'))
                    or not math.isclose(row['win'] + row['tie'] + row['loss'], 1)
                    or row['win'] != reverse['loss'] or row['tie'] != reverse['tie']):
                return False
            scheduled = True
    item = api(repo, 'contents/docs/bonus-games/matchups/index.json?ref=main')
    index = json.loads(base64.b64decode(item['content']))
    return (scheduled and index['league'] == snapshot['league'] and index['season'] == snapshot['season']
            and index['currentWeek'] == snapshot['week'] and index['generatedAt'] == snapshot['publicationGeneratedAt'])


def recovered_live_watch_cancellation(repo, run, jobs, api, now):
    leagues = {'TheMathNinja/ADL-GM-Dashboard':'ADL', 'TheMathNinja/FAFL-GM-Dashboard':'FAFL'}
    if (repo not in leagues or run.get('path') != '.github/workflows/live_bonus_watch.yml'
            or run.get('conclusion') != 'cancelled' or jobs):
        return False
    try:
        head = api(repo, 'git/ref/heads/live-bonus-watch')['object']['sha']
        item = api(repo, 'contents/live.json?ref=' + head)
        if item.get('encoding') == 'none':
            item = api(repo, 'git/blobs/' + item['sha'])
        snapshot = json.loads(base64.b64decode(item['content']))
        fetched = datetime.fromisoformat(snapshot['fetchedAt'].replace('Z', '+00:00'))
        ended = datetime.fromisoformat(run['updated_at'].replace('Z', '+00:00'))
        teams = snapshot['teams']
        return (snapshot['league'] == leagues[repo]
                and snapshot['season'] == now.year - int(now.month < 3)
                and isinstance(snapshot['week'], int) and 1 <= snapshot['week'] <= 17
                and len(teams) == 32 and len({team['id'] for team in teams}) == 32
                and 0 <= (now - fetched).total_seconds() <= timedelta(minutes=10).total_seconds()
                and fetched > ended
                and (snapshot['source'] == 'MFL fresh live raw stats with liveScoring fallback'
                     or (jobs == [] and _verified_cached_forecast(repo, run, snapshot, fetched, api))))
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
        return False
