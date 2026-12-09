"""Bounded recovery for due MFL Bonus Games, separate from dashboard publication."""
from datetime import date, datetime, timedelta
import re

WORKFLOW = 'verify_bonus_mfl.yml'
DUE_WEEKS = (3, 6, 9, 12)
RETRY_INTERVAL = timedelta(minutes=30)
ALERT_AFTER = timedelta(minutes=90)


def eligible_weeks(week):
    return [w for w in DUE_WEEKS if w <= week]


def verified(receipt, league, season, due, now, run_id=None):
    try:
        week = receipt['week']
        results = receipt['results']
        return (
            (receipt['league'], receipt['season'], receipt['mode'], receipt['status'])
            == (league, season, 'official', 'success')
            and type(week) is int and due <= week <= 17
            and re.fullmatch(r'[0-9]+', str(receipt['run_id'])) is not None
            and (run_id is None or str(receipt['run_id']) == str(run_id))
            and re.fullmatch(r'[a-f0-9]{64}', receipt['source_sha256']) is not None
            and datetime.fromisoformat(receipt['verified_at'].replace('Z', '+00:00')) <= now
            and receipt['due_weeks'] == eligible_weeks(week)
            and [r['week'] for r in results] == eligible_weeks(week)
            and all(valid_rows(r) for r in results)
        )
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def valid_rows(result):
    week, rows = result['week'], result['rows']
    count = 2 if week == 12 else 1
    fields = ('W', 'L', 'T')
    return (len(rows) == 32 and {row['id'] for row in rows} == {f'{i:04}' for i in range(1, 33)}
            and all(row['week'] == week and all(type(row[k]) is int and row[k] >= 0 for k in fields)
                    and sum(row[k] for k in fields) == count for row in rows)
            and [sum(row[k] for row in rows) for k in fields] == [15*count, 15*count, 2*count])


def due_at(season, due, local):
    sept = date(season, 9, 1)
    first_tuesday = sept + timedelta(days=(-sept.weekday()) % 7 + 8)
    thursday = first_tuesday + timedelta(weeks=due - 1, days=2)
    return datetime(thursday.year, thursday.month, thursday.day, 5, tzinfo=local.tzinfo)


def reconcile(record, now, *, active, request, save, alert):
    opened = datetime.fromisoformat(record['opened'])
    attempts = record.setdefault('attempts', [])
    if not active and len(attempts) < 2 and (
            not attempts or now - datetime.fromisoformat(attempts[-1]) >= RETRY_INTERVAL):
        attempts.append(now.isoformat())
        save()  # Claim before dispatch; an uncertain response must not cause another POST.
        request()
        return
    if now - opened >= ALERT_AFTER:
        alert()
