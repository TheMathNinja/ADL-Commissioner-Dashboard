"""Daily private usage estimate inside the existing free public reporter job.

GitHub billing is authoritative. Job timing estimates include per-job rounding;
they are not an invoice. Never publish financial details into public run output.
"""
import math
import json
import os
from pathlib import Path
from zoneinfo import ZoneInfo
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from calendar import monthrange

from guardian_health_monitor import REPO, STATE, decode, persist, stamp
from guardian_check_policy import CHECK_OFFSETS_MINUTES

PATH = 'data/actions_budget.json'
ALLOWANCE = 2000
PLAN_PATH = Path(__file__).resolve().parents[1] / 'contracts/actions_budget_plan.json'


def configured_projection(now, schedules, plan=None, measurements=None, conservation=False, runner='ubuntu-24.04', public_basic=False):
    """Forward schedule model, independent of expensive historical job averages."""
    plan = plan or json.loads(PLAN_PATH.read_text())
    measurements = measurements or {}
    assumptions = []
    def cost(workflow, fallback):
        measured = measurements.get(workflow, {}).get('meanRoundedMinutes')
        if measured is None:
            assumptions.append(workflow)
            return fallback
        if not math.isfinite(measured) or measured <= 0:
            raise ValueError('Invalid measured job cost')
        return measured
    if tuple(plan['checkpointOffsetsMinutes']) != CHECK_OFFSETS_MINUTES:
        raise ValueError('Budget plan and Guardian checkpoints disagree')
    zone = ZoneInfo(plan['resetTimezoneAssumption'])
    local = now.astimezone(zone)
    reset = local.replace(year=local.year + (local.month == 12), month=local.month % 12 + 1,
                          day=1, hour=0, minute=0, second=0, microsecond=0)
    days = (reset - now).total_seconds() / 86400
    slots = {kickoff - timedelta(minutes=offset) for kickoff in schedules
             for offset in CHECK_OFFSETS_MINUTES
             if now <= kickoff - timedelta(minutes=offset) < reset}
    audit_dates = []
    day = local.date()
    while day < reset.date():
        if day.weekday() == plan['weeklyAuditWeekday']:
            audit_dates.append(day.isoformat())
        day += timedelta(days=1)
    runner_floor = {'ubuntu-slim': 2 / 3, 'ubuntu-24.04-arm': 5 / 6}.get(runner)
    fallback_cost = runner_floor if runner_floor is not None else plan['minutesPerCheckpointJob']
    checkpoint_cost = cost('guardian.yml', fallback_cost)
    if runner_floor is not None:
        checkpoint_cost = max(runner_floor, checkpoint_cost)
    audit_cost = (cost('league-audit.yml:contracts', 1) + cost('league-audit.yml:guardian', 2))
    components = {'preKickoff': len(slots) * checkpoint_cost,
                  'weeklyCloudAudits': len(audit_dates) * audit_cost}
    for name, settings in plan['dailyScheduledComponents'].items():
        scheduled = local.replace(hour=settings['hourEastern'], minute=0, second=0, microsecond=0)
        count = 0
        while scheduled < reset:
            count += scheduled >= now
            scheduled += timedelta(days=1)
        workflow = {'morningProtection': 'initial-lineup.yml', 'chiSync': 'sync_chi_team_tools.yml'}[name]
        scheduled_cost = cost(workflow, runner_floor if runner_floor is not None and name == 'morningProtection' else settings['minutesPerJob'])
        if runner_floor is not None and name == 'morningProtection':
            scheduled_cost = max(runner_floor, scheduled_cost)
        components[name] = count * scheduled_cost
    components.update({name: math.ceil(days * rate) for name, rate in plan['dailyAllowances'].items()})
    # Requests are demand-driven. Observed current-code demand may raise, never
    # erase, the explicit reserve when the short observation window is quiet.
    forecast = measurements.get('refresh_chi_team_tools.yml', {})
    observations = forecast.get('observations', [])
    if observations and forecast.get('meanRoundedMinutes'):
        span = max(1, min(14, (now - min(stamp(row['createdAt']) for row in observations)).total_seconds() / 86400))
        components['forecastRequestsAndInspections'] = max(
            components['forecastRequestsAndInspections'],
            math.ceil(days * len(observations) / span * forecast['meanRoundedMinutes']))
    if conservation:
        components.update(weeklyCloudAudits=0, chiSync=0, additionalUpgradePreflights=0,
                          forecastRequestsAndInspections=4, changesRetriesAndColdTestRuns=4)
    if public_basic:
        components.update(preKickoff=0, morningProtection=0)
        # Clicked refreshes remain billable and uncapped. This is an allowance,
        # not a claim that the public checker makes private model work free.
        manual = measurements.get('sync_chi_team_tools.yml', {})
        per_job = max(3, manual.get('meanRoundedMinutes') or 0)
        observations = manual.get('observations', [])
        rate = 1
        if observations:
            span = max(1, min(14, (now - min(stamp(r['createdAt']) for r in observations)).total_seconds() / 86400))
            rate = max(rate, len(observations) / span)
        components['manualRefreshes'] = math.ceil(days * rate * per_job)
    total = sum(components.values())
    return {'version': plan['version'], 'source': 'configured checkpoints and explicit planning allowances; not a cap',
            'resetAtAssumed': reset.isoformat(), 'daysRemaining': round(days, 2),
            'checkpointOffsetsMinutes': list(CHECK_OFFSETS_MINUTES), 'checkpointJobsRemaining': len(slots),
            'minutesPerCheckpointJob': checkpoint_cost,
            'componentsThroughReset': components, 'minutesThroughReset': total,
            'projectedDailyMinutes': round(total / max(days, 1), 2),
            'weeklyAuditDates': audit_dates, 'additionalDemandExcluded': True,
            'unmeasuredScheduledWorkflows': assumptions,
            'runtimeBasis': 'current-software rounded job means, with explicit fallback allowances'}


def upcoming_kickoffs(api, now):
    from guardian_fallback import get_json, rows
    coverage = decode(api(REPO, 'contents/' + STATE + '?ref=main'))
    weeks = [int(value['week']) for value in coverage['schedules'].values()]
    if not weeks or not 1 <= min(weeks) <= 18:
        raise ValueError('No valid active-week budget schedule')
    # Include a rollover buffer, but avoid fetching the entire season every day.
    count = math.ceil((monthrange(now.year, now.month)[1] - now.day + 1) / 7) + 2
    season = now.year if now.month > 2 else now.year - 1
    result = set()
    for week in range(min(weeks), min(19, min(weeks) + count)):
        value = get_json(f'https://api.myfantasyleague.com/{season}/export?TYPE=nflSchedule&W={week}&JSON=1')['nflSchedule']
        if int(value['week']) != week:
            raise ValueError('Budget schedule week mismatch')
        for matchup in rows(value.get('matchup')):
            result.add(datetime.fromtimestamp(int(matchup['kickoff']), timezone.utc))
    if not result:
        raise ValueError('No usable kickoff schedule for budget projection')
    return result


def minutes(jobs):
    total = 0
    for job in jobs:
        if not job.get('started_at') or not job.get('completed_at') or job.get('conclusion') == 'skipped':
            continue
        duration = max(0, (stamp(job['completed_at']) - stamp(job['started_at'])).total_seconds())
        labels = ' '.join(job.get('labels', [])).lower()
        multiplier = 10 if 'macos' in labels else 2 if 'windows' in labels else 1
        total += math.ceil(duration / 60) * multiplier
    return total


def collect(api, now, runner_handoff=False, prior=None, projection=None):
    groups = defaultdict(list)
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    # Daily queries avoid GitHub's 1,000-run search cap during a dispatch storm.
    day = start
    while day <= now:
        for page in range(1, 51):
            value = api(REPO, f'actions/runs?created={day:%Y-%m-%d}&per_page=100&page={page}')
            runs = value['workflow_runs']
            for run in runs:
                if run.get('status') == 'completed' and run.get('conclusion') != 'skipped':
                    groups[run['path']].append(run)
            if len(runs) < 100:
                break
        else:
            raise RuntimeError('Usage scan exceeded its bounded daily limit')
        day += timedelta(days=1)
    estimated = 0
    daily = 0
    details = []
    previous = {row['workflow']: row for row in (prior or {}).get('workflows', [])}
    for path, runs in groups.items():
        latest = sorted(runs, key=lambda r: (r['created_at'], r['id']), reverse=True)
        samples = [minutes(api(REPO, f'actions/runs/{r["id"]}/jobs?filter=all&per_page=100')['jobs'])
                   for r in latest[:3]]
        average = sum(samples) / len(samples)
        estimate = average * len(runs)
        # A faster deployment changes future pace, not minutes already consumed.
        old = previous.get(path) if (prior or {}).get('month') == now.strftime('%Y-%m') else None
        if old:
            estimate = old['estimatedMinutes'] + max(0, len(runs) - old['runs']) * average
        estimated += estimate
        recent = sum(stamp(r['created_at']) >= now - timedelta(days=7) for r in runs)
        future_daily = recent / min(7, max(1, (now - start).total_seconds() / 86400)) * average
        if runner_handoff and path.endswith('/guardian-coverage.yml'):
            future_daily = 0
        daily += future_daily
        details.append({'workflow': path, 'runs': len(runs), 'sampleMinutes': samples,
                        'estimatedMinutes': round(estimate, 1), 'projectedDailyMinutes': round(future_daily, 1)})
    remaining_days = max(0, monthrange(now.year, now.month)[1] - now.day + (24 - now.hour) / 24)
    result = {'schemaVersion': 1, 'checkedAt': now.isoformat(), 'month': now.strftime('%Y-%m'),
            'source': 'sampled rounded job timing; estimate, not GitHub billing',
            'allowance': ALLOWANCE, 'target': 1500, 'estimatedUsed': round(estimated, 1),
            'projectedDailyMinutes': round(daily, 1), 'daysRemaining': round(remaining_days, 1),
            'projectedMonthEnd': round(estimated + daily * remaining_days, 1),
            'coverageHandoffAssumed': runner_handoff, 'workflows': details}
    if projection:
        result.update(historicalDailyMinutes=result['projectedDailyMinutes'],
                      planProjection=projection,
                      projectedDailyMinutes=projection['projectedDailyMinutes'],
                      projectedMonthEnd=round(estimated + projection['minutesThroughReset'], 1))
    return result


def review(api, now, dry=False):
    try:
        original = api(REPO, 'contents/' + PATH + '?ref=main')
    except (OSError, RuntimeError) as error:
        cause = error
        while cause.__cause__ is not None:
            cause = cause.__cause__
        if getattr(cause, 'code', None) != 404:
            raise
        original = {'sha': None}
    prior = decode(original) if original.get('sha') else {}
    plan = json.loads(PLAN_PATH.read_text())
    conservation = os.environ.get('PRIVATE_DISCRETIONARY_ACTIONS') == 'paused'
    runner = os.environ.get('GUARDIAN_RUNNER') or 'ubuntu-24.04'
    import guardian_budget as budget
    retry_hours = 24 if prior.get('billing', {}).get('status') == 'verified' else 0.5
    if budget.enabled():
        retry_hours = min(retry_hours, 1 if budget.tier(prior, now) else 6)
    if (prior.get('schemaVersion') == 2 and prior.get('month') == now.strftime('%Y-%m')
            and prior.get('checkedAt') and now - stamp(prior['checkedAt']) < timedelta(hours=retry_hours)
            and prior.get('planProjection', {}).get('version') == plan['version']
            and prior.get('discretionaryPaused', False) == conservation
            and prior.get('basicPublicOwner', False) == (os.environ.get('GUARDIAN_BASIC_OWNER') == 'public-basic-v1')
            and prior.get('guardianRunner', 'ubuntu-24.04') == runner):
        return prior
    from actions_billing import read, BillingUnavailable
    from actions_runtime import measure
    try:
        billing = read(api, now)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError) as error:
        billing = {'status': 'unavailable', 'checkedAt': now.isoformat(),
                   'reason': str(error) if isinstance(error, BillingUnavailable) else 'billing_read_unavailable'}
        previous = prior.get('billing', {})
        billing['firstUnavailableAt'] = previous.get('firstUnavailableAt', now.isoformat())
        last = previous if previous.get('status') == 'verified' else previous.get('lastVerified')
        if last:
            billing['lastVerified'] = last
    try:
        measurements = measure(api, now, prior)
        runtime_status = 'available'
    except (OSError, RuntimeError, ValueError, KeyError, TypeError):
        measurements = {}
        runtime_status = 'unavailable'
    projection = configured_projection(now, upcoming_kickoffs(api, now), plan, measurements, conservation, runner,
                                       public_basic=os.environ.get('GUARDIAN_BASIC_OWNER') == 'public-basic-v1')
    verified = billing['status'] == 'verified'
    used = billing['usedLinuxEquivalentMinutes'] if verified else None
    allowance = billing['includedMinutes'] if verified else ALLOWANCE
    remaining = billing['remainingLinuxEquivalentMinutes'] if verified else None
    value = {'schemaVersion': 2, 'checkedAt': now.isoformat(), 'month': now.strftime('%Y-%m'),
             'source': 'GitHub billing baseline plus measured-runtime forward estimate; not an invoice',
             'billing': billing, 'runtimeStatus': runtime_status, 'runtimeMeasurements': measurements,
             'basicPublicOwner': os.environ.get('GUARDIAN_BASIC_OWNER') == 'public-basic-v1',
             'discretionaryPaused': conservation,
             'guardianRunner': runner,
             'allowance': allowance, 'target': allowance * 0.75, 'estimatedUsed': used,
             'remainingMinutes': remaining, 'planProjection': projection,
             'daysRemaining': projection['daysRemaining'],
             'projectedDailyMinutes': projection['projectedDailyMinutes'],
             'availableDailyMinutes': round(remaining / max(projection['daysRemaining'], 1), 2) if verified else None,
             'projectedMonthEnd': round(used + projection['minutesThroughReset'], 2) if verified else None,
             'forecastVerified': verified and not projection['unmeasuredScheduledWorkflows']
                                 and not billing.get('nonstandardComputeUSD')}
    value['dispatchTier'] = budget.tier(value, now)
    print('Actions budget: billing ' + billing['status'] + '; runtime evidence ' + runtime_status +
          '; financial details retained privately')
    if not verified:
        print('Actions billing read status: ' + billing['reason'])
    if not dry:
        persist(PATH, original, value)
    return value
