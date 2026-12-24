"""Identical admission checks at dispatch and on the private runner."""
import math
from datetime import datetime, timedelta

AI_LIMIT = 300
RESERVE = 500
JOB = 9  # 8-minute standard Linux timeout plus rounding
HISTORY = 'actions/workflows/private-investigation.yml/runs?per_page=100&created=%3E%3D'
CLOCK = 'actions/workflows/guardian.yml/runs?branch=main&event=schedule&per_page=3'


def affordable(record, now):
    try:
        b = record['billing']
        used, projected = b['usedLinuxEquivalentMinutes'], record['projectedMonthEnd']
        if not (b['plan']=='free' and b['status']=='verified' and b['month']==now.strftime('%Y-%m')
                and b['billedActionsUSD']==0 and b['nonstandardComputeUSD']==0
                and record['runtimeStatus']=='available' and record['discretionaryPaused'] is False
                and timedelta() <= now-datetime.fromisoformat(b['checkedAt']) <= timedelta(hours=12)
                and 0 <= used <= projected <= 1440 and b['includedMinutes'] >= 2000
                and 560 <= b['remainingLinuxEquivalentMinutes'] <= 2000):
            return False
        plan = record['planProjection']
        missing = plan['unmeasuredScheduledWorkflows']
        if not isinstance(missing,list) or len(set(missing)) != len(missing):
            return False
        if not missing:
            return record['forecastVerified'] is True
        if record['forecastVerified'] is not False or plan['version'] != 5:
            return False
        reset = datetime.fromisoformat(plan['resetAtAssumed'])
        days = math.ceil((reset-now).total_seconds()/86400)
        slots = plan['checkpointJobsRemaining']
        audits = len(plan['weeklyAuditDates'])
        if not (1 <= days <= 32 and type(slots) is int and slots > 0):
            return False
        # Add the entire ceiling on top of the normal estimate. Include boundary dates.
        costs = {'guardian.yml':6*slots, 'initial-lineup.yml':12*(days+1),
                 'sync_chi_team_tools.yml':13*(days+1),
                 'league-audit.yml:contracts':7*audits, 'league-audit.yml:guardian':6*audits}
        margin = sum(costs[name] for name in missing)
        return projected+margin <= 1440 and b['remainingLinuxEquivalentMinutes'] >= 560+margin
    except (KeyError,TypeError,ValueError,OverflowError,AttributeError):
        return False


def admit(record, now, read, current=None):
    if not affordable(record,now):
        return None
    # The quarter-hour rollback clock must actually be skipping private runners.
    wakeups = read(CLOCK)['workflow_runs']
    if (len(wakeups)!=3 or any(r['conclusion']!='skipped' for r in wakeups)
            or not timedelta() <= now-datetime.fromisoformat(wakeups[0]['created_at']) < timedelta(hours=12)):
        return None
    # Include the prior month boundary and re-attempts. Reserve the full timeout
    # even on cancelled jobs. Incomplete history or concurrent work blocks dispatch.
    history = read(HISTORY+(now-timedelta(days=32)).strftime('%Y-%m-%dT%H:%M:%SZ'))
    rows = history['workflow_runs']
    if len(rows)!=history['total_count'] or len(rows)>=100:
        return None
    attempts = int(current is None)
    seen = False
    for r in rows:
        if type(r['run_attempt']) is not int or r['run_attempt']<1:
            return None
        attempts += r['run_attempt']
        if current is not None and str(r['id'])==current:
            seen = True
        elif r['status']!='completed':
            return None
    if current is not None and not seen:
        return None
    if attempts*JOB > AI_LIMIT:
        return None
    return rows
