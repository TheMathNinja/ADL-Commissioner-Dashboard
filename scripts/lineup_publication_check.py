"""Check the same private weekly publication Lineup Pro consumes. Never log rows."""
from datetime import date, datetime, timedelta, timezone
import math
from zoneinfo import ZoneInfo

EAST = ZoneInfo('America/New_York')
LEAGUES = ('ADL', 'FAFL')


def period(now):
    # CHI 2026 nfl-week-calendar.json, Tuesday midnight ET. Weekly reports end at 17.
    day = now.astimezone(EAST).date()
    week = 1 + (day - date(2026, 9, 8)).days // 7
    if 1 <= week <= 17:
        return week, datetime(2026, 9, 8, tzinfo=EAST) + timedelta(weeks=week-1)


def timestamp(raw):
    try:
        value = datetime.fromisoformat(raw.replace('Z', '+00:00'))
        if value.tzinfo:
            return value.astimezone(timezone.utc)
    except (TypeError, ValueError, AttributeError, OverflowError):
        pass


def scored(row):
    if not isinstance(row, dict) or not row.get('player') or not row.get('pos'):
        return False
    try:
        return not isinstance(row.get('pred_pts'), bool) and math.isfinite(float(row.get('pred_pts')))
    except (ValueError, TypeError, OverflowError):
        return False


def usable(report):
    return (isinstance(report, dict) and isinstance(report.get('rows'), list)
            and isinstance(report.get('columns'), list)
            and all(k in report['columns'] for k in ('player','pos','pred_pts'))
            and any(map(scored, report['rows'])))


def missing(data, week, now):
    snapshot = data.get('snapshot') or {}
    generated = timestamp(snapshot.get('generatedAt'))
    active = period(now)
    if (not active or active[0] != week or snapshot.get('restored')
            or snapshot.get('season') != 2026 or type(snapshot.get('week')) is not int
            or snapshot['week'] != week or not generated or not active[1] <= generated <= now):
        return list(LEAGUES)
    reports = snapshot.get('reports') or {}
    return [lg for lg in LEAGUES if not all(usable(reports.get(lg + suffix))
                                           for suffix in ('_lineup', '_allproj'))]
