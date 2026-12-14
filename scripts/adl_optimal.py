"""ADL 2026. Position limits from MFL league 60206, weeklyResults active players."""
import csv
import itertools
import sys
from decimal import Decimal
from collections import defaultdict

GROUPS = [
    (7, dict(QB=(1,1), RB=(1,2), WR=(2,4), TE=(1,2))),
    (2, dict(PK=(1,1), PN=(1,1))),
    (12, dict(DT=(2,3), DE=(2,3), LB=(1,3), CB=(2,4), S=(2,3))),
]


def optimal(rows):
    pools = defaultdict(list)
    seen = set()
    for pid, pos, score in rows:
        if pid in seen or not any(pos in group for _, group in GROUPS):
            raise ValueError(f'Duplicate player or unknown position: {pid}, {pos}')
        seen.add(pid)
        score = Decimal(0 if score in (None, '', 'NA') else str(score))
        if not score.is_finite():
            raise ValueError(f'Nonfinite player score: {pid}')
        pools[pos].append((score, pid))
    chosen = []
    for size, limits in GROUPS:
        for pos in limits:
            pools[pos].sort(reverse=True)
        ranges = [range(lo, min(hi, len(pools[pos])) + 1)
                  for pos, (lo, hi) in limits.items()]
        candidates = ([p for pos, n in zip(limits, counts) for p in pools[pos][:n]]
                      for counts in itertools.product(*ranges) if sum(counts) == size)
        best = max(candidates, key=lambda team: sum(x[0] for x in team), default=None)
        if best is None:
            raise ValueError(f'No legal lineup for {limits}')
        chosen.extend(best)
    ids = {pid for _, pid in chosen}
    if len(ids) != 21:
        raise ValueError('Duplicate player')
    return sum(x[0] for x in chosen), ids


def correct(team, positions):
    points, ids = optimal((p['id'], positions[p['id']], p.get('score')) for p in team['player'])
    if points < Decimal(team['score']):
        raise ValueError(f"Optimal below actual for {team['id']}")
    team['opt_pts'] = str(points)
    team['optimal'] = ','.join(sorted(ids)) + ','
    for p in team['player']:
        p['shouldStart'] = str(int(p['id'] in ids))


def audit(source, target):
    groups = defaultdict(list)
    with open(source, newline='') as f:
        rows = list(csv.DictReader(f))
    for i, row in enumerate(rows):
        groups[row['week'], row['franchise_id']].append((i, row['pos'], row['player_score']))
    selected = set()
    for key, pool in groups.items():
        try:
            _, ids = optimal(pool)
        except ValueError as error:
            raise ValueError(key) from error
        selected.update(ids)
    with open(target, 'w') as f:
        for i in range(len(rows)):
            print(int(i in selected), file=f)


if __name__ == '__main__':
    audit(*sys.argv[1:])


def apply_week(teams, players):
    positions = {pid: info.get('position') for pid, info in players.items()}
    for team in teams:
        if team['id'] != 'BYE':
            correct(team, positions)
