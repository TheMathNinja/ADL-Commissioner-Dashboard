"""Report production failures separately from successful-publication emails."""
import argparse
import base64
import copy
import subprocess
from tempfile import TemporaryDirectory
from datetime import datetime, timedelta, timezone
import http.client
import json
import math
import smtplib
import os
import re
import urllib.request
from pathlib import Path, PurePosixPath
import email_weekly_completion as mail
from zoneinfo import ZoneInfo
from maintenance_failure_links import covered_components, WATCHDOG_STEP, exact_child_log
from guardian_incidents import covered_access_failure, validate_coverage, owned_check_failure, owned_startup_failure, owned_basic_failure, report_missing_checks
from guardian_incidents import assessor_startup_disposition
from failure_repair_policy import RULES as FAILURE_RULES, consider_replay, diagnose, fingerprint
import fafl_rebuild_repair as fafl_repair
import bonus_publication_watch as bonus_watch


def watchdog_maintenance_evidence(repo, run, job_list):
    """Identify only the exact dependency check, never a freshness/API failure."""
    if repo != COMMISSIONER or PurePosixPath(run.get('path', '')).name != 'dashboard_watchdog.yml':
        return False
    job = next((j for j in job_list if j['name'] == 'check-dashboard-freshness'), {})
    if not job.get('id'):
        return False
    try:
        log = subprocess.run(['gh', 'run', 'view', str(run['id']), '--repo', repo,
            '--job', str(job['id']), '--attempt', str(run.get('run_attempt', 1)), '--log-failed'],
            capture_output=True, text=True, encoding='utf8', errors='replace', timeout=30, check=True).stdout
        markers = re.findall(r'MAINTENANCE_FAILURE_EVIDENCE=(\{[^\r\n]+\})', log)
        if len(markers) != 1 or "Today's daily maintenance has unresolved component failures: " not in log:
            return False
        evidence = json.loads(markers[0])
        if not re.fullmatch(r'\d+', evidence['parent']) or not evidence['unresolved']:
            return False
        parent = api(DAILY_REPO, f"actions/runs/{evidence['parent']}/attempts/{int(evidence['attempt'])}")
        if (PurePosixPath(parent['path']).name != 'daily_adl_league_maintenance.yml' or
                parent.get('head_branch') != 'main' or str(parent['id']) != evidence['parent'] or
                parent.get('run_attempt', 1) != evidence['attempt']):
            return False
        parent_jobs = jobs(DAILY_REPO, parent)
        actual = {j['name']: j.get('conclusion') for j in parent_jobs}
        if any(actual.get(name) != status for name, status in evidence['unresolved'].items()):
            return False
        return parent, parent_jobs, evidence['unresolved']
    except (OSError, subprocess.SubprocessError, RuntimeError, ValueError, KeyError, TypeError):
        return False

STATE_PATH = mail.FAILURE_REPORT_STATE_PATH
LOOKBACK_DAYS = 7
OWNER = 'fili.mikey@gmail.com'
REPOS = ['TheMathNinja/ADL-GM-Dashboard', 'TheMathNinja/FAFL-GM-Dashboard', 'TheMathNinja/ADL-Commissioner-Dashboard']
GUARDIAN = 'TheMathNinja/Chicago-Bears-Lineup-Guardian'
PRIVATE_IMPACT = {
    'guardian-coverage.yml': 'Verification of required Guardian checks or its notification delivery did not complete. Missed-check coverage may be unavailable.',
    'guardian.yml': 'A Guardian check did not complete; lineup protection may be unavailable.',
    'initial-lineup.yml': 'The initial-lineup safety check did not complete.',
    'delayed-pickup.yml': 'The delayed IR pickup recheck did not complete.',
    'preflight.yml': 'The read-only Guardian readiness audit did not complete.',
    'league-audit.yml': 'The private cross-repository or Guardian readiness audit did not complete.',
    'model_contract_preflight.yml': 'Private model compatibility checks did not complete.',
    'refresh_chi_team_tools.yml': 'The private forecast and matching prepared-value refresh did not complete.',
    'sync_chi_team_tools.yml': 'The private trade synchronization did not complete.',
}
IMPACT = {
    'guardian_fallback.yml': 'The independent Guardian scheduling gate failed; backup dispatch may be unavailable. Required-check receipts remain monitored separately.',
    'automation-preflight.yml': 'The cross-repository or Guardian readiness audit did not complete.',
    'fafl-inactivity-watch.yml': 'FAFL inactivity evidence checks or owner/commissioner notifications did not complete. Existing watch deadlines remain recorded; no ownership changes were made.',
    'adl_week16_deposits.yml': 'Week 16 future deposit requirements may be incomplete. Check the snapshot and delivery receipts.',
    'email_adl_deposit_draft.yml': 'The annual ADL draft-capital deposit email to the owner could not be verified or delivered.',
    'daily_adl_league_maintenance.yml': 'The combined morning SalAdj, waiver-correction, roster/Extension, or Commissioner-alert package did not complete.',
    'refresh_extension_calculator.yml': 'ADL Elo, Bonus Games/MFL entries, Playoffs, postseason MFL schedule verification, Payouts, or EXT may be incomplete. See the failed components below.',
    'refresh.yml': 'FAFL Elo, Bonus Games/MFL entries, Playoffs, postseason MFL schedule verification, or Payouts may be incomplete. See the failed components below.',
    'poll_preliminary_scores.yml': 'The preliminary-score readiness check failed; the weekly refresh may not have been triggered.',
    'verify_bonus_mfl.yml': 'Due MFL Bonus Games did not pass full standings readback; completion email remains withheld.',
    'poll_score_corrections.yml': 'The correction freshness check failed. This does not establish that an earlier Thursday publication failed or was undone; this run could not check for newer changes.',
    'audit_thursday_scores.yml': 'Player and team reconciliation found discrepancies or incomplete inputs. Check the run summary and correction-audit.json. The audit leaves MFL scores unchanged.',
    'refresh_rosters.yml': 'Published roster-dependent tools may be stale.',
    'deploy_dashboard.yml': 'Verify the live GitHub Pages boards for EXT and War Room.',
    'rebuild_playoff_model.yml': 'The requested live playoff model rebuild/publication did not complete.',
    'elo_chart_range.yml': 'Elo graph maintenance or verification did not complete.',
    'daily-commissioner-alerts.yml': 'Commissioner rule checks or their notifications did not complete.',
    'dashboard_watchdog.yml': 'The Commissioner dashboard freshness check failed; its data may be stale.',
    'lineup-designation-snapshots.yml': 'The scheduled MFL lineup/injury designation snapshot may be missing.',
    'offseason-inactivity-monitor.yml': 'League inactivity monitoring or its notifications did not complete.',
    'update_dashboard.yml': 'Commissioner dashboard / salary-adjustment processing may be incomplete.',
    'waiver-cap-corrections.yml': 'Waiver salary-cap corrections or their notifications may be incomplete.',
    'weekly_salary_cap_accounting.yml': 'Official salary-cap snapshots/accounting may be incomplete.',
    'email_weekly_completion.yml': 'The owner completion report could not be delivered or verified.',
}
BAD = {'failure', 'timed_out', 'action_required', 'startup_failure', 'stale', 'cancelled'}
COMPLETED_JOB_EVIDENCE = {}
API_BACKOFF_UNTIL = {}
COMMISSIONER = 'TheMathNinja/ADL-Commissioner-Dashboard'
DAILY_REPO = 'TheMathNinja/ADL-GM-Dashboard'
FAFL_REPO = 'TheMathNinja/FAFL-GM-Dashboard'
DAILY_CHILDREN = {
    'update_dashboard.yml': ('Commissioner data', 'Refresh SalAdj and Commissioner data', 'Dispatch Commissioner-owned data refresh'),
    'waiver-cap-corrections.yml': ('Waiver corrections', 'Apply waiver cap corrections', 'Dispatch Commissioner-owned waiver corrections'),
    'daily-commissioner-alerts.yml': ('Commissioner alerts', 'Run Commissioner alerts', 'Dispatch Commissioner-owned alerts'),
}
PRIVATE_PARENT_STEPS = {
    'guardian': ('Audit Guardian behavior and both MFL memberships (read-only)', 'Dispatch and verify Guardian read-only audit privately'),
    'contracts': ('Verify cross-repository automation contracts', 'Dispatch and verify the complete private contract audit'),
}


def private_parent(run):
    if PurePosixPath(run.get('path','')).name != 'league-audit.yml':
        return None
    match = re.fullmatch(r'Private league audit - (guardian|contracts) - source (\d+)-(\d+)-\1(?: - inputs [0-9a-f]{64})?', run.get('display_title',''))
    return (match[2],int(match[3]),match[1]) if match else None


def private_child_link(repo, run, job, step):
    if (repo != COMMISSIONER or PurePosixPath(run.get('path','')).name != 'automation-preflight.yml'
            or (job.get('name'),step) not in PRIVATE_PARENT_STEPS.values() or not job.get('id')):
        return None
    try:
        log = subprocess.run(['gh','run','view',str(run['id']),'--repo',repo,'--job',str(job['id']),
            '--attempt',str(run.get('run_attempt',1)),'--log-failed'],capture_output=True,text=True,
            encoding='utf8',errors='replace',timeout=30,check=True).stdout
    except (OSError,subprocess.SubprocessError):
        return None
    ids = set(re.findall(r'Private audit: https://github.com/TheMathNinja/Chicago-Bears-Lineup-Guardian/actions/runs/(\d+)',log))
    return ids.pop() if len(ids)==1 else None


def pending_guardian_scan(run, by_name, failed, coverage_errors, now):
    # The child owns cause matching. A failed private history read must not
    # turn a previously reported outage into a new commit-specific incident.
    name, step = PRIVATE_PARENT_STEPS['guardian']
    if (GUARDIAN not in coverage_errors or failed != [name + ': ' + step]
            or run.get('head_branch') != 'main'
            or now >= gameday_time(run['updated_at']) + timedelta(minutes=30)):
        return False
    return bool(private_child_link(COMMISSIONER, run, by_name.get(name, {}), step))


def delivered_private_child(state, repo, run, jobs_by_name, line):
    name, _, step = line.partition(': ')
    job = jobs_by_name.get(name,{})
    child_id = private_child_link(repo,run,job,step)
    if child_id and any(key.startswith(GUARDIAN+':'+child_id+':')
                        and isinstance(value, str)
                        and value.startswith('resolved before notification; verified recovery: ')
                        for key, value in state.get('checked', {}).items()):
        return True
    return bool(child_id and any(key.startswith(GUARDIAN+':'+child_id+':') and
        entry.get('audit_parent') == str(run['id']) and entry.get('audit_attempt') == run.get('run_attempt',1)
        for key,entry in reported_records(state).items()))


def reported_records(state):
    return {**state.get('linked_reports',{}),**state['sent']}


def daily_child(run):
    spec = DAILY_CHILDREN.get(PurePosixPath(run.get('path', '')).name)
    if spec and run.get('event') == 'workflow_dispatch' and run.get('head_branch') == 'main':
        match = re.fullmatch(r'Daily maintenance (\d+) - ' + spec[0], run.get('display_title', ''))
        if match:
            return match[1], spec


def permit_parent(run, failed, codes, now):
    """Allow a bounded handoff to a completed, multi-component ADL report."""
    child = daily_child(run)
    allowed = {'Commissioner data': 'build-dashboard: Run SalAdjCurator script',
               'Commissioner alerts': 'daily-commissioner-alerts: Run commissioner alerts'}
    if not child or run.get('conclusion') != 'failure' or run.get('run_attempt', 1) != 1:
        return None
    parent_id, (label, name, step) = child
    marker = 'Error: MFL permit unavailable; request withheld'
    if (label not in allowed or failed != [allowed[label]] or
            codes.get(failed[0].partition(': ')[0]) not in {fingerprint([marker]*n) for n in range(1,5)} or
            now >= gameday_time(run['updated_at']) + timedelta(minutes=25)):
        return None
    try:
        parent = api(DAILY_REPO, 'actions/runs/' + parent_id)
        if (str(parent['id']) != parent_id or parent['head_branch'] != 'main' or
                parent['status'] != 'completed' or parent['conclusion'] != 'failure' or
                PurePosixPath(parent['path']).name != 'daily_adl_league_maintenance.yml' or
                now >= gameday_time(parent['updated_at']) + timedelta(minutes=21)):
            return None
        components = [j for j in jobs(DAILY_REPO, parent) if j.get('conclusion') == 'failure'
                      and j['name'] != 'Verify daily maintenance package']
        if len({j['name'] for j in components}) < 2:
            return None
        for job in components:
            if (job['name'] == name and job['started_at'] <= run['updated_at'] <= job['completed_at']
                    and any(s['name'] == step and s.get('conclusion') == 'failure' for s in job['steps'])
                    and propagated_child(DAILY_REPO, parent, job, step) == str(run['id'])):
                return parent_id, parent.get('run_attempt', 1)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return None


def propagated_child(repo, parent, job, step):
    if repo != DAILY_REPO or PurePosixPath(parent['path']).name != 'daily_adl_league_maintenance.yml':
        return None
    if not any((job['name'], step) == spec[1:] for spec in DAILY_CHILDREN.values()):
        return None
    return exact_child_log(parent, job)


def delivered_child(state, repo, run, jobs_by_name, line):
    name, _, step = line.partition(': ')
    job = jobs_by_name.get(name)
    if not job or not job.get('id'):
        return False
    child_id = propagated_child(repo, run, job, step)
    if not child_id:
        return False
    return any(key.startswith(f'{COMMISSIONER}:{child_id}:') and
               entry.get('daily_parent') == str(run['id']) and
               entry.get('daily_job') == name and
               job.get('started_at','~') <= entry['failed_at'] <= job.get('completed_at','')
               for key, entry in reported_records(state).items())
PRODUCTION_DISPATCH_NAMES = (
    re.compile(r'^(?:Poll Thursday score corrections|Poll preliminary score readiness) \(production\)$'),
    re.compile(r'^Preliminary ADL weekly update · Week \d+ · [a-f0-9]{64}$'),
    re.compile(r'^FAFL Inactivity Watch$'),
    re.compile(r'^ADL annual deposit draft$'),
    re.compile(r'^ADL Week 16 deposits$'),
    re.compile(r'^Official Week 16 cap snapshot \(deposit rollover\)$'),
    re.compile(r'^Daily ADL League Maintenance$'),
    re.compile(r'^Dashboard Watchdog$'),
    re.compile(r'^Synchronize MFL Bonus Games · official · source \d+(?: · attempt \d+)?$'),
    re.compile(r'^Official Week \d+ cap snapshot \(weekly package \d+\)$'),
    re.compile(r'^(?:Preliminary|Corrections) 60206 2026 week \d+'),
    re.compile(r'^Official (?:ADL|FAFL) (?:weekly update · Week \d+(?: · [a-f0-9]{64})?|correction update · Week \d+ · .+)$', re.IGNORECASE),
)


def rate_backoff_until(error, now):
    if error.code not in (403, 429):
        return None
    headers = error.headers or {}
    if error.code == 403 and headers.get('X-RateLimit-Remaining') != '0' and not headers.get('Retry-After'):
        if not error.fp or b'secondary rate limit' not in error.read(1024).lower():
            return None
    for name, base in (('Retry-After', now), ('X-RateLimit-Reset', 0)):
        try:
            value = float(headers.get(name, ''))
            if value >= 0 and value < float('inf'):
                return max(now + 1, base + value)
        except (ValueError, TypeError):
            pass
    return now + 60


def api(repo, path, *, allow_missing=False):
    url = f'https://api.github.com/repos/{repo}' + ('/' + path if path else '')
    account_repo = os.environ.get('ACCOUNT_FAILURE_COVERAGE') == 'true' and repo not in REPOS
    route = 'private' if repo == GUARDIAN or account_repo else 'workflow'
    if API_BACKOFF_UNTIL.get(route, 0) > mail.time.time():
        raise RuntimeError(f'GitHub {route} API is waiting for its rate-limit reset')
    error = None
    for attempt in range(5):
        try:
            if route == 'private':
                token = os.environ.get('PRIVATE_REPORT_TOKEN')
                if not token:
                    raise RuntimeError('Account/private failure-report coverage credential is unavailable')
                req = urllib.request.Request(url, headers={
                    'Authorization': 'Bearer ' + token, 'Accept': 'application/vnd.github+json',
                    'User-Agent': 'League-incident-reporter'})
                with urllib.request.urlopen(req, timeout=45) as response:
                    value = json.load(response)
            else:
                value = mail.get_json(url)
            if value is None:
                if allow_missing:
                    return None
                raise RuntimeError(f'GitHub resource unavailable: {repo}/{path}')
            return value
        except urllib.error.HTTPError as exc:
            if allow_missing and exc.code == 404:
                return None
            reset = rate_backoff_until(exc, mail.time.time())
            if reset is not None:
                API_BACKOFF_UNTIL[route] = reset
                raise RuntimeError(f'GitHub {route} API is waiting for its rate-limit reset') from exc
            if exc.code not in (408, 500, 502, 503, 504):
                raise RuntimeError(f'GitHub HTTP {exc.code} reading {repo}/{path}') from exc
            error = exc
        except (TimeoutError, OSError, http.client.IncompleteRead, json.JSONDecodeError) as exc:
            error = exc
        if attempt < 4:
            mail.time.sleep(min(8, 2 ** attempt))
    raise RuntimeError(f'GitHub API remained unavailable for {repo}/{path}') from error


def production(run):
    if run.get('_account_report'):
        return 'A GitHub Actions workflow did not complete. Review the failed checks below.'
    filename = PurePosixPath(run.get('path', '').split('@')[0]).name
    event = run.get('event')
    is_scheduled = event == 'schedule'
    title = run.get('display_title') or run.get('name', '')
    if filename == 'automation-preflight.yml' and not run.get('_audit_report'):
        return None
    if run.get('_private_report'):
        monitored_event = event in {'schedule','workflow_dispatch','push'} or (
            filename == 'guardian-coverage.yml' and event == 'workflow_run')
        return PRIVATE_IMPACT.get(filename) if run.get('head_branch') == 'main' and monitored_event else None
    is_orchestrated_dispatch = event == 'workflow_dispatch' and any(
        pattern.search(title) for pattern in PRODUCTION_DISPATCH_NAMES
    )
    audit = filename == 'automation-preflight.yml' and event in {'push','workflow_dispatch'}
    if run.get('head_branch') != 'main' or not (is_scheduled or is_orchestrated_dispatch or daily_child(run) or audit):
        return None
    return IMPACT.get(filename)


FINAL_LINEUP_WORKFLOW = 'daily-commissioner-alerts.yml'
FINAL_LINEUP_RUN_PREFIX = 'Recover final lineup review - Week '
FINAL_LINEUP_WAIT = timedelta(minutes=45)


def independently_monitored(repo, run):
    # Push-only provider probes belong to the private migration branch.
    # Keep failures in Actions. Never replay credential probes or count
    # another provider's success as recovery. Production CHI remains monitored.
    if (repo == GUARDIAN and run.get('event') == 'push'
            and run.get('head_branch') == 'chi/cloud-shadow-week15'
            and run.get('path') in {
                '.github/workflows/chi-provider-checks.yml',
                '.github/workflows/chi-sources.yml',
                '.github/workflows/chi-fs.yml',
                '.github/workflows/chi-browser.yml',
            }):
        return True
    # The Apps Script health timer retries this reporter and checks healthyAt.
    # Reporting individual attempts here would duplicate that incident.
    if repo != COMMISSIONER:
        return False
    path = run.get('path', '').split('@', 1)[0]
    return (path == '.github/workflows/email_workflow_failures.yml' or
            (path == f'.github/workflows/{FINAL_LINEUP_WORKFLOW}'
             and re.fullmatch(re.escape(FINAL_LINEUP_RUN_PREFIX) + r'\d{1,2}', run.get('display_title', ''))))


def runs(repo):
    # Filtered Actions searches stop at 1,000 even when total_count is larger.
    # Freeze the upper bound so new runs cannot displace entries between pages.
    end = datetime.now(timezone.utc).replace(microsecond=0)
    account = os.environ.get('ACCOUNT_FAILURE_COVERAGE') == 'true'
    branch = '' if account else '&branch=main'
    size = 100 if account else 20

    class PageMismatch(RuntimeError):
        pass

    def window(start, stop):
        # Never expose partial attempts. Keep the original bounds and retry
        # only inconsistent pagination, not denial, backoff or writer calls.
        try:
            rows = list(pages(start, stop, size))
        except PageMismatch as error:
            print(f'{repo}: {error}; rechecking the same interval with smaller pages')
            mail.time.sleep(2)
            rows = list(pages(start, stop, size // 2))
        return rows

    def pages(start, stop, size):
        interval = f'{start:%Y-%m-%dT%H:%M:%SZ}..{stop:%Y-%m-%dT%H:%M:%SZ}'
        seen = set()
        for page in range(1, 1000 // size + 1):
            result = api(repo, f'actions/runs?per_page={size}&page={page}{branch}&created={interval}')
            total = result.get('total_count')
            if total is not None and total > 1000:
                if page != 1 or start >= stop:
                    raise RuntimeError('Cannot verify complete run history')
                midpoint = start + timedelta(seconds=int((stop - start).total_seconds()) // 2)
                yield from window(midpoint + timedelta(seconds=1), stop)
                yield from window(start, midpoint)
                return
            batch = result['workflow_runs']
            for run in batch:
                if total is not None:
                    if run['id'] in seen:
                        raise PageMismatch('Duplicate Actions page entry')
                    seen.add(run['id'])
                yield run
            if len(batch) < size or total is not None and len(seen) == total:
                if total is not None and len(seen) != total:
                    raise PageMismatch('Incomplete Actions page')
                return
        raise PageMismatch('Unverified Actions search limit')

    yield from window(end - timedelta(days=LOOKBACK_DAYS), end)


def recent_successes(state, repo, history):
    # Compaction removes routine successes from checked. Keep only exact,
    # still-visible attempts whose job lists have already been inspected.
    previous = state.get('verified_successes', {}).get(repo, {})
    current = {}
    for run in history:
        if run.get('status') != 'completed' or run.get('conclusion') != 'success':
            continue
        identity = f"{run['id']}:{run.get('run_attempt', 1)}"
        if run.get('updated_at') and previous.get(identity) == run['updated_at']:
            current[identity] = run['updated_at']
    state.setdefault('verified_successes', {})[repo] = current
    return current


def jobs(repo, run):
    key = (repo, run['id'], run.get('run_attempt', 1))
    if run.get('status') == 'completed' and key in COMPLETED_JOB_EVIDENCE:
        return COMPLETED_JOB_EVIDENCE[key]
    result = []
    page = 1
    while True:
        batch = api(repo, f'actions/runs/{run["id"]}/attempts/{run.get("run_attempt", 1)}/jobs?per_page=100&page={page}')['jobs']
        result.extend(batch)
        if len(batch) < 100:
            if run.get('status') == 'completed' and result and all(j.get('status') == 'completed' for j in result):
                COMPLETED_JOB_EVIDENCE[key] = result
            return result
        page += 1


def pickup_value_failure(run, audit):
    """Only describe an isolated FAFL valuation failure from this exact attempt."""
    if (not isinstance(audit, dict) or run.get('path') != '.github/workflows/guardian.yml'
            or audit.get('id') != f"{run['id']}-{run.get('run_attempt', 1)}-monitor"
            or audit.get('dryRun') is not False or audit.get('runMode') != 'monitor'
            or audit.get('error') or not audit.get('completedAt')):
        return False
    roster = audit.get('rosterManagement')
    results = audit.get('results')
    return (isinstance(roster, dict) and roster.get('status') == 'error'
            and str(roster.get('message')).startswith('FAFL pickup values unavailable (HTTP ')
            and isinstance(results, list) and len(results) == 2
            and all(isinstance(r, dict) and r.get('status') in ('ok','idle','changed') for r in results)
            and {r.get('key') for r in results} == {'ADL','FAFL'})


def delivered_guardian_roster_warning(repo, run, job_list):
    """Reclassify only a roster-only check with exact-run, delivered evidence."""
    if (repo != GUARDIAN or PurePosixPath(run.get('path', '')).name != 'guardian.yml'
            or run.get('conclusion') != 'failure'):
        return False
    failed = [(j.get('name'), s.get('name')) for j in job_list for s in j.get('steps', [])
              if s.get('conclusion') in BAD]
    if failed != [('guardian', 'Run npm run check')]:
        return False
    if any(j.get('name') != 'guardian' and j.get('conclusion') != 'success' for j in job_list):
        return False
    audit_id = f'{run["id"]}-{run.get("run_attempt", 1)}-monitor'
    try:
        def read(path):
            value = api(repo, 'contents/' + path + '?ref=main')
            return json.loads(base64.b64decode(value['content']))
        audit = read(f'data/audits/{audit_id}.json')
        notices = read(f'data/notifications/{audit_id}.json')
        if (audit.get('id') != audit_id or audit.get('dryRun') is not False
                or audit.get('runMode') != 'monitor' or not audit.get('completedAt')
                or audit.get('error') or audit.get('rosterManagement', {}).get('status') == 'error'):
            return False
        results = audit.get('results', [])
        if {r.get('key') for r in results} != {'ADL', 'FAFL'} or len(results) != 2:
            return False
        warnings = 0
        legacy = 'No fully legal lineup can be formed from eligible, unlocked players'
        for result in results:
            if result.get('status') in ('ok', 'idle', 'changed'):
                continue
            typed = result.get('status') == 'warning' and result.get('reason') == 'roster_needs_attention'
            old = result.get('status') == 'error' and result.get('message') == legacy
            if not (typed or old):
                return False
            snapshots = [s for s in audit.get('snapshots', []) if s.get('league') == result['key'] and s.get('players')]
            if not snapshots:
                return False
            players = snapshots[-1]['players']
            # Old generic optimizer exceptions need corroborating roster evidence.
            # This conservative historical rule handles the confirmed FAFL case.
            if old:
                usable = [p for p in players if (p.get('starter') and p.get('gameLocked')) or
                          (p.get('rosterStatus') == 'ROSTER' and p.get('unavailable') is False and p.get('gameLocked') is False)]
                defense = [p for p in usable if p.get('position') in ('DT', 'DE', 'LB', 'CB', 'S')]
                if result['key'] != 'FAFL' or len(defense) >= 12:
                    return False
            if not any(n.get('status') == 'sent' and n.get('sentAt')
                       and str(n.get('id', '')).startswith(audit_id + ':')
                       and n.get('subject') in (f'[{result["key"]} Bears] Lineup guardian needs attention',
                                                f'[{result["key"]} Bears] Roster needs attention')
                       and legacy in n.get('body', '') for n in notices):
                return False
            warnings += 1
        return warnings > 0
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError):
        return False


def failures(run, job_list):
    found = []
    for job in job_list:
        bad_steps = [s['name'] for s in job.get('steps', []) if s.get('conclusion') in BAD]
        if bad_steps:
            found.extend(f'{job["name"]}: {s}' for s in bad_steps)
        elif job.get('conclusion') in BAD:
            found.append(job['name'] + ': ' + job['conclusion'])
    if not found and run.get('conclusion') in BAD:
        found.append('Workflow ended with ' + run['conclusion'] + '; detailed step results are unavailable.')
    if len(found)>1 and PurePosixPath(run.get('path','')).name=='daily_adl_league_maintenance.yml':
        found=[step for step in found if step!='Verify daily maintenance package: Summarize component results'] or found
    return found


def cancelled_without_runner_after_same_day_success(run, job_list, history):
    """Ignore GitHub capacity cancellations after today's watchdog already passed."""
    if run.get('conclusion') != 'cancelled' or not job_list:
        return False
    if PurePosixPath(run.get('path', '').split('@')[0]).name != 'dashboard_watchdog.yml':
        return False
    if any(job.get('runner_id') for job in job_list):
        return False
    et = ZoneInfo('America/New_York')
    run_day = datetime.fromisoformat(run['created_at'].replace('Z', '+00:00')).astimezone(et).date()
    return any(
        candidate.get('workflow_id') == run.get('workflow_id')
        and candidate.get('conclusion') == 'success'
        and datetime.fromisoformat(candidate['created_at'].replace('Z', '+00:00')).astimezone(et).date() == run_day
        for candidate in history
    )


def correction_poll_replacement(repo, run, history, now):
    from weekly_refresh_reliability import fetch_job_log

    leagues = {'TheMathNinja/ADL-GM-Dashboard': '60206', 'TheMathNinja/FAFL-GM-Dashboard': '22686'}
    path = '.github/workflows/poll_score_corrections.yml'
    title = 'Poll Thursday score corrections (production)'
    step = 'Compare MFL player scores and refresh on changes'
    if (repo not in leagues or run.get('path') != path or run.get('display_title') != title
            or run.get('head_branch') != 'main' or run.get('conclusion') != 'cancelled'):
        return None
    eastern = ZoneInfo('America/New_York')
    local = gameday_time(run['created_at']).astimezone(eastern)
    september = local.date().replace(month=9, day=1)
    opener = september + timedelta(days=(-september.weekday()) % 7 + 7)
    week = (local.date() - opener).days // 7 + 1
    if not 1 <= week <= 17:
        return None
    for candidate in history:
        if (candidate.get('workflow_id') != run['workflow_id'] or candidate.get('path') != path
                or candidate.get('display_title') != title or candidate.get('head_branch') != 'main'
                or candidate.get('conclusion') != 'success'
                or gameday_time(candidate['created_at']) <= gameday_time(run['updated_at'])
                or gameday_time(candidate['created_at']).astimezone(eastern).date() != local.date()):
            continue
        try:
            for job in jobs(repo, candidate):
                if (job.get('name') != 'check' or job.get('conclusion') != 'success'
                        or not any(s.get('name') == step and s.get('conclusion') == 'success'
                                   for s in job.get('steps', []))):
                    continue
                for line in fetch_job_log(repo, job['id']).splitlines():
                    timestamp, _, payload = line.lstrip('\ufeff').partition(' ')
                    if not payload.startswith('{"week":'):
                        continue
                    try:
                        logged_at = gameday_time(timestamp)
                        result = json.loads(payload)
                    except ValueError:
                        continue
                    if (result.get('week') == week and str(result.get('league')) == leagues[repo]
                            and result.get('dry_run') is False and result.get('ready') is True
                            and result.get('reason') ==
                            'Final franchise scores, standings, all-play, potential points and player scores agree'
                            and gameday_time(candidate['created_at']) <= gameday_time(result['observed_at'])
                            <= logged_at <= gameday_time(candidate['updated_at'])):
                        return candidate['id']
        except (OSError, RuntimeError, ValueError, KeyError, TypeError):
            continue
    return 'pending' if now - gameday_time(run['updated_at']) < timedelta(minutes=30) else None


def correction_publication(repo, run):
    if PurePosixPath(run.get('path','').split('@')[0]).name != 'poll_score_corrections.yml':return None
    local=datetime.fromisoformat(run['created_at'].replace('Z','+00:00')).astimezone(ZoneInfo('America/New_York'))
    season=local.year-1 if local.month==1 else local.year
    september=local.date().replace(year=season,month=9,day=1)
    first_monday=september+timedelta(days=(-september.weekday())%7+7)
    week=(local.date()-first_monday).days//7+1
    receipt=mail.document(repo,'data/refresh_receipts/corrections.json') or {}
    league='60206' if repo.endswith('/ADL-GM-Dashboard') else '22686'
    if not (receipt.get('season')==season and receipt.get('week')==week and str(receipt.get('league_id'))==league and receipt.get('process')=='corrections' and receipt.get('status')=='success' and receipt.get('bonus_mfl_verified') is True and receipt.get('payouts_verified') is True and receipt.get('completed_at') and receipt.get('run_id')):return None
    publication_jobs=api(repo,f'actions/runs/{receipt["run_id"]}/jobs?per_page=100')['jobs']
    if not any(job.get('name')=='refresh' and job.get('conclusion')=='success' for job in publication_jobs):return None
    return receipt


def later_daily_cycle(repo, run, history):
    child = daily_child(run)
    if repo != COMMISSIONER or not child:
        return None
    candidates = (r for r in history if r.get('workflow_id') == run['workflow_id']
                  and r.get('conclusion') == 'success' and r['created_at'] > run['updated_at']
                  and (other := daily_child(r)) and other[1] == child[1] and other[0] != child[0])
    return max(candidates, key=lambda r: r['created_at'], default=None)


def message(repo, run, impact, failed, later_success, publication=None, later_cycle=None):
    title = re.sub(r'\b[a-f0-9]{40,64}\b', '', run.get('display_title') or run['name']).strip()
    status = 'CANCELLED' if run.get('conclusion') == 'cancelled' else 'FAILED'
    subject = f'[League automation {status}] {repo.split("/")[-1]} — {title}'
    if later_cycle and not later_success:
        subject = f'[League automation history: {run["created_at"][:10]} UTC] {title}'
        impact = 'This earlier daily job did not complete. A later daily cycle passed; that does not confirm the original work or notification was completed.'
    if publication:
        impact=f'Week {publication["week"]} Thursday publication already completed successfully. Only the follow-up freshness check failed; it could not verify whether any newer changes were available.'
    lines = [subject, '', 'Impact: ' + impact]
    if publication:
        lines += ['', 'Verified Thursday publication: ' + mail.local_time(publication['completed_at']),
                  'Publication run: https://github.com/' + repo + '/actions/runs/' + str(publication['run_id'])]
    lines += ['', 'Failed steps:']
    lines += ['- ' + item for item in failed]
    if any(item.endswith(': ' + mail.POSTSEASON_RESULTS_STEP) for item in failed):
        match = re.search(r'\bWeek (\d+)\b', title)
        checks = mail.postseason_result_checks(int(match[1])) if match else []
        affected = ' and '.join(checks) or 'Consolation Game 4 and any fifth-place leg due'
        lines += ['', f'This run did not verify {affected} in MFL after stat corrections. A prerequisite may have stopped the check. '
                  'The Thursday completion email will wait for a verified run.']
    lines += ['', 'Run: ' + run['html_url'], 'Attempt: ' + str(run.get('run_attempt', 1)),
              'Started (UTC): ' + run.get('run_started_at', run['created_at']),
              'Run last updated (UTC): ' + run['updated_at'], '']
    if later_success:
        lines += ['A later run succeeded, but recovery of this failed work could not be verified.',
                  'Later successful run: ' + later_success['html_url']]
    elif later_cycle:
        lines += ['Latest successful production cycle: ' + later_cycle['html_url']]
    elif publication:
        lines += ['No later successful freshness check was found at report time.',
                  'The completed Thursday publication remains recorded; follow-up freshness verification is pending.']
    else:
        lines += ['No later successful run of this workflow was found at report time.',
                  'A later retry may recover it; this email does not claim recovery.']
    action = ('Check whether the earlier cycle left anything outstanding. A later cycle passed.'
              if later_cycle and not later_success else
              'Review the failed steps. The reporter has not verified that this work completed.')
    lines += ['', 'Your action: ' + action,
              'This alert does not wait for the other league or for successful publication.',
              'Sent only to ' + OWNER + '.']
    return subject, '\n'.join(lines)


def incident_key(repo, run):
    """Stable identity for repeated dispatches of the same production incident."""
    if repo == GUARDIAN and PurePosixPath(run.get('path', '')).name == 'sync_chi_team_tools.yml':
        return f'{repo}:{run.get("workflow_id")}:Sync private CHI Team Tools trades'
    if (repo == DAILY_REPO and run.get('path') == GM_DASHBOARD_DEPLOY_PATH
            and run.get('display_title') in GM_DASHBOARD_DEPLOY_STEPS):
        return f'{repo}:{run.get("workflow_id")}:{run.get("head_branch", "")}:{run["display_title"]}'
    if run.get('_account_report'):
        return f'{repo}:{run.get("workflow_id")}:account-check:{run.get("head_branch", "")}'
    return f'{repo}:{run.get("workflow_id")}:{run.get("display_title") or run.get("name", "")}'




def save(state):
    mail.save_state(state, path=STATE_PATH)


INVESTIGATION_PATH = '.github/workflows/private-investigation.yml'
DOWNLOAD_OUTAGE = 'investigation-download-transient'


def offline_download_outage(log):
    # A prior retry warning alone cannot identify the terminal failure.
    lines = [re.split(r'\d{4}-\d\d-\d\dT[\d:.]+Z\s+', line, maxsplit=1)[-1].strip()
             for line in log.splitlines() if line.strip()]
    return (len(lines) >= 2 and lines[-1] == '##[error]Process completed with exit code 22.'
            and lines[-2].startswith('curl: ')
            and all(re.fullmatch(r'curl: \(22\) The requested URL returned error: 50[234]', line)
                    for line in lines if line.startswith('curl: '))
            and not any('FAILED' in line or 'Traceback' in line for line in lines))


def failure_evidence(repo,run,job_list):
    codes, diagnoses = {}, {}
    for job in job_list:
        if job.get('conclusion') not in BAD or not job.get('id'):continue
        # Run/job IDs identify attempts, not causes. Unknown causes retain the
        # component outage; a newly failed step remains separately reportable.
        errors=[]
        try:
            cmd=['gh','run','view',str(run['id']),'--repo',repo,'--job',str(job['id']),
                 '--attempt',str(run.get('run_attempt', 1)),'--log-failed']
            env = dict(os.environ)
            if repo == GUARDIAN:
                env['GH_TOKEN'] = os.environ.get('PRIVATE_REPORT_TOKEN','')
            log=subprocess.run(cmd,capture_output=True,text=True,timeout=25,encoding='utf8',errors='replace',check=True,env=env).stdout
            if repo == GUARDIAN and job['name'] == acquisition_job(run) and missing_matchup_only(log):
                codes[job['name']] = 'postseason-matchup-missing'
                diagnoses[job['name']] = 'postseason-matchup-missing'
                continue
            if (repo == COMMISSIONER and run.get('path') == WATCH_PATH and job['name'] == 'check'
                    and 'in read_complete_lineups' in log and '"mode":' not in log
                    and re.search(r'mfl_budget\.CoordinationError: (?:MFL requires HTTPS|MFL (?:coordinator unavailable|permit deadline exceeded); request withheld)\s*$', log, re.M)):
                codes['check'] = diagnoses['check'] = 'inactivity-source-read'
                continue
            for line in log.splitlines():
                line=re.split(r'\d{4}-\d\d-\d\dT[\d:.]+Z\s+',line,maxsplit=1)[-1].strip()
                if not re.match(r'^(?:##\[error\]|HTTP 403: API rate limit exceeded for installation\b|(?:[\w.]*Error|collect_live_bonus\.MFLReadExhausted|fatal|error):)',line,re.I):continue
                if 'process completed with exit code' in line.lower():continue
                line=re.sub(r'actions/runs/\d+|\b[0-9a-f]{32,64}\b','<revision>',line)
                errors.append(line)
            if (not errors and repo == GUARDIAN and run.get('path') == INVESTIGATION_PATH
                    and job['name'] == 'investigate' and offline_download_outage(log)):
                codes['investigate'] = DOWNLOAD_OUTAGE
                diagnoses['investigate'] = 'unclassified'  # Digest only, never authorize replay.
                continue
        except (OSError,subprocess.SubprocessError):pass
        codes[job['name']] = fingerprint(errors)
        diagnoses[job['name']] = diagnose(errors)[0]
    return codes, diagnoses


def request_read_only_replay(repo, run_id):
    token = os.environ.get('PRIVATE_REPORT_TOKEN')
    if not token:
        return 'rejected'
    try:
        reply = subprocess.run(['gh', 'api', '--method', 'POST', f'repos/{repo}/actions/runs/{run_id}/rerun-failed-jobs'],
                               env={**os.environ, 'GH_TOKEN': token}, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return 'uncertain'
    if not reply.returncode:
        return 'requested'
    return 'rejected' if re.search(r'\(HTTP (?:401|403|404|422)\)', reply.stderr) else 'uncertain'


def request_fafl_rebuild():
    token = os.environ.get('PRIVATE_REPORT_TOKEN')
    if not token:
        return 'rejected', None
    url = f'https://api.github.com/repos/{fafl_repair.REPO}/actions/workflows/{fafl_repair.WORKFLOW}/dispatches'
    request = urllib.request.Request(url, method='POST',
                                     data=json.dumps({'ref':'main','return_run_details':True}).encode(),
                                     headers={'Authorization':'Bearer ' + token, 'Content-Type':'application/json',
                                              'Accept':'application/vnd.github+json',
                                              'X-GitHub-Api-Version':'2026-03-10', 'User-Agent':'League-incident-reporter'})
    try:
        with urllib.request.urlopen(request, timeout=20) as reply:
            details = json.load(reply)
        run_id = details.get('workflow_run_id')
        return ('requested', run_id) if type(run_id) is int else ('uncertain', None)
    except urllib.error.HTTPError as error:
        return ('rejected' if error.code in (401,403,404,422) else 'uncertain'), None
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        return 'uncertain', None

def recurring_failure_context(state, repo, run, failed, codes):
    """Mention only an exact prior step and known cause within the same incident family."""
    identity = notification_episode(incident_key(repo, run), run['created_at'])
    actionable = {step for step in failed if re.fullmatch(r'[a-f0-9]{64}', codes.get(step.partition(': ')[0]) or '')}
    dates = set()
    for entry in state['sent'].values():
        at, previous_identity = entry.get('failed_at'), entry.get('incident_key')
        if not isinstance(previous_identity, str) or not isinstance(at, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T.*Z', at):
            continue
        if at >= run['created_at'] or notification_episode(previous_identity, at) != identity:
            continue
        prior = entry.get('observed_cause_codes') or entry.get('cause_codes') or {}
        if any(prior.get(step.partition(': ')[0]) == codes.get(step.partition(': ')[0])
               for step in actionable.intersection(entry.get('failed_steps') or [])):
            dates.add(at[:10])
    if not dates:
        return ''
    return ('\n\nRecurring failure: the same failed step and error fingerprint appeared '
            f'in a previous incident (most recently {max(dates)} UTC). Investigate that cause before replaying this run.')


def incident_scope(repo,run):
    local = datetime.fromisoformat(run['created_at'].replace('Z','+00:00')).astimezone(ZoneInfo('America/New_York'))
    filename = PurePosixPath(run.get('path','')).name
    day = local.date()
    if filename == 'poll_preliminary_scores.yml' and local.weekday() == 1:
        day -= timedelta(days=1)
    return incident_key(repo,run)+':'+str(day)

LIVE_INPUT_STEP = 'Verify credentials, league ownership, and live MFL inputs'


def missing_matchup_only(log):
    # Classify only a read-only absence. Never use log data as proof of recovery.
    messages = re.findall(r'"message": "([^"\n]*)"', log)
    errors = log.count('"status": "error"')
    return (errors in (1, 2) and log.count('"failureClass": "read_only_check"') == errors
            and len(messages) == 2 and sum(bool(re.fullmatch(
                r'Franchise \d{4} is absent from weekly results|Postseason schedule pending for Week 1[3-7]', msg))
                for msg in messages) == errors)


def monitor_after_rollover(run, history, now):
    # Never infer a complete preflight or valuation pass from lineup coverage.
    end = gameday_time(run['updated_at'])
    if end.weekday() != 1 or end.hour >= 10:
        return None
    for later in history:
        if (later.get('path') != '.github/workflows/guardian.yml' or later.get('head_branch') != 'main'
                or later.get('conclusion') != 'success' or not guardian_operational_run(later)
                or not run['updated_at'] < later['created_at'] or gameday_time(later['updated_at']) > now):
            continue
        try:
            ident = f"{int(later['id'])}-{int(later.get('run_attempt',1))}-monitor"
            item = api(GUARDIAN, f'contents/data/audits/{ident}.json?ref=main')
            audit = json.loads(base64.b64decode(item['content']))
            if (audit['id'] != ident or audit['dryRun'] is not False or audit['runMode'] != 'monitor'
                    or audit.get('error') or not end < gameday_time(audit['startedAt']) <=
                    gameday_time(audit['completedAt']) <= min(now, end + timedelta(hours=6))):
                continue
            valid = {(r['key'], r['week']) for r in audit['results']
                     if r['status'] in ('idle','ok','changed') and 13 <= r['week'] <= 17
                     and any(s['league']==r['key'] and s['week']==r['week'] and s['players']
                             and end < gameday_time(s['capturedAt']) <= gameday_time(audit['completedAt'])
                             for s in audit['snapshots'])}
            if len(audit['results']) == 2 and {k for k,w in valid} == {'ADL','FAFL'} and len({w for k,w in valid}) == 1:
                return later
        except (OSError, RuntimeError, ValueError, KeyError, TypeError):
            continue
    return None


ACQUISITION_STEP = 'Verify projection-based acquisition values without acquiring players'
ACQUISITION_JOBS = {'preflight.yml': 'preflight', 'league-audit.yml': 'guardian-audit / preflight'}
# Only the exact, week-specific stale-publication error can cross workflow boundaries.
STALE_VALUES = {fingerprint([f'Error: FAFL Week {week}: no acquisition values matching the requested weekly projections after retry. Check private forecast publication; do not use stale values.'])
                for week in range(1, 19)}


def receipt_owner(request, state, run, failed, codes):
    if (not request or run.get('path') != '.github/workflows/cloud-values.yml'
            or run.get('event') != 'workflow_dispatch' or run.get('head_branch') != 'main'
            or failed != ['sync: Check both league receipts']):
        return False
    week = request['week'] + 1
    code = fingerprint([f'RuntimeError: CHI Week {week}: forecast still active after receipt recheck'])
    if codes.get('sync') != code:
        return False
    return forecast_owns_values(request, state, run, code, receipt=True)


def forecast_owns_values(request, state, run, code, receipt=False):
    if not request or request.get('status') not in ('pending','attention','verified'):
        return False
    week = request['week'] + 1
    expected = fingerprint([f'Error: FAFL Week {week}: no acquisition values matching the requested weekly projections after retry. Check private forecast publication; do not use stale values.'])
    rollover = fingerprint([f'Error: Guardian Week {week}: previous projection week still published after retry.'])
    missing_hash = fingerprint([f'Error: Guardian Week {week}: completed weekly projection hash unavailable after retry; acquisition values remain blocked.'])
    if (not receipt and code not in (expected, rollover, missing_hash)) or request.get('payload',{}).get('season') != int(run['created_at'][:4]):
        return False
    if request['status'] == 'verified':
        if (request.get('guardianValuesWeek') == week and request.get('reason') == 'verified_forecast_and_values'
                and request.get('verifiedAt') and run.get('updated_at')
                and gameday_time(run['updated_at']) < gameday_time(request['verifiedAt']) <= datetime.now(timezone.utc)):
            return 'verified'
        return False
    if 'chi-forecast:' + request['episode'] in state['sent']:
        return 'reported'
    if request['status'] == 'pending':
        now = datetime.now(timezone.utc)
        deadline = gameday_time(request['deadlineAt'])
        if now < deadline:
            return 'pending'
        claim, checked = request.get('pollClaimedAt'), request.get('lastCheckedAt')
        # Only the monitor's outstanding final read can extend this window.
        if (claim and (not checked or gameday_time(checked) < deadline)
                and deadline <= gameday_time(claim) <= now < gameday_time(claim) + timedelta(minutes=10)):
            return 'pending'
    return False


def acquisition_job(run):
    if run.get('head_branch') != 'main':
        return None
    filename = PurePosixPath(run.get('path', '')).name
    if filename == 'league-audit.yml' and private_audit_kind(run) != 'guardian':
        return None
    return ACQUISITION_JOBS.get(filename)


def acquisition_passed(history, start, end):
    for candidate in history:
        job = acquisition_job(candidate)
        if (not job or candidate.get('event') not in ('schedule', 'workflow_dispatch', 'push')
                or candidate.get('conclusion') != 'success' or not start < candidate['created_at']
                or not candidate['updated_at'] < end):
            continue
        completed = jobs(GUARDIAN, candidate)
        if any(j['name'] == job and j.get('conclusion') == 'success' and
               any(step['name'] == ACQUISITION_STEP and step.get('conclusion') == 'success'
                   for step in j.get('steps', [])) for j in completed):
            return candidate
    return None


def unreported_steps(state, repo, run, history, failed, codes=None):
    scope = incident_scope(repo,run)
    episode = notification_episode(incident_key(repo, run), run['created_at'])
    seen = set()
    job = acquisition_job(run) if repo == GUARDIAN else None
    code = (codes or {}).get(job)
    if job and code in STALE_VALUES and job + ': ' + ACQUISITION_STEP in failed:
        for key, previous in state['sent'].items():
            if not key.startswith(GUARDIAN + ':') or previous.get('resolved_at'):
                continue
            if not any(previous.get('cause_codes', {}).get(name) == code and
                       name + ': ' + ACQUISITION_STEP in previous.get('failed_steps', [])
                       for name in ACQUISITION_JOBS.values()):
                continue
            start = previous.get('failed_at', '')
            if start[:4] != run['updated_at'][:4]:
                continue
            if acquisition_passed(history, start, run['updated_at']):
                continue
            previous['last_seen_at'] = max(previous.get('last_seen_at', start), run['updated_at'])
            seen.add(job + ': ' + ACQUISITION_STEP)
            break
        # A verified intervening publication in either audit reopens the incident.
        failed = [line for line in failed if line not in seen]
        if not failed or not seen:
            return scope, failed
    for entry in state['sent'].values():
        identity = entry.get('incident_key') or re.sub(r':\d{4}-\d\d-\d\d$', '', entry.get('scope',''))
        if notification_episode(identity, entry.get('failed_at','')) != episode:
            continue
        if entry.get('resolved_at') and entry['resolved_at'] < run['updated_at']:
            continue
        if entry_recovered(repo, run, entry, history):
            continue
        observed = entry.setdefault('observed_cause_codes', dict(entry.get('cause_codes', {})))
        for step in entry.get('failed_steps', []):
            name = step.split(': ', 1)[0]
            old, new = observed.get(name), (codes or {}).get(name)
            unknown = lambda value: not value or value.startswith('unclassified')
            if not codes or unknown(old) or unknown(new) or old == new:
                seen.add(step)
                # Enrich an unknown incident, without editing the original email
                # evidence. A later *different* known cause can then alert.
                if unknown(old) and not unknown(new):
                    observed[name] = new
        if any(step in seen for step in failed):
            entry['last_seen_at'] = run['updated_at']
            entry['latest_run_url'] = run.get('html_url')
    return scope,[step for step in failed if step not in seen]


def notification_episode(identity, timestamp):
    """Deduplicate an outage across retries/midnight, but not across seasons."""
    identity = re.sub(r'\b[a-f0-9]{40,64}\b', '<input>', identity)
    identity = re.sub(r'Daily maintenance \d+ - ', 'Daily maintenance - ', identity)
    identity = re.sub(r'(Private league audit - (?:guardian|contracts)) - source .+', r'\1', identity)
    identity = re.sub(r'(Chicago Bears (?:Lineup Guardian|Initial Lineup Safety Net)) - .+', r'\1', identity)
    identity = re.sub(r'(Sync private CHI Team Tools trades) - request [-a-zA-Z0-9]+', r'\1', identity)
    return identity + ':' + str(timestamp)[:4]


def pending_delivery_steps(state, key, repo, run, history, failed, codes):
    """An unresolved SMTP claim belongs to the incident, not just its run ID."""
    pending = {}
    for other, entry in state.get('delivery_incidents', {}).items():
        if other == key or other in state['sent']:
            continue
        status = state.get('delivery_receipts', {}).get('failure:' + other, {}).get('status')
        if status in ('sending', 'uncertain', 'partial', 'accepted'):
            pending[other] = entry
    return unreported_steps({'sent': pending}, repo, run, history, failed, codes)[1]


def entry_recovered(repo, run, entry, history):
    """A green title alone cannot reopen an already-notified outage."""
    expected = {}
    startup = False
    for step in entry.get('failed_steps', []):
        name, separator, action = step.partition(': ')
        if not separator:
            startup = True
            continue
        expected.setdefault(name, set()).add(action)
    for name in entry.get('affected_jobs', {}):
        expected.setdefault(name, set())
    for candidate in history:
        if run.get('_account_report'):
            candidate = dict(candidate, _account_report=True)
        if (candidate.get('workflow_id') != run.get('workflow_id')
                or candidate.get('conclusion') != 'success'
                or candidate.get('status', 'completed') != 'completed'
                or candidate.get('head_branch', 'main') != (run.get('head_branch') if run.get('_account_report') else 'main')
                or not entry.get('failed_at','') < candidate.get('updated_at','') < run['updated_at']
                or notification_episode(incident_key(repo,candidate),candidate.get('created_at','')) !=
                   notification_episode(incident_key(repo,run),run['created_at'])):
            continue
        try:
            completed = jobs(repo, candidate)
            passed = {j['name']: j for j in completed if j.get('conclusion') == 'success'}
        except (OSError, RuntimeError, ValueError, KeyError):
            continue
        if unverified_forecast_queue(repo, candidate, completed):
            continue
        if not live_watch_refresh_passed(repo, run, candidate, completed):
            continue
        if not guardian_live_recovery(repo, run, candidate, completed):
            continue
        full_recovery = (completed and len(passed) == len(completed) and all(
            any(s.get('conclusion') == 'success' and s['name'] not in {'Set up job','Complete job'}
                for s in j.get('steps', [])) for j in completed))
        if ((startup and full_recovery) or (not startup and expected and all(name in passed and required <= {
                s['name'] for s in passed[name].get('steps', []) if s.get('conclusion') == 'success'
                } for name, required in expected.items()))):
            entry['resolved_at'] = candidate['updated_at']
            entry['recovery_url'] = candidate.get('html_url')
            return True
    return False


def recovered_watchdog(repo, run, later):
    if (repo != COMMISSIONER or PurePosixPath(run.get('path', '')).name != 'dashboard_watchdog.yml'
            or not later or later.get('status') != 'completed' or later.get('conclusion') != 'success'
            or later.get('head_branch') != 'main' or later.get('workflow_id') != run.get('workflow_id')
            or later.get('updated_at', '') <= run.get('updated_at', '')
            or incident_scope(repo, later) != incident_scope(repo, run)):
        return False
    required = {"Check today's maintenance result and alert ownership", "Verify SalAdjCurator checked in recently"}
    successful = {step['name'] for job in jobs(repo, later) if job.get('conclusion') == 'success'
                  for step in job.get('steps', []) if step.get('conclusion') == 'success'}
    return required <= successful


def recovered_inactivity_startup(repo, run, job_list, later):
    """A verified live check supersedes a same-day check that never started."""
    if (repo != COMMISSIONER or job_list or run.get('conclusion') not in BAD
            or PurePosixPath(run.get('path', '')).name != 'fafl-inactivity-watch.yml'
            or not later or later.get('status') != 'completed'
            or later.get('conclusion') != 'success' or not production(later)
            or later.get('created_at', '') <= run.get('updated_at', '')
            or incident_scope(repo, later) != incident_scope(repo, run)):
        return False
    required = {'Test inactivity policy and source parsing',
                'Check FAFL inactivity and deliver scoped notifications'}
    successful = {step['name'] for job in jobs(repo, later) if job.get('conclusion') == 'success'
                  for step in job.get('steps', []) if step.get('conclusion') == 'success'}
    return required <= successful


def recovery_scope(repo, run):
    if production_push_preflight(repo, run):
        return f'{repo}:{run.get("workflow_id")}:push-preflight'
    if weekly_preliminary_run(repo, run):
        local = gameday_time(run['created_at']).astimezone(ZoneInfo('America/New_York'))
        season = local.year - (local.month == 1)
        return f'{incident_key(repo, run)}:{season}'
    if repo == GUARDIAN and PurePosixPath(run.get('path', '')).name == 'sync_chi_team_tools.yml':
        return incident_key(repo, run) + ':' + run['created_at'][:4]
    if run.get('_account_report'):
        return incident_key(repo, run) + ':' + run['created_at'][:4]
    scope = incident_scope(repo, run)
    if repo == GUARDIAN and guardian_operational_run(run):
        # Dispatch nonces identify attempts, not distinct protection services.
        scope = f'{repo}:{run.get("workflow_id")}:guardian-worker:{PurePosixPath(run["path"]).name}:' + scope.rsplit(':', 1)[1]
    if repo == GUARDIAN and PurePosixPath(run.get('path', '')).name == 'league-audit.yml':
        kind = private_audit_kind(run)
        if kind:
            # Parent IDs identify dispatches, not the readiness service. Exact
            # successful job/step evidence is still required by verified_recovery.
            scope = f'{repo}:{run.get("workflow_id")}:readiness-audit:{kind}:' + run['created_at'][:4]
    return scope


def repair_disposition(repo, run, history, now):
    """Wait for bounded, equivalent retry work; never replay an unknown writer."""
    ended = datetime.fromisoformat(run['updated_at'].replace('Z', '+00:00'))
    result = 'no_safe_retry'
    for candidate in history:
        same_run = candidate.get('id') == run.get('id')
        if not same_run and run.get('_account_report'):
            continue  # The inputs of a generic account dispatch are unknown.
        if candidate.get('path') != run.get('path') or recovery_scope(repo, candidate) != recovery_scope(repo, run):
            continue
        if same_run:
            if candidate.get('run_attempt', 1) <= run.get('run_attempt', 1):
                continue
        elif candidate.get('created_at', '') <= run['updated_at'] or not production(candidate):
            continue
        if candidate.get('status') != 'completed':
            if now - ended < timedelta(minutes=30):
                return 'pending'
            if result == 'no_safe_retry':
                result = 'retry_deadline'
        else:
            result = 'retry_unverified'
    return result


def guardian_operational_run(run):
    filename = PurePosixPath(run.get('path', '')).name
    title = {'guardian.yml': 'Chicago Bears Lineup Guardian',
             'initial-lineup.yml': 'Chicago Bears Initial Lineup Safety Net'}.get(filename)
    if not title:
        return False
    return bool(re.fullmatch(re.escape(title) + r'(?: - (?:public-backup-\d+|gas-\d{8}-\d{6}-[a-z-]+))?',
                             run.get('display_title') or ''))


def live_watch_refresh_passed(repo, run, candidate, completed):
    """Outside the watch window the setup steps can pass without collecting scores."""
    if repo not in (DAILY_REPO, FAFL_REPO) or run.get('path') != '.github/workflows/live_bonus_watch.yml':
        return True
    return candidate.get('path') == run['path'] and any(
        job.get('name') == 'watch' and job.get('conclusion') == 'success'
        and any(step.get('name') == 'Refresh public MFL live scores' and step.get('conclusion') == 'success'
                for step in job.get('steps', []))
        for job in completed)


def guardian_live_recovery(repo, run, candidate, completed):
    if repo != GUARDIAN or not guardian_operational_run(run):
        return True
    if not guardian_operational_run(candidate):
        return False
    required = {'Run npm run check', 'Send private Guardian notifications', 'Preserve notification delivery receipts'}
    return any(job.get('conclusion') == 'success' and required <= {
        step['name'] for step in job.get('steps', []) if step.get('conclusion') == 'success'} for job in completed)


def reconcile_delivered_failure(repo, run, history, entry):
    """Close an already-delivered outage only from verified recovery evidence."""
    if entry.get('resolved_at') or run.get('conclusion') not in BAD:
        return False
    candidates = [later for later in history if later.get('status') == 'completed'
                  and later.get('conclusion') == 'success'
                  and later.get('updated_at', '') > run['updated_at']
                  and recovery_scope(repo, later) == recovery_scope(repo, run)]
    if not candidates:
        return False
    try:
        recovery = verified_recovery(repo, run, jobs(repo, run), candidates)
    except (OSError, RuntimeError, ValueError, KeyError):
        return False  # Leave the delivered incident unresolved when evidence is unavailable.
    if not recovery:
        return False
    entry.update(resolved_at=recovery['updated_at'], recovery_url=recovery['html_url'])
    return recovery


def weekly_preliminary_run(repo, run):
    workers = {DAILY_REPO: ('refresh_extension_calculator.yml', 'Preliminary ADL'),
               FAFL_REPO: ('refresh.yml', 'Official FAFL')}
    if run.get('_account_report') or repo not in workers:
        return False
    path, name = workers[repo]
    return (run.get('path') == '.github/workflows/' + path
            and re.fullmatch(name + r' weekly update \u00b7 Week (?:[1-9]|1[0-7]) \u00b7 [a-f0-9]{64}',
                             run.get('display_title') or '') is not None)


def preliminary_deadline_owns_run(repo, run):
    if repo not in (DAILY_REPO, FAFL_REPO) or run.get('head_branch') != 'main':
        return False
    local = gameday_time(run['created_at']).astimezone(GAMEDAY_EASTERN)
    day = local.date()
    if local.weekday() == 0 and (local.hour, local.minute) >= (23, 15):
        day += timedelta(days=1)
    if day.weekday() != 1:
        return False
    if (run.get('path') == '.github/workflows/poll_preliminary_scores.yml'
            and run.get('display_title') == 'Poll preliminary score readiness (production)'):
        return True
    title = run.get('display_title') or ''
    worker, name = ('refresh_extension_calculator.yml', 'Preliminary ADL') if repo == DAILY_REPO else ('refresh.yml', 'Official FAFL')
    if (run.get('path') != '.github/workflows/' + worker or
            not re.fullmatch(name + r' weekly update \u00b7 Week (?:[1-9]|1[0-7])(?: \u00b7 [a-f0-9]{64})?', title)):
        return False
    sept = day.replace(year=day.year - (day.month == 1), month=9, day=1)
    week = (day - (sept + timedelta(days=(-sept.weekday()) % 7 + 7))).days // 7 + 1
    return re.search(r'Week (\d+)', run['display_title'])[1] == str(week)


def weekly_preliminary_recovered(repo, original, completed):
    """A signed-off preliminary refresh replaces branch skips, not actual errors."""
    successful = {job['name']: job for job in completed if job.get('conclusion') == 'success'}
    def passed(name):
        return {s['name'] for s in successful.get(name, {}).get('steps', [])
                if s.get('conclusion') == 'success'}
    required = {
        'Test generated Playoff Picture in Chromium',
        'Verify published Playoff Picture in Chromium',
        'Require a verified Payouts publication for every refresh',
        'Confirm weekly publication and record processed scores',
    }
    if repo == DAILY_REPO:
        required.update({'Validate the shared MFL snapshot', 'Publish updated reports on GitHub Pages',
                         'Require official cap snapshot for preliminary weekly publication'})
    else:
        required.add('Save published snapshots')
        if not any(name.startswith('Run actions/deploy-pages@') for name in passed('refresh')):
            return False
    if (not required <= passed('refresh')
            or 'Dispatch shared completion verifier' not in passed('Request weekly completion email')):
        return False
    for job in original:
        name = job['name']
        status = job.get('conclusion')
        if status == 'skipped' and name == 'Roll Live Bonus Game Watch to the upcoming week':
            continue  # Only the correction workflow branch rolls the watch forward.
        if status in BAD | {'skipped'}:
            if not passed(name) or not {s['name'] for s in job.get('steps', [])
                                       if s.get('conclusion') in BAD} <= passed(name):
                return False
    return True


def production_push_preflight(repo, run):
    return (repo == COMMISSIONER and run.get('path') == '.github/workflows/automation-preflight.yml'
            and run.get('head_branch') == 'main' and run.get('event') == 'push')


def push_preflight_recovered(repo, run, later, original, completed):
    if not production_push_preflight(repo, later):
        return False
    first, second = run.get('head_sha') or '', later.get('head_sha') or ''
    if not all(re.fullmatch('[a-f0-9]{40}', s) for s in (first, second)):
        return False
    required = dict(PRIVATE_PARENT_STEPS.values())
    if any(j['name'] not in required and not (j['name'] == 'preflight' and j.get('conclusion') == 'skipped')
           and j.get('conclusion') in BAD | {'skipped'} for j in original):
        return False
    verified = {j['name'] for j in completed if j.get('conclusion') == 'success'
                and any(s.get('name') == required.get(j['name']) and s.get('conclusion') == 'success'
                        for s in j.get('steps', []))}
    if not required.keys() <= verified:
        return False
    if first == second:
        return True
    try:
        comparison = api(repo, 'compare/' + first + '...' + second)
        return comparison.get('status') == 'ahead' and comparison.get('behind_by') == 0
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError):
        return False


# Add only after reviewing the diagnosed cause, deployed fix and passing check.
# Key: (repository, verified run ID, verified attempt). Value: exact head SHA,
# frozenset of failed 'run:attempt' keys, and a plain-language fix summary.
# A later success, commit message or run title is not evidence of a root-cause fix.
REVIEWED_ROOT_CAUSE_FIXES = {
    # The event SHA predates the fix. The production log records the rebuild
    # switching to the fix commit, regenerating, and publishing successfully.
    (FAFL_REPO, 45553536609, 1): (
        'ceb56c43aa365f48cae56054fed8aa3eafe708c5',
        '5a016b6efdd86410090908f3936187098bdda935',
        frozenset({'45552785478:1', '45553213870:1'}),
        'Regenerate from the latest main when generated pages overlap newer changes; never force-push stale output.',
    ),
}


def office_recovery_pending(repo, run, job_list, now):
    # The backstop starts after this reporter finishes. Leave the incident
    # open for the next receipt check, never infer success from dispatch.
    return (repo == COMMISSIONER and run.get('event') == 'schedule'
            and run.get('head_branch') == 'main' and run.get('conclusion') == 'failure'
            and run.get('path') == '.github/workflows/league-office-mfl-renewal.yml'
            and run.get('display_title') == 'Renew hosted ADL session'
            and any(j.get('name') == 'verify' and any(
                s.get('name') == 'Allow one clean cookie recovery' and s.get('conclusion') == 'success'
                for s in j.get('steps', [])) for j in job_list)
            and timedelta(0) <= now - gameday_time(run['updated_at']) < timedelta(minutes=30))


def unstarted_office_backstop(repo, run, job_list):
    return (repo == COMMISSIONER and not job_list and run.get('conclusion') == 'cancelled'
            and run.get('event') == 'workflow_run' and run.get('head_branch') == 'main'
            and run.get('path') == '.github/workflows/league-office-mfl-renewal.yml'
            and run.get('display_title') == 'Renew hosted ADL session')


def remember_recovery(state, repo, run, recovery, failed_steps, job_list=()):
    """Group retry attempts under the exact verified replacement; never backfill mail."""
    if repo == GUARDIAN and run.get('path') == '.github/workflows/cloud-values.yml':
        return  # Verified acquisition recovery is silent.
    if unstarted_office_backstop(repo, run, job_list) or gm_dashboard_unstarted(repo, run, job_list):
        return  # A replaced pre-start cancellation never merits a recovery email.
    since = state.get('recovery_notices_since')
    if not since or not isinstance(recovery.get('id'), int) or not failed_steps:
        return
    pages = run.get('path') == 'dynamic/pages/pages-build-deployment'
    if pages and run.get('conclusion') == 'cancelled':
        actual_errors = BAD - {'cancelled'}
        if not any(job.get('conclusion') in actual_errors or any(
                step.get('conclusion') in actual_errors for step in job.get('steps', []))
                for job in job_list):
            return  # A verified replacement for a cancellation is not a repair.
    try:
        if gameday_time(run['updated_at']) < gameday_time(since):
            return
    except (ValueError, TypeError, AttributeError):
        return
    notices = state.setdefault('recovery_notices', {})
    key = f'recovery:{repo}:{recovery["id"]}:{recovery.get("run_attempt", 1)}'
    notice = notices.setdefault(key, {
        'repository': repo, 'title': ' '.join((run.get('display_title') or run.get('name') or 'Workflow').split()),
        'recovery_url': f'https://github.com/{repo}/actions/runs/{recovery["id"]}',
        'verified_at': recovery['updated_at'], 'failures': {},
    })
    notice.update(verified_run_id=recovery['id'], verified_attempt=recovery.get('run_attempt', 1),
                  verified_head_sha=recovery.get('head_sha'))
    if pages:
        notice['pages_actionable_failure'] = True
    if (repo == FAFL_REPO and run.get('path') == '.github/workflows/rebuild_bonus_games.yml'
            and 'rebuild: Save generated module' in failed_steps):
        notice['investigation'] = 'fafl-generated-save'
    elif repo in REPOS and job_list:
        codes, diagnoses = failure_evidence(repo, run, job_list)
        for job_name, code in sorted(diagnoses.items()):
            if code in {'validation-regression', 'generated-output-conflict'}:
                workflow = run.get('workflow_id') or PurePosixPath(run.get('path', '')).name
                notice['investigation'] = f'{workflow}:{code}:{codes[job_name]}'
                notice['diagnosis'] = code
                break
    notice['failures'][f'{run["id"]}:{run.get("run_attempt", 1)}'] = list(dict.fromkeys(failed_steps))


def reviewed_root_cause_fix(notice):
    key = (notice['repository'], notice.get('verified_run_id'), notice.get('verified_attempt'))
    fix = REVIEWED_ROOT_CAUSE_FIXES.get(key)
    if not fix:
        return None
    event_sha, fix_sha, attempts, summary = fix
    if (re.fullmatch(r'[a-f0-9]{40}', event_sha) and event_sha == notice.get('verified_head_sha')
            and re.fullmatch(r'[a-f0-9]{40}', fix_sha)
            and attempts == frozenset(notice['failures'])):
        return summary, f'https://github.com/{notice["repository"]}/commit/{fix_sha}'
    return None


def deliver_recovery_notices(state, dry_run, coverage_errors, *, audit_only=False):
    for key, notice in state.get('recovery_notices', {}).items():
        if notice.get('notified_at'):
            continue
        if audit_only and notice.get('repository') in (*REPOS, GUARDIAN):
            if not dry_run:
                notice['suppressed_reason'] = 'Verified recovery retained for audit only'
                reviewed = reviewed_root_cause_fix(notice)
                if reviewed:
                    notice['verified_fix_url'] = reviewed[1]
            continue
        if (notice.get('title', '').casefold() == 'pages build and deployment'
                and not notice.get('pages_actionable_failure')):
            if not dry_run:
                notice.setdefault('suppressed_reason', 'legacy Pages recovery lacks evidence of an actual build error')
            continue
        repo = notice['repository']
        fix = reviewed_root_cause_fix(notice)
        if fix and notice.get('investigation_notified'):
            if not dry_run:
                notice['verified_fix_url'] = fix[1]
                notice['suppressed_reason'] = 'Root-cause fix verified; investigation already emailed'
            continue
        investigate = not fix and notice.get('investigation')
        investigate_save = investigate == 'fafl-generated-save'
        if investigate and notice.get('investigation_notified'):
            continue
        if not fix and not investigate:
            if dry_run or not notice.get('suppressed_reason'):
                print(f'Passed on retry (no email): {repo} / {notice["title"]} / {notice["recovery_url"]}')
            if not dry_run:
                notice.setdefault('suppressed_reason', 'Verified retry success; no reviewed root-cause fix')
            continue
        status = ('Save failure needs investigation' if investigate_save else 'Failure needs investigation'
                  if investigate else 'Root cause fixed')
        delivery_key = f'investigation:{repo}:{investigate}' if investigate else key
        subject = f'[League automation: {status}] {repo.split("/")[-1]}'
        action = ('Review the failed save. The later rebuild passed, but the cause of the earlier save failure '
                  'has not been verified as fixed.' if investigate_save else
                  'Investigate the diagnosed problem. A later run passed, but no root-cause fix was verified.'
                  if investigate else
                  'None. No action is needed for this incident.')
        lines = [f'{status}: {notice["title"]}.', 'Your action: ' + action, '', 'What went wrong:']
        for attempt, failed in list(notice['failures'].items())[:8]:
            run_id, _, number = attempt.partition(':')
            lines.append(f'- Run {run_id}, attempt {number}: ' + '; '.join(failed[:5]))
        lines.extend(['', 'What passed: the equivalent run completed and the required checks passed.',
                      'Verified run: ' + notice['recovery_url']])
        if fix:
            lines.extend(['', 'What changed: ' + fix[0], 'Verified fix: ' + fix[1]])
        if notice.get('diagnosis') and not fix:
            lines.extend(['', 'Diagnosis from the failed job logs: ' + notice['diagnosis'] + '.'])
        body = '\n'.join(lines)
        if dry_run:
            print(subject + '\n' + body)
            continue
        try:
            mail.deliver_once(state, delivery_key, lambda: mail.send_email(subject, body, delivery_key), lambda: save(state))
            notice.pop('suppressed_reason', None)
            if investigate:
                notice['investigation_notified'] = True
            else:
                notice['notified_at'] = datetime.now(timezone.utc).isoformat()
        except (OSError, RuntimeError, ValueError) as error:
            coverage_errors.append('Recovery summary delivery: ' + type(error).__name__)


def private_audit_kind(run):
    if PurePosixPath(run.get('path', '')).name != 'league-audit.yml':
        return None
    match = re.fullmatch(r'Private league audit - (guardian|contracts) - source .+', run.get('display_title', ''))
    return match[1] if match else None


def unverified_forecast_queue(repo, run, completed):
    return (repo == GUARDIAN and PurePosixPath(run.get('path', '')).name == 'refresh_chi_team_tools.yml'
            and not run.get('_forecast_verified') and any(
                s.get('name') == 'Queue or inspect personal forecast refresh'
                for job in completed for s in job.get('steps', [])))


def inactive_audit_branch(repo, run, job):
    kind = private_audit_kind(run) if repo == GUARDIAN else None
    if not kind:
        return False
    unused = 'contracts' if kind == 'guardian' else 'guardian-audit'
    return job.get('conclusion') == 'skipped' and job['name'] == unused


def native_pages_run(run):
    return (run.get('path') == 'dynamic/pages/pages-build-deployment'
            and run.get('head_branch') == 'main')


def cancelled_pages_run(run):
    return native_pages_run(run) and run.get('conclusion') == 'cancelled'


def pages_deploy_failure(run, steps):
    return (native_pages_run(run) and run.get('conclusion') == 'failure'
            and steps == ['deploy: Deploy to GitHub Pages'])


def pages_service_recovery_pending(run, steps, diagnoses, now):
    return ((cancelled_pages_run(run) or (pages_deploy_failure(run, steps)
            and diagnoses.get('deploy') == 'pages-deployment-service-error'))
            and now - gameday_time(run['updated_at']) < timedelta(minutes=30))


def pages_deploy_succeeded(job):
    return job.get('name') == 'deploy' and job.get('conclusion') == 'success' and any(
        step.get('name') == 'Deploy to GitHub Pages' and step.get('conclusion') == 'success'
        for step in job.get('steps', []))


def completed_pages_before_cancel(repo, run, job_list):
    """Use the exact deploy job's receipt, not the workflow wrapper's conclusion."""
    sha = run.get('head_sha') or ''
    if (not cancelled_pages_run(run) or run.get('status') != 'completed'
            or not re.fullmatch('[a-f0-9]{40}', sha)
            or {job.get('name') for job in job_list} != {'build', 'report-build-status', 'deploy'}
            or len(job_list) != 3 or any(job.get('conclusion') != 'success' for job in job_list)):
        return None
    deploy = next(job for job in job_list if job['name'] == 'deploy')
    if (not pages_deploy_succeeded(deploy) or not isinstance(run.get('id'), int)
            or not isinstance(deploy.get('id'), int) or deploy.get('run_id') != run['id']
            or deploy.get('run_attempt') != run.get('run_attempt', 1)):
        return None
    log_url = f'https://github.com/{repo}/actions/runs/{run["id"]}/job/{deploy["id"]}'
    try:
        deployments = api(repo, f'deployments?sha={sha}&environment=github-pages&per_page=30')
        for release in deployments:
            if (release.get('sha') != sha or release.get('environment') != 'github-pages'
                    or not isinstance(release.get('id'), int)
                    or not run['created_at'] <= release.get('created_at', '') <= run['updated_at']):
                continue
            for status in api(repo, f'deployments/{release["id"]}/statuses?per_page=30'):
                at = status.get('created_at', '')
                if (status.get('state') == 'success' and status.get('environment') == 'github-pages'
                        and status.get('log_url') == log_url and deploy['started_at'] <= at <= run['updated_at']):
                    return {'html_url': log_url, 'updated_at': at}
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError):
        return None  # Missing or ambiguous evidence is never proof of publication.
    return None


def deployed_pages_replacement(repo, run, later, completed):
    """A deployed descendant can supersede a Pages build before it stops."""
    if (not native_pages_run(run) or not native_pages_run(later)
            or later.get('created_at', '') < run.get('created_at', '')
            or not all(re.fullmatch('[a-f0-9]{40}', value or '')
                       for value in (run.get('head_sha'), later.get('head_sha')))):
        return False
    if not any(pages_deploy_succeeded(job) for job in completed):
        return False
    try:
        comparison = api(repo, 'compare/' + run['head_sha'] + '...' + later['head_sha'])
        return comparison.get('status') in ('ahead', 'identical') and comparison.get('behind_by') == 0
    except (OSError, RuntimeError, ValueError, KeyError, TypeError):
        return False


FAFL_REBUILD_REPLACEMENT_GRACE = timedelta(minutes=45)


def fafl_unstarted_rebuild(repo, run, job_list):
    return (repo == fafl_repair.REPO and not job_list and run.get('status') == 'completed'
            and run.get('conclusion') == 'cancelled' and run.get('path') == fafl_repair.PATH
            and run.get('event') == 'push' and run.get('head_branch') == 'main'
            and fafl_repair.sha(run.get('head_sha')))


def fafl_cancelled_rebuild_replacement(repo, run, history):
    for candidate in history:
        if (candidate.get('id') == run['id'] or candidate.get('path') != fafl_repair.PATH
                or candidate.get('event') != 'push' or candidate.get('head_branch') != 'main'
                or candidate.get('conclusion') != 'success' or candidate.get('status') != 'completed'
                or candidate.get('created_at', '') <= run['created_at']):
            continue
        try:
            if not fafl_repair.descends(repo, run['head_sha'], candidate.get('head_sha'), api):
                continue
            for job in jobs(repo, candidate):
                passed = {step.get('name'): step for step in job.get('steps', [])
                          if step.get('conclusion') == 'success'}
                if (job.get('name') != 'rebuild' or job.get('conclusion') != 'success'
                        or not fafl_repair.STEPS <= passed.keys()):
                    continue
                saved = passed['Save generated module'].get('completed_at')
                if not saved:
                    continue
                for deployment in history:
                    if (not native_pages_run(deployment) or deployment.get('status') != 'completed'
                            or deployment.get('conclusion') != 'success'
                            or deployment.get('created_at', '') < saved
                            or not fafl_repair.descends(repo, candidate['head_sha'],
                                                       deployment.get('head_sha'), api)):
                        continue
                    if any(pages_deploy_succeeded(item) for item in jobs(repo, deployment)):
                        return deployment
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError):
            continue  # Unknown evidence is not proof of recovery.
    return None


def queued_fafl_rebuild_recovered(repo, run, later, original, completed):
    """A queued, serialized rebuild can start after the failed writer exits."""
    path = '.github/workflows/rebuild_bonus_games.yml'
    if (repo != FAFL_REPO or run.get('conclusion') != 'failure' or run['id'] == later['id']
            or any(item.get('path') != path or item.get('event') != 'push'
                   or item.get('head_branch') != 'main' for item in (run, later))
            or failures(run, original) != ['rebuild: Save generated module']):
        return False
    first, second = run.get('head_sha') or '', later.get('head_sha') or ''
    if not all(re.fullmatch(r'[a-f0-9]{40}', sha) for sha in (first, second)):
        return False
    rebuilt = next((job for job in completed if job.get('name') == 'rebuild'
                    and job.get('conclusion') == 'success'), {})
    required = {'Build and validate selected module from published score cache',
                'Save generated module', 'Request Pages publication'}
    passed = {step.get('name') for step in rebuilt.get('steps', []) if step.get('conclusion') == 'success'}
    if not required <= passed:
        return False
    try:
        if (gameday_time(later['created_at']) < gameday_time(run['created_at'])
                or gameday_time(rebuilt['started_at']) <= gameday_time(run['updated_at'])):
            return False
        if first == second:
            return True
        comparison = api(repo, 'compare/' + first + '...' + second)
        return comparison.get('status') == 'ahead' and comparison.get('behind_by') == 0
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError):
        return False


GM_DASHBOARD_DEPLOY_PATH = '.github/workflows/deploy_dashboard.yml'
GM_DASHBOARD_DEPLOY_STEPS = {
    'Deploy GM Dashboard [reviewed snapshot]': 'Deploy reviewed dashboard snapshot',
    'Deploy GM Dashboard [EXT rebuild]': 'Rebuild and deploy confirmed EXT scores',
}
GM_DASHBOARD_REPLACEMENT_GRACE = timedelta(minutes=30)


def gm_dashboard_unstarted(repo, run, jobs):
    return (repo == DAILY_REPO and not jobs and run.get('conclusion') == 'cancelled'
            and run.get('path') == GM_DASHBOARD_DEPLOY_PATH and run.get('event') == 'workflow_dispatch'
            and run.get('head_branch') == 'main'
            and run.get('display_title') in GM_DASHBOARD_DEPLOY_STEPS
            and bool(re.fullmatch(r'[a-f0-9]{40}', run.get('head_sha') or '')))


def reviewed_ext_failure(repo, run, original):
    # Only a failed pre-publication check. Never replay either deployment step.
    if not (repo == DAILY_REPO and run.get('path') == GM_DASHBOARD_DEPLOY_PATH
            and run.get('display_title') == 'Deploy GM Dashboard [reviewed snapshot]'
            and run.get('head_branch') == 'main' and run.get('event') == 'workflow_dispatch'
            and run.get('conclusion') == 'failure' and len(original) == 1):
        return False
    job = original[0]
    steps = job.get('steps', [])
    return (job.get('name') == 'deploy' and job.get('conclusion') == 'failure'
            and [s.get('name') for s in steps if s.get('conclusion') in BAD]
            == ['Verify EXT publication regression cases']
            and set(GM_DASHBOARD_DEPLOY_STEPS.values()) <=
            {s.get('name') for s in steps if s.get('conclusion') == 'skipped'})


def reviewed_ext_live():
    base = 'https://themathninja.github.io/ADL-GM-Dashboard/'

    def read(path, limit):
        url = base + path
        with urllib.request.urlopen(url, timeout=10) as response:
            if response.geturl() != url or response.status != 200:
                raise ValueError('Unexpected EXT publication response')
            body = response.read(limit + 1)
            if len(body) > limit:
                raise ValueError('Oversized EXT publication')
            return body

    try:
        page = read('ext/', 512000)
        if not all(marker in page for marker in
                   (b'data-tool="ext"', b'<h1>EXT Calculator</h1>',
                    b'src="calculator.js', b'src="../team-tools/tools.js')):
            return False
        board = json.loads(read('team-tools/board.json', 8_000_000))
        if not isinstance(board, dict) or not board.get('extDisplay'):
            return False
        quotes = board.get('quotes')
        return isinstance(quotes, list) and all(
            any(isinstance(q, dict) and q.get('conference') == conference
                and q.get('id') and q.get('prices') for q in quotes)
            for conference in ('AFC', 'NFC'))
    except (OSError, ValueError, http.client.HTTPException):
        return False


def gm_dashboard_cancellation_disposition(repo, run, jobs, now):
    if not (gm_dashboard_unstarted(repo, run, jobs) or roster_refresh_unstarted(repo, run, jobs)
            or reviewed_ext_failure(repo, run, jobs)):
        return None
    try:
        ended = gameday_time(run['updated_at'])
        return 'pending' if ended <= now < ended + GM_DASHBOARD_REPLACEMENT_GRACE else 'retry_deadline'
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def roster_refresh_unstarted(repo, run, original):
    return (repo == DAILY_REPO and not original and run.get('conclusion') == 'cancelled'
            and run.get('path') == '.github/workflows/refresh_rosters.yml'
            and run.get('event') == 'workflow_dispatch' and run.get('head_branch') == 'main'
            and run.get('display_title') == 'Refresh Rosters'
            and bool(re.fullmatch(r'[a-f0-9]{40}', run.get('head_sha') or '')))


def roster_refresh_replacement(repo, run, later, original, completed):
    if not roster_refresh_unstarted(repo, run, original):
        return False
    if (later.get('id') == run.get('id') or later.get('created_at', '') <= run['created_at']
            or any(later.get(key) != run.get(key) for key in
                   ('path', 'event', 'head_branch', 'head_sha', 'display_title'))):
        return False
    required = {'Refresh rosters, EXT and Salary Cap Manager data', 'Commit generated data',
                'Dispatch verified calculator deployment'}
    return any(job.get('name') == 'refresh' and job.get('conclusion') == 'success'
               and required <= {s.get('name') for s in job.get('steps', []) if s.get('conclusion') == 'success'}
               for job in completed)


def dashboard_log_lines(repo, run):
    import io, zipfile
    path = f'repos/{repo}/actions/runs/{int(run["id"])}/attempts/{int(run.get("run_attempt", 1))}/logs'
    raw = subprocess.run(['gh', 'api', path], capture_output=True, check=True, timeout=20).stdout
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        info, = [i for i in archive.infolist() if re.fullmatch(r'\d+_build-dashboard\.txt', i.filename)]
        if info.file_size > 8 * 1024 * 1024:
            return []
        return [line.partition('Z ')[2] for line in archive.read(info).decode().splitlines()]


def dashboard_permit_recovered(repo, run, failed, later):
    import zipfile
    if (not later or not commissioner_dashboard_push(repo, run)
            or run.get('conclusion') != 'failure' or later.get('conclusion') != 'success'
            or failed not in (['build-dashboard: Check commissioner salary-adjustment entries'],
                              ['build-dashboard: Run SalAdjCurator script'])
            or not commissioner_dashboard_push(repo, later)
            or incident_scope(repo, run) != incident_scope(repo, later)):
        return False
    try:
        if not commissioner_dashboard_push_recovered(repo, run, later, jobs(repo, later)):
            return False
        errors = [line for line in dashboard_log_lines(repo, run)
                  if re.match(r'(?:Error\b|fatal:|##\[error\])', line, re.I)
                  and line != '##[error]Process completed with exit code 1.']
        if set(errors) != {'Error: MFL permit unavailable; request withheld'}:
            return False
        lines = dashboard_log_lines(repo, later)
        return ('Wrote SalAdj reconciliation report: data/saladj_reconciliation.csv' in lines
                and 'Wrote commissioner error report: data/commissioner_error_checker.csv' in lines
                and not any(line.startswith('Error') for line in lines)
                and any(re.fullmatch(r' +[a-f0-9]+\.\.[a-f0-9]+ +HEAD -> main', line) for line in lines))
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError, zipfile.BadZipFile):
        return False


def commissioner_dashboard_push(repo, run):
    return (repo == COMMISSIONER
            and PurePosixPath(run.get('path') or '').name == 'update_dashboard.yml'
            and run.get('event') == 'push' and run.get('head_branch') == 'main')


def unstarted_commissioner_dashboard_push(repo, run, original_jobs):
    return (commissioner_dashboard_push(repo, run) and not original_jobs
            and run.get('conclusion') == 'cancelled')


def commissioner_dashboard_push_replacement(repo, run, later):
    if (not commissioner_dashboard_push(repo, later) or later.get('id') == run.get('id')
            or later.get('created_at', '') <= run.get('created_at', '')):
        return False
    return same_or_descendant(repo, run, later)


def same_or_descendant(repo, run, later):
    first, second = run.get('head_sha') or '', later.get('head_sha') or ''
    if not all(re.fullmatch(r'[a-f0-9]{40}', sha) for sha in (first, second)):
        return False
    if first == second:
        return True
    try:
        comparison = api(repo, f'compare/{first}...{second}')
        return comparison.get('status') == 'ahead' and comparison.get('behind_by') == 0
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError):
        return False


def commissioner_dashboard_push_recovered(repo, run, later, completed):
    required = {'Check out repository', 'Run SalAdjCurator script',
                'Check commissioner salary-adjustment entries',
                'Build dashboard site', 'Commit generated files'}
    return (any(job.get('name') == 'build-dashboard' and job.get('conclusion') == 'success'
                and required <= {step['name'] for step in job.get('steps', [])
                                 if step.get('conclusion') == 'success'}
                for job in completed)
            and commissioner_dashboard_push_replacement(repo, run, later))


def gm_dashboard_replaced(repo, run, later, original, completed):
    ext = reviewed_ext_failure(repo, run, original)
    if (not (ext or gm_dashboard_unstarted(repo, run, original))
            or later.get('workflow_id') != run.get('workflow_id')
            or later.get('id') == run.get('id')
            or any(item.get('path') != GM_DASHBOARD_DEPLOY_PATH or item.get('event') != 'workflow_dispatch'
                   or item.get('head_branch') != 'main' for item in (run, later))):
        return False
    mode = run.get('display_title')
    if mode not in GM_DASHBOARD_DEPLOY_STEPS or later.get('display_title') != mode:
        return False
    if not all(re.fullmatch(r'[a-f0-9]{40}', item.get('head_sha') or '') for item in (run, later)):
        return False
    deployed = next((job for job in completed if job.get('name') == 'deploy'
                     and job.get('conclusion') == 'success'), {})
    passed = {step.get('name') for step in deployed.get('steps', []) if step.get('conclusion') == 'success'}
    if not {'Check out repository', 'Verify EXT publication regression cases',
            GM_DASHBOARD_DEPLOY_STEPS[mode]} <= passed:
        return False
    try:
        if (gameday_time(later['created_at']) <= gameday_time(run['created_at'])
                or gameday_time(deployed['started_at']) < gameday_time(run['updated_at'])):
            return False
        first, second = run['head_sha'], later['head_sha']
        if first != second:
            comparison = api(repo, 'compare/' + first + '...' + second)
            if comparison.get('status') != 'ahead' or comparison.get('behind_by') != 0:
                return False
        return not ext or reviewed_ext_live()
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError):
        return False


WEEKLY_MAIL_PATH = '.github/workflows/email_weekly_completion.yml'
WEEKLY_MAIL_STEP = 'Verify live publication and email the owner'
WEEKLY_MAIL_GRACE = timedelta(minutes=30)


def request_weekly_recheck(state, at, history):
    """Only an initial input failure is eligible. Never replay a delivery."""
    if not os.environ.get('PRIVATE_REPORT_TOKEN'):
        return
    last = state.get('weekly_recheck_at')
    if last and at - gameday_time(last) < timedelta(hours=2):
        return
    if any(r.get('path') == WEEKLY_MAIL_PATH and r.get('status') != 'completed'
           and not r.get('conclusion') for r in history):
        return
    # Require current access with the ordinary workflow credential, including
    # both GM repositories and the Commissioner's delivery ledger.
    mail.completion_inputs(retry=False)
    state['weekly_recheck_at'] = at.isoformat()
    save(state)
    subprocess.run(['gh', 'workflow', 'run', 'email_weekly_completion.yml',
                    '--repo', COMMISSIONER, '--ref', 'main', '-f', 'dry_run=false'],
                   env={**os.environ, 'GH_TOKEN': os.environ['PRIVATE_REPORT_TOKEN']},
                   capture_output=True, timeout=20, check=True)


def weekly_mail_replacement(repo, run, job_list, history, at, *, repair_state=None, evidence_only=False):
    if (repo != COMMISSIONER or run.get('path') != WEEKLY_MAIL_PATH
            or run.get('conclusion') not in ('cancelled', 'failure') or run.get('head_branch') != 'main'
            or failures(run, job_list) != [f'report: {WEEKLY_MAIL_STEP}']):
        return None, None
    from weekly_refresh_reliability import fetch_job_log

    def default_delivery(job):
        start = next((s.get('started_at') for s in job.get('steps', [])
                      if s.get('name') == WEEKLY_MAIL_STEP), None)
        if not start:
            return None
        raw = fetch_job_log(repo, job['id'])
        messages = []
        for line in raw.splitlines():
            entry = re.search(r'(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.\d+)?Z\s+(.*)', line)
            if entry and entry[1] >= start[:19]:
                messages.append(entry[2].strip())
        required = {'DRY_RUN: false', 'TARGET_LEAGUE:', 'TARGET_PROCESS:',
                    'RECIPIENT_OVERRIDE:', 'FORCE_RESEND: false', 'FORCE_GOTW: false'}
        return set(messages) if required <= set(messages) else None

    ended = gameday_time(run['updated_at'])
    try:
        original = next(j for j in job_list if j.get('name') == 'report')
        messages = default_delivery(original)
        if messages is None:
            return None, None
        input_failure = run['conclusion'] == 'failure'
        if input_failure and not evidence_only and not messages.intersection({
                'Weekly receipt read denied before delivery.',
                'Weekly receipt read deferred before delivery.'}):
            return None, None
        for later in history:
            if (later.get('id') == run['id'] or later.get('path') != WEEKLY_MAIL_PATH
                    or later.get('head_branch') != 'main' or later.get('conclusion') != 'success'
                    or later.get('created_at', '') <= run['created_at']
                    or later.get('updated_at', '') <= run['updated_at']):
                continue
            completed = next((j for j in jobs(repo, later) if j.get('name') == 'report'
                              and j.get('conclusion') == 'success'
                              and any(s.get('name') == WEEKLY_MAIL_STEP and s.get('conclusion') == 'success'
                                      for s in j.get('steps', []))), None)
            if not completed:
                continue
            messages = default_delivery(completed)
            if messages and all(any(f'{league} {process}: {result}' in messages for result in allowed)
                    for league in ('ADL', 'FAFL')
                    for process, allowed in (
                        ('preliminary', ('report submitted', 'report already sent')),
                        ('corrections', ('report submitted', 'report already sent') if input_failure else ('report submitted', 'report already sent', 'waiting for completion receipt')))):
                return later, None
        if input_failure and repair_state is not None and timedelta(minutes=2) <= at - ended < WEEKLY_MAIL_GRACE:
            request_weekly_recheck(repair_state, at, history)
    except (OSError, RuntimeError, ValueError, KeyError, StopIteration, subprocess.SubprocessError):
        pass  # Missing logs are not delivery evidence.
    return None, ('pending' if at < ended + WEEKLY_MAIL_GRACE else 'retry_deadline')


WATCH_PATH = '.github/workflows/fafl-inactivity-watch.yml'
WATCH_STEP = 'check: Check FAFL inactivity and deliver scoped notifications'
REPAIR_WINDOW = timedelta(minutes=75)


def watch_ledger():
    from fafl_inactivity import ROOT, STATE_PATH
    return json.loads((ROOT / STATE_PATH).read_text(encoding='utf8'))


def watch_read_pending(repo, run, failed, diagnoses, now):
    if (repo != COMMISSIONER or run.get('path') != WATCH_PATH or failed != [WATCH_STEP]
            or run.get('event') not in ('schedule', 'workflow_dispatch')
            or run.get('head_branch') != 'main' or run.get('conclusion') != 'failure'
            or run.get('display_title') != 'FAFL Inactivity Watch'
            or diagnoses.get('check') not in ('github-installation-rate-limit','inactivity-source-read')):
        return False
    ended = gameday_time(run['updated_at'])
    until = ended + REPAIR_WINDOW
    if not ended <= now < until:
        return False
    try:
        ledger = watch_ledger()
        # Do not restart the timer on consecutive failures, or wait through
        # an active deadline, incomplete coverage or uncertain delivery.
        if ledger['coverage'] != [] or not ended - REPAIR_WINDOW <= gameday_time(ledger['last_checked_at']) <= now:
            return False
        if any(r['status'] != 'accepted' for r in ledger['delivery_receipts'].values()):
            return False
        for item in ledger['incidents'].values():
            if item['status'] in ('watch', 'review', 'overdue') and 'notice' not in item:
                return False
            if item.get('notice', {}).get('status', 'accepted') != 'accepted':
                return False
            if item['status'] == 'watch':
                if gameday_time(item['deadline']) <= until + timedelta(minutes=30):
                    return False
            elif item['status'] not in ('resolved','resolved_late','retired_owner','review','overdue'):
                return False
        return True
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def inactivity_watch_replacement(repo, run, later, original, completed):
    from weekly_refresh_reliability import fetch_job_log
    check = 'Check FAFL inactivity and deliver scoped notifications'
    notify = 'Request an independent failure notification'
    if (repo != COMMISSIONER or run.get('path') != '.github/workflows/fafl-inactivity-watch.yml'
            or run.get('display_title') != 'FAFL Inactivity Watch'
            or later.get('display_title') != 'FAFL Inactivity Watch'
            or later.get('head_branch') != 'main' or run.get('head_branch') != 'main'
            or later.get('created_at', '') <= run.get('updated_at', '')
            or not set(failures(run, original)) <= {'check: '+check, 'check: '+notify}
            or 'check: '+check not in failures(run, original)):
        return False
    for job in completed:
        if (job.get('name') != 'check' or job.get('conclusion') != 'success'
                or not any(s.get('name') == check and s.get('conclusion') == 'success'
                           for s in job.get('steps', []))):
            continue
        try:
            log = fetch_job_log(repo, job['id'])
        except (OSError, RuntimeError, ValueError, KeyError):
            continue
        for line in log.splitlines():
            _, _, payload = line.partition(' ')
            if not payload.startswith('{"mode":'):
                continue
            try:
                result = json.loads(payload)
            except ValueError:
                continue
            if (result.get('mode') == 'live' and result.get('franchises_checked') == 32
                    and result.get('coverage') == []
                    and 'FAFL inactivity check completed; no roster, lineup, ownership or winnings changes were made' in log):
                return True
    return False


def saladj_preflight_recovered(repo, run, later, original, completed):
    """Verify the read-only probe independently of overlapping workflow jobs."""
    if (repo != COMMISSIONER or run.get('path') != '.github/workflows/automation-preflight.yml'
            or run.get('conclusion') != 'failure'
            or any(r.get('head_branch') != 'main' or r.get('event') != 'workflow_dispatch'
                   for r in (run, later))):
        return False
    probe_job = 'saladj_posting_readback'
    probe_step = 'Verify both sheets and the MFL form without posting'
    affected = [job for job in original if job.get('conclusion') in BAD]
    if len(affected) != 1 or affected[0].get('name') != probe_job:
        return False
    if any(job.get('conclusion') != 'success' for job in original
           if job.get('name') != probe_job):
        return False
    if failures(run, affected) != [f'{probe_job}: {probe_step}']:
        return False
    failed_at = next((step.get('completed_at') for step in affected[0].get('steps', [])
                      if step.get('name') == probe_step and step.get('conclusion') == 'failure'), None)
    if not failed_at or not any(
            job.get('name') == probe_job and job.get('conclusion') == 'success'
            and any(step.get('name') == probe_step and step.get('conclusion') == 'success'
                    and (step.get('started_at') or '') > failed_at for step in job.get('steps', []))
            for job in completed):
        return False
    first, second = run.get('head_sha') or '', later.get('head_sha') or ''
    if not all(re.fullmatch('[a-f0-9]{40}', sha) for sha in (first, second)):
        return False
    if first == second:
        return True
    try:
        comparison = api(repo, 'compare/' + first + '...' + second)
        return comparison.get('status') == 'ahead' and comparison.get('behind_by') == 0
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError):
        return False


def final_recovery_check(repo, run, original):
    """Recheck completed work after diagnosis. Never initiate another repair here."""
    workflow = run.get('workflow_id')
    if repo not in (*REPOS, GUARDIAN) or not isinstance(workflow, int) or not run.get('head_branch'):
        return None
    try:
        recent = api(repo, f'actions/workflows/{workflow}/runs?status=success&per_page=20')['workflow_runs']
        candidates = []
        for item in recent:
            if (item.get('workflow_id') != workflow or item.get('path') != run.get('path')
                    or item.get('head_branch') != run['head_branch']
                    or item.get('status') != 'completed' or item.get('conclusion') != 'success'
                    or not item.get('html_url') or not item.get('id')):
                continue
            if item['id'] == run['id'] and item.get('run_attempt', 1) <= run.get('run_attempt', 1):
                continue
            if item.get('updated_at', '') <= run['updated_at'] and not cancelled_pages_run(run):
                continue
            if run.get('_private_report'):
                item = dict(item, _private_report=True)
            if run.get('_audit_report'):
                item = dict(item, _audit_report=True)
            if run.get('_account_report'):
                item = dict(item, _account_report=True)
            candidates.append(item)
        if not candidates:
            return None
        for later in candidates:
            if recovered_inactivity_startup(repo, run, original, later):
                return later
        # Reuse the same step, mode, artifact and deployment proofs as the
        # initial scan. Green metadata by itself never closes an incident.
        return verified_recovery(repo, run, original, candidates)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError):
        return None


def acquisition_failure(repo, run, failed):
    return (repo == GUARDIAN and run.get('path') == '.github/workflows/cloud-values.yml'
            and run.get('head_branch') == 'main' and run.get('conclusion') == 'failure'
            and run.get('event') in ('schedule', 'workflow_dispatch')
            and failed in (['sync: Check both league receipts'],
                           ['sync: Reprice and verify both leagues']))


def acquisition_recovery(run, history):
    # A successful probe can mean deferred work. Require the final production
    # verifier after a real build, never a rehearsal or the initial probe.
    import ast
    from weekly_refresh_reliability import fetch_job_log
    candidates = [r for r in history if r.get('path') == run['path']
                  and r.get('head_branch') == 'main' and r.get('status') == 'completed'
                  and r.get('event') in ('schedule', 'workflow_dispatch')
                  and r.get('conclusion') == 'success' and r.get('updated_at','') > run['updated_at']]
    for later in sorted(candidates, key=lambda r: r['updated_at'], reverse=True)[:3]:
        try:
            sync, = [j for j in jobs(GUARDIAN, later)
                     if j['name'] == 'sync' and j['conclusion'] == 'success']
            step, = [s for s in sync['steps'] if s['name'] == 'Reprice and verify both leagues'
                     and s['conclusion'] == 'success' and s['started_at'] > run['updated_at']]
            log = fetch_job_log(GUARDIAN, sync['id'])
            flags = re.findall(r'(?m)^\S+ +REHEARSAL: *([^\r\n]*)', log)
            if not flags or any(f.strip() != 'false' and not (
                    later['event'] == 'schedule' and not f.strip()) for f in flags):
                continue
            lines = [line for line in log.splitlines() if ' Private receipts ' in line]
            stamp, raw = lines[-1].split(' Private receipts ', 1)
            if not (step['started_at'][:19] <= stamp[:19] <= step['completed_at'][:19]
                    and len(raw) <= 2048):
                continue
            proof = ast.literal_eval(raw)
            if (isinstance(proof, dict) and proof.get('job') == 'completed'
                    and proof.get('reportRestored') is False
                    and proof.get('replacementRevisionVerified') is True
                    and proof['report'] == proof['forecast'] + 1
                    and proof['jobWeek'] == proof['forecast']
                    and all(type(proof[k]) is int and proof[k] > 0 for k in ('ADL','FAFL'))
                    and all(proof[k] is True for k in ('valuesMatchForecast','valuesMatchReport',
                                                      'bothCardsVerified','guardianVerified'))):
                return later
        except (KeyError, IndexError, OSError, RuntimeError, TypeError, ValueError, SyntaxError):
            return None
    return None


def verified_push_recheck(repo, run, original, later):
    """Verify two read-only checks even when titles or run creation times differ."""
    if (run.get('event') != 'push' or run.get('conclusion') != 'failure'
            or run.get('head_branch') != 'main' or later.get('head_branch') != 'main'
            or not run.get('workflow_id') or later.get('workflow_id') != run['workflow_id']
            or not later.get('id') or later['id'] == run.get('id')
            or len(original) != 1 or original[0].get('conclusion') != 'failure'):
        return False
    if (repo == GUARDIAN and run.get('path') == '.github/workflows/model_contract_preflight.yml'
            and later.get('event') in {'push', 'workflow_dispatch'}):
        # A push displays a commit subject. A dispatch displays the workflow name.
        job = 'compatibility'
        check = 'Build the current model without publishing or modifying league data'
        required = {check, 'Verify deployed consumer compatibility without writing data'}
    elif commissioner_dashboard_push(repo, run) and commissioner_dashboard_push(repo, later):
        # GitHub preserves created_at from attempt one even after a later retry.
        job = 'build-dashboard'
        check = 'Check commissioner salary-adjustment entries'
        required = {check, 'Check out repository', 'Run SalAdjCurator script',
                    'Build official July 1 salary snapshot', 'Build dashboard site', 'Commit generated files'}
    else:
        return False
    failed = [s for s in original[0].get('steps', []) if s.get('conclusion') in BAD]
    if (original[0].get('name') != job or len(failed) != 1
            or failed[0].get('name') != check or failed[0].get('conclusion') != 'failure'):
        return False
    try:
        if (gameday_time(later['created_at']) <= gameday_time(run['created_at'])
                or incident_scope(repo, later).rsplit(':', 1)[1] != incident_scope(repo, run).rsplit(':', 1)[1]):
            return False
        completed = jobs(repo, later)
        if (len(completed) != 1 or completed[0].get('name') != job
                or completed[0].get('conclusion') != 'success'
                or not gameday_time(run['updated_at']) < gameday_time(completed[0]['started_at'])
                       <= gameday_time(later['updated_at'])):
            return False
        passed = {s['name'] for s in completed[0]['steps'] if s.get('conclusion') == 'success'}
        if not required <= passed:
            return False
        return same_or_descendant(repo, run, later)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError):
        return False


def verified_recovery(repo, run, job_list, history):
    """Suppress historical alerts only when the same production work passed."""
    if repo == GUARDIAN and run.get('path') == '.github/workflows/cloud-values.yml':
        if acquisition_failure(repo, run, failures(run, job_list)):
            return acquisition_recovery(run, history)
        return None
    if run.get('conclusion') not in BAD:
        return None
    if (repo == COMMISSIONER and run.get('path') == '.github/workflows/league-office-mfl-renewal.yml'
            and run.get('head_branch') == 'main' and run.get('display_title') == 'Renew hosted ADL session'):
        step = 'Verify and publish commissioner session'
        redundant = unstarted_office_backstop(repo, run, job_list)
        if not redundant and not any(j.get('name') == 'verify' and any(s.get('name') == step and s.get('conclusion') == 'failure'
                   for s in j.get('steps', [])) for j in job_list):
            return None
        for later in sorted(history, key=lambda item: item.get('updated_at', ''), reverse=True):
            if (later.get('path') != run['path'] or later.get('head_branch') != 'main'
                    or later.get('display_title') != run['display_title']
                    or later.get('status') != 'completed' or later.get('conclusion') != 'success'
                    or later.get('updated_at', '') <= run['updated_at']):
                continue
            try:
                evidence = jobs(repo, later)
            except (OSError, RuntimeError, ValueError, KeyError):
                continue
            if any(j.get('name') == 'verify' and j.get('conclusion') == 'success'
                   and any(s.get('name') == step and s.get('conclusion') == 'success'
                           and (s.get('started_at') or '') > run['updated_at']
                           for s in j.get('steps', [])) for j in evidence):
                return later
            # The backstop skips publication only after checking a real receipt
            # against the 110-minute cutoff. Never use this for a failed writer.
            if (redundant and later.get('event') == 'workflow_run'
                    and later.get('workflow_id') == run.get('workflow_id')
                    and any(j.get('name') == 'verify' and j.get('conclusion') == 'success'
                            and any(s.get('name') == 'Check recent publication'
                                    and s.get('conclusion') == 'success'
                                    and (s.get('started_at') or '') > run['updated_at']
                                    for s in j.get('steps', []))
                            and any(s.get('name') == step and s.get('conclusion') == 'skipped'
                                    for s in j.get('steps', [])) for j in evidence)):
                return later
        return None
    if repo == COMMISSIONER and run.get('path') == WEEKLY_MAIL_PATH:
        # The same workflow runs previews and forced, targeted deliveries.
        # A successful job alone cannot close a production delivery incident.
        return weekly_mail_replacement(repo, run, job_list, history, datetime.now(timezone.utc),
                                       evidence_only=True)[0]
    already_deployed = completed_pages_before_cancel(repo, run, job_list)
    if already_deployed:
        return already_deployed
    for later in history:
        if run.get('_account_report'):
            later = dict(later, _account_report=True)
        retry = (later.get('id') == run.get('id') and
                 later.get('run_attempt', 1) > run.get('run_attempt', 1))
        # A replacement Pages deployment can finish while GitHub is still
        # finalizing cancellation of the superseded build.
        overlap = (cancelled_pages_run(run) and native_pages_run(later)
                   and later.get('created_at', '') > run.get('created_at', '')
                   and later.get('id') != run.get('id'))
        if (later.get('status') != 'completed' or later.get('conclusion') != 'success'
                or not production(later)
                or later.get('path') != run.get('path')
                or (not overlap and later.get('updated_at', '') <= run.get('updated_at', ''))):
            continue
        if verified_push_recheck(repo, run, job_list, later):
            return later
        # A scheduled backup can exit successfully without doing any work.
        # Require live evidence even across midnight for the next hourly cycle.
        if repo == COMMISSIONER and run.get('path') == WATCH_PATH and WATCH_STEP in failures(run, job_list):
            if (recovery_scope(repo, later) != recovery_scope(repo, run)
                    and gameday_time(later['created_at']) > gameday_time(run['updated_at']) + REPAIR_WINDOW):
                continue
            try:
                if inactivity_watch_replacement(repo, run, later, job_list, jobs(repo, later)):
                    return later
            except (OSError, RuntimeError, ValueError, KeyError):
                pass
            continue
        if recovery_scope(repo, later) != recovery_scope(repo, run):
            continue
        try:
            completed = jobs(repo, later)
        except (OSError, RuntimeError, ValueError, KeyError):
            continue  # Unavailable recovery evidence must not hide the failure.
        if saladj_preflight_recovered(repo, run, later, job_list, completed):
            return later
        if not retry and ((repo == DAILY_REPO and run.get('path') == GM_DASHBOARD_DEPLOY_PATH
                           and run.get('conclusion') == 'cancelled' and not job_list)
                          or reviewed_ext_failure(repo, run, job_list)):
            if gm_dashboard_replaced(repo, run, later, job_list, completed):
                return later
            continue
        if unstarted_commissioner_dashboard_push(repo, run, job_list) and not retry:
            if commissioner_dashboard_push_recovered(repo, run, later, completed):
                return later
            continue
        if cancelled_pages_run(run):
            if deployed_pages_replacement(repo, run, later, completed):
                return later
            continue
        elif pages_deploy_failure(run, failures(run, job_list)):
            if deployed_pages_replacement(repo, run, later, completed):
                return later
            continue
        elif not retry and later.get('created_at', '') <= run.get('updated_at', ''):
            if roster_refresh_replacement(repo, run, later, job_list, completed):
                return later
            if queued_fafl_rebuild_recovered(repo, run, later, job_list, completed):
                return later
            unstarted_backup = (repo == GUARDIAN and guardian_operational_run(run)
                and run.get('conclusion') == 'cancelled' and all(
                    not job.get('runner_id') and not job.get('steps') for job in job_list))
            if not unstarted_backup or later.get('created_at', '') <= run.get('created_at', ''):
                continue
        if not live_watch_refresh_passed(repo, run, later, completed):
            continue
        if not guardian_live_recovery(repo, run, later, completed):
            continue
        if unverified_forecast_queue(repo, later, completed):
            continue  # Queue acceptance is not a verified replacement for a failed forecast.
        if weekly_preliminary_run(repo, run):
            if weekly_preliminary_recovered(repo, job_list, completed):
                return later
            continue
        if production_push_preflight(repo, run):
            if push_preflight_recovered(repo, run, later, job_list, completed):
                return later
            continue
        successful = {j['name']: j for j in completed if j.get('conclusion') == 'success'}
        private_sync = repo == GUARDIAN and PurePosixPath(run.get('path', '')).name == 'sync_chi_team_tools.yml'
        required_status = BAD if run.get('_account_report') or private_sync else BAD | {'skipped'}
        affected = [j for j in job_list if j.get('conclusion') in required_status
                    and not inactive_audit_branch(repo, run, j)]
        if not job_list:
            # Startup failures have no step evidence: require a complete execution,
            # not a green workflow whose actual work was skipped.
            if completed and len(successful) == len(completed) and all(
                    any(s.get('conclusion') == 'success' and s['name'] not in
                        {'Set up job', 'Complete job'} for s in j.get('steps', []))
                    for j in completed):
                return later
            continue
        if not affected:
            continue
        recovered = True
        for old in affected:
            new = successful.get(old['name'])
            if not new:
                recovered = False
                break
            passed = {s['name'] for s in new.get('steps', []) if s.get('conclusion') == 'success'}
            required = {s['name'] for s in old.get('steps', []) if s.get('conclusion') in required_status}
            if not required:
                required = {s['name'] for s in old.get('steps', [])
                            if s.get('conclusion') != 'skipped'}
            if not passed or not required <= passed:
                recovered = False
                break
        if recovered:
            return later
    return None


def read_gameday_health(repo):
    item = api(repo, 'contents/gameday-health.json?ref=live-bonus-watch', allow_missing=True)
    if item is None:
        return {'incidents': []}
    health = json.loads(mail.contents_bytes(repo, item))
    if not isinstance(health, dict) or not isinstance(health.get('incidents'), list):
        raise ValueError('Invalid Gameday health receipt')
    return health


GAMEDAY_EASTERN = ZoneInfo('America/New_York')
MAX_AGE_SECONDS = 240  # Two-minute backup cadence plus one cycle of margin.
GAMEDAY_CONFIRMATION = timedelta(minutes=15)
GAMEDAY_AFTER_REPAIR = timedelta(minutes=5)
GAMEDAY_MAX_SAMPLE_GAP = timedelta(minutes=30)

def read_gameday_snapshot(league, now, *, exact=False):
    repo = {'ADL': DAILY_REPO, 'FAFL': FAFL_REPO}[league]

    def read(path):
        req = urllib.request.Request(f'https://raw.githubusercontent.com/{repo}/{path}',
                                     headers={'User-Agent': 'League-incident-reporter',
                                              'Cache-Control': 'no-cache'})
        with urllib.request.urlopen(req, timeout=8) as response:
            value = json.load(response)
        if not isinstance(value, dict) or value.get('league') != league:
            raise ValueError('Unexpected Gameday league')
        return value

    if exact:
        sha = api(repo, 'git/ref/heads/live-bonus-watch')['object']['sha']
        if not re.fullmatch('[0-9a-f]{40}', sha):
            raise ValueError('Invalid Watch revision')
        return read(f'{sha}/live.json')

    # A branch URL can still serve a previous minute's manual scores-only
    # refresh. Recheck the exact published revision before starting a repair.
    try:
        cached = read(f'live-bonus-watch/live.json?health={int(now.timestamp()) // 60}')
        stamp = gameday_time(cached['fetchedAt'])
        if (timedelta(0) <= now - stamp < timedelta(minutes=2)
                and not cached.get('forecastsPending') and not cached.get('liveProbabilityUnavailable')):
            return cached
    except (OSError, http.client.IncompleteRead, ValueError, TypeError, AttributeError, KeyError):
        cached = None
    try:
        sha = api(repo, 'git/ref/heads/live-bonus-watch')['object']['sha']
        if not re.fullmatch('[0-9a-f]{40}', sha):
            raise ValueError('Invalid Watch revision')
        current = read(f'{sha}/live.json')
        fetched = gameday_time(current['fetchedAt'])
        if fetched <= now and (cached is None or fetched >= stamp):
            return current
    except (OSError, http.client.IncompleteRead, RuntimeError, ValueError, TypeError, AttributeError, KeyError):
        pass
    if cached is None or stamp > now:
        raise ValueError('No verifiable Gameday snapshot')
    return cached


def live_watch_read_recovery(repo, run, failed, diagnoses, now):
    # A scheduled read failure can recover as soon as the normal watcher
    # publishes; a long-running watch job need not exit first.
    repos = {f'TheMathNinja/{league}-GM-Dashboard': league for league in ('ADL', 'FAFL')}
    league = repos.get(repo)
    if (not league or run.get('path') != '.github/workflows/live_bonus_watch.yml'
            or run.get('head_branch') != 'main' or run.get('conclusion') != 'failure'
            or failed != ['watch: Refresh public MFL live scores']
            or (run.get('event'), diagnoses.get('watch')) not in {
                ('schedule', 'live-watch-read-exhausted'), ('schedule', 'watch-permit-withheld'),
                ('workflow_dispatch', 'watch-permit-withheld')}):
        return None
    return verify_watch_publication(league,run,now)


def verify_watch_publication(league,run,now):
    ended = gameday_time(run['updated_at'])
    started = gameday_time(run['created_at']).astimezone(GAMEDAY_EASTERN)
    season = started.year if started.month > 2 else started.year - 1
    try:
        evidence = read_gameday_snapshot(league, now)
        teams = evidence['teams']
        team_ids = {team['id'] for team in teams}
        fetched = gameday_time(evidence['fetchedAt'])
        week = evidence['week']
        if (evidence['league'] == league and evidence['season'] == season
                and type(week) is int and 1 <= week <= 17
                and ended < fetched <= now and now - fetched <= timedelta(minutes=5)
                and len(teams) == 32 and team_ids == {f'{i:04d}' for i in range(1, 33)}
                and not evidence.get('forecastsPending') and not evidence.get('liveProbabilityUnavailable')
                and (week > 12 or not evidence.get('liveBonusProbabilityUnavailable'))
                and all(type(team.get('score')) in (int, float) and math.isfinite(team['score']) for team in teams)):
            return 'recovered', fetched.isoformat()
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass  # A failed evidence read is not proof of recovery.
    return ('pending' if now - ended < GAMEDAY_MAX_SAMPLE_GAP else 'retry_deadline'), None

def confirmed_final_display_problem(snapshot):
    """Require an upstream final matched by NFL team and scheduled kickoff."""
    import urllib.request
    from datetime import datetime
    from nfl_teams import mfl_team

    candidates = [
        player for team in snapshot.get('teams', [])
        for player in team.get('starters', []) + team.get('bench', [])
        if str(player.get('gameStatus', '')).startswith('Awaiting')
        or any(score.get('possession') for score in player.get('nflScoreboard') or [])
    ]
    candidates = [p for p in candidates if isinstance(p.get('kickoff'), (int,float))]
    if not candidates:
        return None
    season, week = int(snapshot['season']), int(snapshot['week'])
    url = ('https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard'
           f'?dates={season}&week={week}&seasontype=2')
    request = urllib.request.Request(url, headers={'User-Agent':'Gameday-health-checker'})
    with urllib.request.urlopen(request, timeout=5) as response:
        events = json.load(response)['events']
    for event in events:
        if event.get('season', {}).get('year') != season:
            continue
        for game in event.get('competitions', []):
            status = game.get('status', {})
            kind = status.get('type', {})
            if (kind.get('state') != 'post' or kind.get('completed') is not True
                    or status.get('clock') != 0):
                continue
            codes = [mfl_team(t['team']['abbreviation']) for t in game.get('competitors', [])]
            if len(set(codes)) != 2:
                continue
            kickoff = datetime.fromisoformat(game['date'].replace('Z','+00:00')).timestamp()
            if any(mfl_team(p.get('nflTeam')) in codes and
                   abs(kickoff-p['kickoff']) <= 3600 for p in candidates):
                return ('NFL scoreboard confirms a final for ' + ' / '.join(sorted(codes))
                        + ', but Gameday still shows an awaiting status or possession.')
    return None


def inspect_gameday(league, snapshot, now):
    local = now.astimezone(GAMEDAY_EASTERN)
    weekday, minute = local.weekday(), local.hour * 60 + local.minute
    if not ((weekday == 6 and minute >= 539) or
            (weekday in (0, 3) and minute >= 1199) or
            (weekday in (0, 1, 4) and minute <= 30)):
        return None
    if snapshot.get('league') != league:
        return 'Wrong league snapshot.'
    teams = snapshot.get('teams', [])
    starters = [p for t in teams for p in t.get('starters', [])]
    kickoff = [p['kickoff'] for p in starters if isinstance(p.get('kickoff'), (int,float))]
    if kickoff and min(kickoff) > now.timestamp():
        return None
    if snapshot.get('complete'):
        return None
    final_issue = confirmed_final_display_problem(snapshot)
    if final_issue:
        return final_issue
    timestamp = datetime.fromisoformat(snapshot['fetchedAt'].replace('Z','+00:00'))
    if (now - timestamp).total_seconds() >= MAX_AGE_SECONDS:
        return 'The live snapshot is stale.'
    def matchup_odds_present(team):
        odds = team.get('liveMatchups')
        if snapshot['week'] <= 12:
            return bool(odds)
        opponents = team.get('opponentIds')
        return (isinstance(odds, dict) and isinstance(opponents, list)
                and all(isinstance(opponent, str) for opponent in opponents)
                and set(odds) == set(opponents)
                and all(isinstance(row, dict) and all(
                    type(row.get(key)) in (int, float) and 0 <= row[key] <= 1
                    for key in ('win', 'tie', 'loss')) for row in odds.values()))

    if (snapshot.get('forecastsPending') or snapshot.get('liveProbabilityUnavailable') or
        not any(t.get('liveMatchups') for t in teams) or
        len(teams) != 32 or any(not isinstance(t.get('projectedScore'), (int,float))
            or not math.isfinite(t['projectedScore']) or not matchup_odds_present(t) for t in teams)):
        return 'Projected points or matchup win probabilities are missing.'
    if snapshot['week'] <= 12 and (snapshot.get('liveBonusProbabilityUnavailable') or
            snapshot.get('liveBonusProbabilityBasis') != 'final_event_outcome'):
        return 'Final Bonus Game probabilities are missing.'
    return ''

def gameday_time(value):
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        raise ValueError('Gameday evidence timestamp lacks an offset')
    return parsed


def gameday_failed_repair(receipt, week, season, now):
    if (not receipt or receipt.get('repairStatus') != 'needs_attention' or receipt.get('recoveredAt')
            or not isinstance(receipt.get('error'), str) or not receipt['error']):
        return False
    if ((week is not None and receipt.get('week') != week) or
            (season is not None and receipt.get('season') != season)):
        return False
    try:
        attempted = gameday_time(receipt['repairAttemptedAt'])
        checked = gameday_time(receipt['checkedAt'])
        return (gameday_time(receipt['openedAt']) <= attempted <= checked <= now and
                now - checked <= GAMEDAY_MAX_SAMPLE_GAP)
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def request_idle_watch(league, state, record, snapshot, now, *, final=False):
    repo = {'ADL': DAILY_REPO, 'FAFL': FAFL_REPO}[league]
    if snapshot.get('league') != league:
        return
    claim = 'watch_final_refresh_requested' if final else 'watch_restart_requested'
    retry = not final and bool(record.get(claim))
    if retry:
        claimed = gameday_time(record[claim])
        claim = 'watch_skipped_collection_retry'
    if record.get(claim) or not os.environ.get('PRIVATE_REPORT_TOKEN'):
        return
    if not any(now.timestamp() - 5 * 3600 <= player.get('kickoff', -1) <= now.timestamp()
               for team in snapshot.get('teams', []) for player in team.get('starters', [])
               if type(player.get('kickoff')) in (int, float)):
        return
    path = 'actions/workflows/live_bonus_watch.yml'
    runs = api(repo, path + '/runs?branch=main&per_page=10')['workflow_runs']
    if any(run.get('status') != 'completed' for run in runs):
        return
    if retry:
        # A green run can skip collection entirely. Require a single matching
        # dispatch and explicit skip evidence before another continuous watch.
        recent = [r for r in runs if r.get('created_at') and gameday_time(r['created_at']) >= claimed.replace(microsecond=0)]
        if len(recent) != 1:
            return
        run = recent[0]
        if (run.get('event') != 'workflow_dispatch' or run.get('conclusion') != 'success'
                or gameday_time(run['created_at']) > claimed + timedelta(minutes=2)):
            return
        outcomes = [step.get('conclusion') for job in jobs(repo, run) for step in job.get('steps', [])
                    if step.get('name') == 'Refresh public MFL live scores']
        if outcomes != ['skipped']:
            return
    # Claim before the write; a lost response is not permission to dispatch twice.
    record[claim] = now.isoformat()
    save(state)
    subprocess.run(['gh', 'workflow', 'run', 'live_bonus_watch.yml',
                    '--repo', repo, '--ref', 'main', '-f', 'once=true' if final else 'once=false'],
                   env={**os.environ, 'GH_TOKEN': os.environ['PRIVATE_REPORT_TOKEN']},
                   capture_output=True, timeout=20, check=True)
    print(f'Requested {league} final refresh; awaiting a verified final.' if final else
          f'Requested continuous {league} Watch; awaiting a fresh publication.')


def injury_schedule(teams):
    return sorted(t['id'] + ':' + other for t in teams for other in t['opponentIds'])


def verified_injury_forecast(snapshot, after, now, schedule):
    """A newer score timestamp alone cannot close a forecast incident."""
    fetched = gameday_time(snapshot['fetchedAt'])
    if (not after < fetched <= now or now - fetched > timedelta(hours=2)
            or any(snapshot.get(k) for k in ('pregameInjuryRefreshPending','forecastsPending',
                                              'liveProbabilityUnavailable','unverifiedFinalScores'))
            or not snapshot.get('liveProbabilityModel')
            or not after < gameday_time(snapshot['injuriesCheckedAt']) <= fetched):
        return False
    teams = snapshot['teams']
    ids = {f'{i:04}' for i in range(1,33)}
    if len(teams) != 32 or {t['id'] for t in teams} != ids:
        return False
    pairs = set()
    for team in teams:
        score, opponents, odds = team.get('projectedScore'), team.get('opponentIds'), team.get('liveMatchups')
        if (type(score) not in (int,float) or not math.isfinite(score)
                or not isinstance(opponents,list) or not isinstance(odds,dict)
                or len(opponents) != len(odds) or set(opponents) != set(odds)
                or (not opponents and snapshot['week'] <= 12)):
            return False
        for other,row in odds.items():
            if (other not in ids or other == team['id'] or not isinstance(row,dict)
                    or not all(type(row.get(k)) in (float,int) and 0 <= row[k] <= 1
                               for k in ('win','loss','tie'))):
                return False
            pairs.add((team['id'],other))
    return (bool(pairs) and all((b,a) in pairs for a,b in pairs)
            and injury_schedule(teams) == schedule)


def pregame_starters_confirmed(teams, now):
    """A newly added starter can lack game metadata in a scores-only export."""
    times = {}
    missing = set()
    for team in teams:
        for p in team['starters']:
            if p.get('gameStatus') != 'Pregame':
                return False
            club, kickoff = p.get('nflTeam'), p.get('kickoff')
            if kickoff is None:
                if (not club or club == 'FA' or p.get('seconds') != 3600
                        or p.get('score') != 0):
                    return False
                missing.add(club)
                continue
            if type(kickoff) not in (int,float) or not math.isfinite(kickoff) or kickoff <= now.timestamp():
                return False
            if club and club in (p.get('nflGame') or '').split('|'):
                times.setdefault(club,set()).add(kickoff)
    return all(len(times.get(club, ())) == 1 for club in missing)


def pregame_injury_watch(league, state, receipt, now):
    repo = {'ADL': DAILY_REPO, 'FAFL': FAFL_REPO}[league]
    prior = state.get('pregame_injury_watch',{}).get(league,{})
    pending = prior.get('requested') and not prior.get('verified')
    current = (receipt and receipt.get('league') == league
               and receipt.get('error') == 'Could not refresh pregame forecasts after a change in MFL injury status.'
               and gameday_failed_repair(receipt,None,None,now)
               and now - gameday_time(receipt['openedAt']) >= GAMEDAY_AFTER_REPAIR)
    if not current and not (pending and now - gameday_time(prior['requested']) < timedelta(hours=2)):
        return
    # The upstream ledger keeps openedAt across independent injury changes.
    # Re-arm only after verified recovery and a newer failed repair attempt.
    recurring = current and prior.get('opened') == receipt['openedAt']
    if recurring and prior.get('verified'):
        if gameday_time(receipt['repairAttemptedAt']) <= gameday_time(prior['verified']):
            return
    elif recurring and not pending:
        return
    snapshot = read_gameday_snapshot(league, now, exact=True)
    year, week = snapshot['season'], snapshot['week']
    fetched = gameday_time(snapshot['fetchedAt'])
    if (snapshot.get('league') != league or type(week) is not int or not 1 <= week <= 17
            or year != now.year - int(now.month == 1) or snapshot.get('complete')):
        return
    if pending and (year,week)==(prior['season'],prior['week']):
        if verified_injury_forecast(snapshot,gameday_time(prior['requested']),now,prior['schedule']):
            prior['verified'] = fetched.isoformat()
            save(state)
            return
    if (not current or (year,week) != (receipt['season'],receipt['week'])
            or (recurring and (not prior.get('verified')
                              or fetched <= gameday_time(prior['verified'])))
            or (prior.get('requested') and now-gameday_time(prior['requested']) < timedelta(hours=1))
            or not gameday_time(receipt['openedAt']) <= fetched <= gameday_time(receipt['checkedAt'])
            or now-fetched > timedelta(hours=2) or not os.environ.get('PRIVATE_REPORT_TOKEN')
            or snapshot.get('pregameInjuryRefreshPending') is not True
            or snapshot.get('forecastsPending') is not True
            or snapshot.get('liveProbabilityUnavailable') is not True):
        return
    teams = snapshot['teams']
    if (len(teams)!=32 or {t['id'] for t in teams}!={f'{i:04}' for i in range(1,33)}
            or not any(t.get('opponentIds') for t in teams)
            or any(not t.get('starters') or t.get('liveMatchups') or t.get('projectedScore') is not None
                   for t in teams)
            or not pregame_starters_confirmed(teams,now)):
        return
    runs = api(repo,'actions/workflows/live_bonus_watch.yml/runs?branch=main&per_page=10')['workflow_runs']
    if any(r.get('status')!='completed' or gameday_time(r['updated_at']) >= fetched for r in runs):
        return
    # Claim before dispatch. An ambiguous response must never cause another run.
    state.setdefault('pregame_injury_watch',{})[league] = dict(
        season=year,week=week,opened=receipt['openedAt'],requested=now.isoformat(),
        schedule=injury_schedule(teams))
    save(state)
    subprocess.run(['gh','workflow','run','live_bonus_watch.yml','--repo',repo,
                    '--ref','main','-f','once=true'],
                   env={**os.environ,'GH_TOKEN':os.environ['PRIVATE_REPORT_TOKEN']},
                   capture_output=True,timeout=20,check=True)


def check_gameday_direct(state, dry_run, receipts, coverage_errors, *, now=None):
    now = now or datetime.now(timezone.utc)
    local = now.astimezone(GAMEDAY_EASTERN)
    if not dry_run:
        for league in ('ADL','FAFL'):
            try:
                pregame_injury_watch(league,state,receipts.get(league),now)
            except (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError,
                    http.client.IncompleteRead, subprocess.SubprocessError) as error:
                print(f'::warning::{league} pregame injury recovery unverified ({type(error).__name__})')
    if inspect_gameday('ADL', {}, now) is None:
        return
    records = state.setdefault('gameday_direct', {})
    for league in ('ADL','FAFL'):
        record = records.get(league)
        try:
            evidence = read_gameday_snapshot(league, now)
            error = inspect_gameday(league, evidence, now)
        except (OSError, ValueError, KeyError, TypeError):
            error = 'The public feed could not be verified.'
            evidence = {}
        if error is None:
            continue
        week = evidence.get('week') if evidence.get('league') == league else None
        season = evidence.get('season') if evidence.get('league') == league else None
        episode_week = f"{season or local.year}:{week}" if isinstance(week, int) else None
        if record and episode_week and record.get('week') not in (None, episode_week):
            record = None
        if not error and record and not record.get('resolved'):
            # A green workflow or cached pre-dispatch snapshot cannot close a repair.
            requested = (record.get('watch_skipped_collection_retry') or
                         record.get('watch_restart_requested'))
            if requested and not record.get('watch_final_refresh_requested'):
                fetched = gameday_time(evidence['fetchedAt'])
                if (not gameday_time(requested) < fetched <= now or not episode_week
                        or record.get('week') != episode_week
                        or any(type(t.get('score')) not in (int,float) or not math.isfinite(t['score'])
                               for t in evidence['teams'])):
                    error = 'Repair awaiting a newer verified live publication.'
                else:
                    record['verified_publication'] = fetched.isoformat()
        if not error:
            if record and not record.get('resolved'):
                record.pop('failed_repair_observation', None)
                last_good = record.get('last_good')
                if not last_good or now - gameday_time(last_good) > GAMEDAY_MAX_SAMPLE_GAP:
                    record['healthy_since'] = now.isoformat()
                record['last_good'] = now.isoformat()
                if not record.get('notified') or now - gameday_time(record['healthy_since']) >= GAMEDAY_CONFIRMATION:
                    record['resolved'] = now.isoformat()
            continue
        last_bad = record.get('last_bad') if record else None
        if (not record or record.get('resolved') or (not record.get('notified') and
                (not last_bad or now - gameday_time(last_bad) > GAMEDAY_MAX_SAMPLE_GAP))):
            record = records[league] = {'opened': now.isoformat(), 'error': error}
        if episode_week:
            record['week'] = episode_week
        record['last_bad'] = now.isoformat()
        record.pop('healthy_since', None)
        record.pop('last_good', None)
        final_refresh = error.startswith('NFL scoreboard confirms a final for ')
        incomplete = error in ('Projected points or matchup win probabilities are missing.',
                               'Final Bonus Game probabilities are missing.')
        if (final_refresh or incomplete or error == 'The live snapshot is stale.') and not dry_run:
            try:
                request_idle_watch(league, state, record, evidence, now, final=final_refresh)
            except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
                print(f'::warning::{league} Watch restart could not be verified; retaining existing alert path.')
        requested = record.get('watch_final_refresh_requested')
        if not final_refresh and (incomplete or error == 'The live snapshot is stale.'):
            requested = record.get('watch_skipped_collection_retry') or record.get('watch_restart_requested')
        if requested and (final_refresh or incomplete or error == 'The live snapshot is stale.') and now - gameday_time(requested) < GAMEDAY_AFTER_REPAIR:
            continue  # Do not alert before the requested snapshot can be checked.
        receipt = receipts.get(league)
        if receipt and (week is None or receipt['week'] == week):
            legacy = f"gameday:{league}:{receipt['openedAt']}"
            if state.get('sent', {}).get(legacy, {}).get('sent_at'):
                record.setdefault('notified', state['sent'][legacy]['sent_at'])
        key = f"gameday-direct:{league}:{record['opened']}"
        if record.get('notified') or now - gameday_time(record['opened']) < GAMEDAY_CONFIRMATION:
            continue
        if not gameday_failed_repair(receipt, week, season, now):
            print(f'{league} Gameday escalation deferred: no current failed-repair receipt.')
            continue
        # Another repair may publish before the next scan. Require a separate
        # verification, without extending the wait on every same-incident retry.
        repair_observation = record.get('failed_repair_observation')
        if not repair_observation or repair_observation['incident'] != receipt['openedAt']:
            record['failed_repair_observation'] = {'incident': receipt['openedAt'], 'at': now.isoformat()}
            continue
        if now - gameday_time(repair_observation['at']) < GAMEDAY_AFTER_REPAIR:
            continue
        subject = f'{league} Gameday forecast failure'
        body = (f"{league} Gameday health check at {local:%Y-%m-%d %I:%M %p %Z}. "
                f"{error}\nThis problem persisted across checks for at least 15 minutes. "
                f"Automatic repair did not restore a verified feed: {receipt['error']}\n"
                "A later check still could not verify recovery.\n"
                "Please review the live feed; automatic checks will continue.")
        if dry_run:
            print(subject + '\n' + body)
        else:
            try:
                mail.deliver_once(state,key,lambda:mail.send_email(subject,body,key),lambda:save(state))
                record['notified'] = now.isoformat()
            except (OSError, RuntimeError, ValueError) as exc:
                coverage_errors.append(f'{league} Gameday alert delivery: {type(exc).__name__}')


def read_gameday_incidents(coverage_errors):
    active = {}
    for league in ('ADL', 'FAFL'):
        repo = f'TheMathNinja/{league}-GM-Dashboard'
        try:
            health = read_gameday_health(repo)
            latest = max(health['incidents'], key=lambda incident: gameday_time(incident['openedAt']), default=None)
            if latest is not None and not latest.get('recoveredAt'):
                if not isinstance(latest.get('week'), int):
                    raise ValueError('Gameday health incident has no week')
                active[league] = latest
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError) as error:
            coverage_errors.append(f'{league} Gameday incident reporting: {type(error).__name__}')

    return active


def guardian_phase(state, dry, coverage_errors, *, deliver_alerts):
    if os.environ.get('GUARDIAN_ALERT_OWNER') != 'commissioner-v1':
        return None
    try:
        if deliver_alerts and os.environ.get('GUARDIAN_COVERAGE_RUNNER') == 'public-reporter-v1':
            from guardian_health_monitor import refresh
            coverage = refresh(api, datetime.now(timezone.utc), dry=dry)
        else:
            from guardian_health_monitor import decode, STATE
            coverage = decode(api(GUARDIAN, 'contents/' + STATE + '?ref=main'))
        validate_coverage(coverage, datetime.now(timezone.utc))
    except (OSError, RuntimeError, ValueError, KeyError, TypeError) as error:
        coverage_errors.append('Guardian coverage: ' + str(error))
        return None
    if deliver_alerts:
        try:
            report_missing_checks(coverage, state, dry, mail.deliver_once, save, mail.send_email)
            if os.environ.get('GUARDIAN_BASIC_OWNER') == 'public-basic-v1' or coverage.get('checkScope') == 'public basic fallback':
                from guardian_basic import report
                from guardian_phone import send_for_pending
                token = os.environ.get('CHI_SITE_SERVICE_TOKEN', '')
                phone = (lambda pending, now: send_for_pending(pending, now, token)) if token else None
                report(api, datetime.now(timezone.utc), state, dry, mail.deliver_once, save, mail.send_email,
                       phone=phone)
        except (OSError, RuntimeError, ValueError, KeyError, TypeError) as error:
            coverage_errors.append('Guardian incident delivery: ' + type(error).__name__)
    return coverage


def routine_candidate(repo, run, failed, codes=None):
    # Only the new read-only Pages verification. A writer, rebuild or safety
    # failure never qualifies on the basis of this shared workflow filename.
    if repo == DAILY_REPO and run.get('path') == GM_DASHBOARD_DEPLOY_PATH:
        return (run.get('head_branch') == 'main' and run.get('event') == 'workflow_dispatch'
                and run.get('conclusion') == 'failure'
                and run.get('name') == 'Verify GM Dashboard on Pages'
                and failed == ['verify: Run python3 scripts/verify_ext_pages.py --war'])
    if repo == GUARDIAN and run.get('path') == INVESTIGATION_PATH:
        return (run.get('event') == 'workflow_dispatch' and run.get('head_branch') == 'main'
                and run.get('conclusion') == 'failure' and codes == {'investigate': DOWNLOAD_OUTAGE}
                and failed == ['investigate: Investigate offline and prepare a private candidate'])
    if (run.get('event') != ('push' if repo == GUARDIAN else 'schedule') or run.get('head_branch') != 'main'
            or run.get('conclusion') != 'failure' or len(failed) != 1):
        return False
    gm = {'TheMathNinja/ADL-GM-Dashboard', 'TheMathNinja/FAFL-GM-Dashboard'}
    path = run.get('path')
    if repo == 'TheMathNinja/ADL-GM-Dashboard' and path == '.github/workflows/refresh_chi_play_probability.yml':
        return failed == ['refresh: Refresh the private snapshot']
    if repo in gm:
        return {
            '.github/workflows/check_ext_rosters.yml': 'compare: Run python3 scripts/check_ext_rosters.py',
            '.github/workflows/refresh_matchup_editorial.yml': 'refresh: Refresh official Game of the Week and archived stakes',
            '.github/workflows/refresh_player_photos.yml': 'photos: Refresh ownership-independent official NFL catalog',
        }.get(path) == failed[0]
    return (repo == GUARDIAN and path == '.github/workflows/model_contract_preflight.yml'
            and failed[0] == 'compatibility: Build the current model without publishing or modifying league data')


def routine_summary(repo, item):
    """Only reviewed descriptions go to the owner. Job logs stay private."""
    step = item['failed_steps'][0]
    league = 'FAFL' if repo.endswith('/FAFL-GM-Dashboard') else 'ADL'
    if repo == DAILY_REPO and step == 'refresh: Refresh the private snapshot':
        cause = item.get('cause_codes', {}).get('refresh')
        reasons = {
            fingerprint(['RuntimeError: Shared rollover did not verify full player coverage']):
                'The new week’s check could not confirm that every targeted player was included.',
            fingerprint(['RuntimeError: Shared publication is stale or inconsistent']):
                'The saved injury data was out of date or the two shared views disagreed.',
            fingerprint(['RuntimeError: Shared publication target set mismatch']):
                'The published player list differed from the official target list.',
        }
        return ('ADL and FAFL • CHI injury and play probabilities',
                reasons.get(cause, 'The latest shared injury update could not be verified.'),
                'Check official injury reports before relying on play probabilities for a lineup decision. No manual refresh is requested.')
    return {
        'compare: Run python3 scripts/check_ext_rosters.py':
            ('ADL • EXT Calculator roster check','Roster and contract data may be out of date.',
             'Confirm the contract in MFL before using the calculator.'),
        'verify: Run python3 scripts/verify_ext_pages.py --war':
            ('ADL • EXT and War Room publication','The published boards could not be verified.',
             'Confirm rosters and draft picks in MFL before relying on these boards.'),
        'refresh: Refresh official Game of the Week and archived stakes':
            (league+' • Game of the Week','The matchup selection or stakes may be outdated.',
             'No action needed unless you are using the matchup summary.'),
        'photos: Refresh ownership-independent official NFL catalog':
            (league+' • Player photos','Player photos may be outdated.','No action needed.'),
        'compatibility: Build the current model without publishing or modifying league data':
            ('Guardian • Model compatibility','The model build check failed before publication.',
             'Use the last verified model until the check passes.'),
        'investigate: Investigate offline and prepare a private candidate':
            ('Guardian • Automatic repair investigation','The investigation download failed.',
             'The original issue still needs separate verification.'),
    }.get(step,(league+' • Scheduled check','Completion could not be confirmed.','See the run details below.'))


def routine_digest(state, batch, now, dry, errors):
    local = now.astimezone(ZoneInfo('America/New_York'))
    cutoff = local.replace(hour=9, minute=0, second=0, microsecond=0)
    key = 'routine:' + str(local.date())
    prior = state.get('routine_delivery', {})
    receipt = state.get('delivery_receipts', {}).get(prior.get('key'), {})
    if receipt.get('status') in ('sending', 'uncertain', 'partial'):
        errors.append('Routine digest requires delivery reconciliation')
        return
    if local < cutoff or state.get('delivery_receipts', {}).get(key, {}).get('status') == 'accepted':
        return
    due = {k:v for k,v in batch.items() if k not in state['sent'] and k not in state['checked']
           and gameday_time(v['failed_at']) <= cutoff - timedelta(minutes=75)}
    if not due or dry:
        return
    topics = {routine_summary(k.split(':')[0], v)[0] for k,v in due.items()}
    topic = next(iter(topics)) if len(topics) == 1 else f'{len(topics)} routine checks'
    subject = f'[League automation] {topic} — recovery unconfirmed on {local.date()}'
    lines = ['These checks were still unverified at the morning review. Times are Eastern.']
    grouped = {}
    for k,v in sorted(due.items()):
        cause = v.get('cause_codes', {}).get(v['failed_steps'][0].split(': ', 1)[0])
        identity = (v.get('incident_key'), v['failed_steps'][0], cause)
        group = identity if identity[0] and cause and cause != 'unclassified' else k
        grouped.setdefault(group, []).append((k,v))
    # Summarize only already-due routine entries. Leave all delivery keys,
    # member links, eligibility, escalation and verification independent.
    markers = {fingerprint([f'mfl_budget.CoordinationError: MFL {reason}; request withheld']): reason
               for reason in ('coordinator unavailable', 'permit deadline exceeded')}
    windows = {}
    for member_key, item in sorted(due.items(), key=lambda pair: gameday_time(pair[1]['failed_at'])):
        job = item['failed_steps'][0].split(': ', 1)[0]
        code = item.get('cause_codes', {}).get(job)
        when = gameday_time(item['failed_at']).astimezone(timezone.utc)
        if code in markers and when:
            periods = windows.setdefault(code, [])
            if not periods or when - periods[-1][0] > timedelta(minutes=15):
                periods.append((when, set()))
            periods[-1][1].add((member_key.split(':')[0], item['failed_steps'][0]))
    for code, periods in windows.items():
        for start, checks in periods:
            if len(checks) > 1:
                lines.append(f"{len(checks)} checks reported the same MFL coordinator error "
                             f"({markers[code]}) within 15 minutes of {start:%Y-%m-%d %H:%M UTC}.")
    sections = {}
    for members in grouped.values():
        k,v = max(members, key=lambda pair: gameday_time(pair[1]['failed_at']))
        repo, number, attempt = k.split(':')
        title, problem, action = routine_summary(repo, v)
        when = gameday_time(v['failed_at']).astimezone(local.tzinfo)
        count = len(members)
        details = sections.setdefault((title, action), [])
        timing = '1 failed run' if count == 1 else f'{count} failed runs, latest'
        details.extend(['', problem, f'{timing} on {when:%b %d at %I:%M %p} ET.'])
        reason = markers.get(v.get('cause_codes', {}).get('compare'))
        if reason:
            details.append(f'MFL {reason}. The next scheduled comparison will try again.')
        details.append(f'https://github.com/{repo}/actions/runs/{number}/attempts/{attempt}')
    if all(entry.get('repair_disposition') == 'no_safe_retry' for entry in due.values()):
        lines.append('The reporter could not safely rerun this work.')
    for (title, action), details in sections.items():
        lines.extend(['', title, action, *details])
    state['routine_delivery'] = {'key':key, 'members':sorted(due)}
    def persist():
        record = state['delivery_receipts'][key]
        if record['status'] == 'accepted':
            for k,v in due.items():
                state['sent'][k] = dict(v, subject=subject, sent_at=record['accepted_at'], digest=key)
        save(state)
    try:
        mail.deliver_once(state, key, lambda: mail.send_email(subject, '\n'.join(lines), key), persist)
    except Exception as exc:
        errors.append(key + ': ' + type(exc).__name__)


def main():
    COMPLETED_JOB_EVIDENCE.clear()
    API_BACKOFF_UNTIL.clear()
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--deadlines', action='store_true')
    parser.add_argument('--verify-coverage', action='store_true')
    phases = parser.add_mutually_exclusive_group()
    phases.add_argument('--guardian-only', action='store_true')
    phases.add_argument('--skip-guardian-delivery', action='store_true')
    args = parser.parse_args()
    if os.environ.get('WEEKLY_REPORT_EMAIL_TO') != OWNER:
        raise ValueError('Failure reports must be addressed only to ' + OWNER)
    if args.verify_coverage:
        # Read the original attempts, not a later successful retry. Never send
        # or acknowledge emails while checking access to failure evidence.
        for repo, number in [(DAILY_REPO,43199358490),('TheMathNinja/FAFL-GM-Dashboard',44665296259),
                             (COMMISSIONER,42471397260),(GUARDIAN,43193643494)]:
            run = api(repo,f'actions/runs/{number}/attempts/1')
            evidence = jobs(repo,run)
            if not failures(run,evidence):
                raise RuntimeError('Required failure evidence missing: '+repo+'/'+str(number))
            print('Verified failure coverage: '+repo+'/'+str(number))
        return
    state = mail.document(os.environ['GITHUB_REPOSITORY'], STATE_PATH) or {'sent': {}, 'checked': {}}
    if args.dry_run:
        state = copy.deepcopy(state)
    state.setdefault('checked', {})
    original = copy.deepcopy(state)
    histories={}
    syntax_queue=[]
    coverage_errors=[]
    if args.guardian_only:
        guardian_phase(state, args.dry_run, coverage_errors, deliver_alerts=True)
        if coverage_errors:
            raise RuntimeError('; '.join(coverage_errors))
        return  # The independent ordinary reporter receipt cannot be stamped here.
    now = datetime.now(timezone.utc)
    live_window = inspect_gameday('ADL', {}, now) is not None
    if live_window or (args.deadlines and not args.dry_run and now.month in (9,10,11,12,1)):
        # Pregame recovery uses small existing health receipts. Keep failures
        # of this extra off-hours read separate from critical live alerts.
        warnings = []
        receipts = read_gameday_incidents(coverage_errors if live_window else warnings)
        for warning in warnings:
            print('::warning::'+warning)
        check_gameday_direct(state, args.dry_run, receipts, coverage_errors, now=now)
    if os.environ.get('MFL_POTENTIAL_WARNING') == 'true':
        try:
            from mfl_potential_warning import report_warning
            report_warning(state, args.dry_run, mail.document, mail.deliver_once, save, mail.send_email)
        except (OSError, RuntimeError, ValueError, KeyError, TypeError) as error:
            coverage_errors.append('MFL potential warning delivery: ' + type(error).__name__)
    shared_coverage = guardian_phase(state, args.dry_run, coverage_errors,
                                     deliver_alerts=not args.skip_guardian_delivery)
    if args.skip_guardian_delivery and os.environ.get('GUARDIAN_SAFETY_PHASE_OUTCOME') == 'failure':
        coverage_errors.append('Guardian safety phase did not complete')
    if (args.deadlines and not args.dry_run and shared_coverage
            and os.environ.get('GUARDIAN_COVERAGE_RUNNER') == 'public-reporter-v1'
            and os.environ.get('GITHUB_REPOSITORY') == COMMISSIONER):
        from mfl_pregame_archive import capture
        try:
            count = capture(shared_coverage, datetime.now(timezone.utc),
                            lambda *a, **kw: mail.get_json(*a, timeout=8, **kw))
            if count:
                print(f'MFL pregame archive: {count} verified slot(s) stored.')
        except (OSError, http.client.HTTPException, RuntimeError, KeyError, ValueError, TypeError) as error:
            print(f'::warning::MFL pregame archive could not verify this slot ({type(error).__name__}).')
    if os.environ.get('ACTIONS_BUDGET_MONITOR') == 'true':
        try:
            from actions_budget import review
            from guardian_health_monitor import stamp
            budget = review(api, datetime.now(timezone.utc), dry=args.dry_run)
            unavailable_since = budget.get('billing', {}).get('firstUnavailableAt')
            if unavailable_since and datetime.now(timezone.utc) - stamp(unavailable_since) >= timedelta(hours=6):
                key = 'actions-budget-access:' + unavailable_since
                subject = '[League automation] Budget billing access needs attention'
                body = ('The budget monitor has been unable to verify GitHub billing for at least six hours. '
                        'Please check the ACTIONS_BILLING_TOKEN expiry and Plan read permission, and review GitHub billing manually. '
                        'No balance is being reported as current. Guardian protection and missed-check alerts are unchanged. '
                        'One notice for this unresolved access issue.')
                if not args.dry_run and key not in state['sent']:
                    mail.deliver_once(state, key, lambda: mail.send_email(subject, body, key), lambda: save(state))
                    state['sent'][key] = {'subject': subject}
                    save(state)
            if budget.get('projectedMonthEnd') is not None and budget['projectedMonthEnd'] > budget['target']:
                key = 'actions-budget:' + budget['month']
                subject = '[League automation] Actions budget needs attention'
                body = ('Actions usage is above the reserved monthly target.\n'
                        f'Billing API usage: {budget["estimatedUsed"]} / {budget["allowance"]} Linux-equivalent minutes.\n'
                        f'Billing checked: {budget["billing"]["checkedAt"]}; GitHub reporting may lag.\n'
                        f'Projected month end: {budget["projectedMonthEnd"]} minutes.\n'
                        f'Unmeasured scheduled workflows: {len(budget["planProjection"]["unmeasuredScheduledWorkflows"])}.\n'
                        'The forward estimate uses measured rounded runtimes where available and explicit reserves otherwise; additional demand can increase it.\n'
                        'No spending limit or lineup protection was changed. One notice per billing month.')
                if not args.dry_run and key not in state['sent']:
                    mail.deliver_once(state, key, lambda: mail.send_email(subject, body, key), lambda: save(state))
                    state['sent'][key] = {'subject': subject}
                    save(state)
        except (OSError, RuntimeError, ValueError, KeyError, TypeError):
            # Financial telemetry is not evidence that lineup protection failed.
            # Keep failure scanning and its independent health receipt available.
            print('::warning::Actions budget estimate unavailable; check GitHub billing directly')
    if os.environ.get('CHI_SYNC_REQUEST_MONITOR') == 'true':
        try:
            from chi_sync_request_monitor import review as review_sync
            def report_sync(request):
                key = 'chi-sync-request:' + request['episode']
                if key in state['sent']:
                    return
                subject = '[CHI Tools needs attention] Requested refresh did not complete'
                body = ('Your requested private MFL/model refresh has not been verified within 25 minutes. '
                        'CHI Tools may show cached data; please inspect it before making a decision. '
                        'Guardian lineup protection is separate and unchanged. '
                        'One notice per unresolved refresh episode. No roster changes were made.')
                if not args.dry_run:
                    mail.deliver_once(state, key, lambda: mail.send_email(subject, body, key), lambda: save(state))
                    state['sent'][key] = {'subject': subject}
                    save(state)
            review_sync(api, datetime.now(timezone.utc), args.dry_run, report_sync)
        except (OSError, RuntimeError, ValueError, KeyError, TypeError) as error:
            status = getattr(error, 'code', None)
            detail = f'HTTP {status}' if isinstance(status, int) else type(error).__name__
            print(f'::warning::Private sync request monitor: {detail}')
            coverage_errors.append('Private sync request monitoring unavailable')
    private_since = os.environ.get('PRIVATE_FAILURE_REPORTING_SINCE','')
    forecast_request = None
    if args.deadlines and not args.dry_run and os.environ.get('CHI_FORECAST_REQUEST_MONITOR') == 'true':
        try:
            from lineup_publication import review as review_lineup
            def report_lineup(week, leagues, phase):
                key = 'chi-lineup-2026:' + str(week) + ':' + state['lineup_publication']['opened']
                if key in state['sent']:
                    return
                problem = 'verification unavailable' if phase == 'unavailable' else 'forecasts missing or incomplete'
                subject = f'[CHI Tools] Lineup Pro — Week {week} {problem}'
                body = (f'Week {week} lineup projections remain unverified for {", ".join(leagues)}. '
                        f'Weekly report job status: {phase}. Injury probabilities are checked separately.\n'
                        'Check Weekly Projections before relying on forecast points. You can still edit your lineup.\n'
                        'https://chi-team-tools.fili-mikey.chatgpt.site/lineup-pro')
                mail.deliver_once(state, key, lambda: mail.send_email(subject, body, key), lambda: save(state))
                state['sent'][key] = {'subject':subject}
                save(state)
            review_lineup(state, datetime.now(timezone.utc), report_lineup)
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, ImportError, smtplib.SMTPException):
            coverage_errors.append('Lineup Pro publication monitoring unavailable')
    if os.environ.get('CHI_FORECAST_REQUEST_MONITOR') == 'true':
        try:
            from forecast_request_monitor import review as review_forecast
            def report_forecast(request):
                key = 'chi-forecast:' + request['episode']
                if key in state['sent']:
                    return
                subject = f'[CHI Tools needs attention] Week {request["week"] + 1} personal forecast and acquisition verification incomplete'
                body = (f'Personal forecasts and matching acquisition values through Week {request["week"]} '
                        'have not been verified within their required deadline, or their verifier did not start.\n'
                        'Please review CHI Tools manually. Guardian continues checking lineups and will not use unverified acquisition values.\n'
                        'This unresolved episode will not send repeated emails. No lineup or accounting entries were changed.')
                if not args.dry_run:
                    mail.deliver_once(state, key, lambda: mail.send_email(subject, body, key), lambda: save(state))
                    state['sent'][key] = {'subject': subject}
                    save(state)
            forecast_request = review_forecast(api, datetime.now(timezone.utc), args.dry_run, report_forecast)
        except (OSError, RuntimeError, ValueError, KeyError, TypeError):
            coverage_errors.append('Private forecast request monitoring unavailable')
    if (not args.dry_run and args.skip_guardian_delivery and
            os.environ.get('GITHUB_REPOSITORY') == COMMISSIONER and
            os.environ.get('GITHUB_REF') == 'refs/heads/main' and
            os.environ.get('PRIVATE_REPORT_TOKEN')):
        try:
            from hourly_investigation import backstop, request_scan, SCAN
            scans = api(COMMISSIONER, f'actions/workflows/{SCAN}/runs?branch=main&per_page=10')
            backstop(state, datetime.now(timezone.utc), scans['workflow_runs'], save, request_scan)
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, ImportError):
            print('::warning::Hourly backstop unavailable; keep normal reporting active.')
    repositories = REPOS + ([GUARDIAN] if private_since else [])
    account_coverage = os.environ.get('ACCOUNT_FAILURE_COVERAGE') == 'true'
    if account_coverage:
        try:
            from account_failure_coverage import repositories as account_repositories
            discovered = account_repositories(mail.get_json)
            repositories = list(dict.fromkeys(repositories + [GUARDIAN] + discovered))
            state['accountCoverage'] = {'schema': 1, 'repositories': repositories,
                                       'checkedAt': datetime.now(timezone.utc).isoformat()}
        except (OSError, RuntimeError, ValueError, KeyError, TypeError):
            coverage_errors.append('Account repository discovery unavailable')
    ordered = sorted(repositories, key=lambda r: 0 if r == GUARDIAN else 1 if r == COMMISSIONER else 2)
    passes = [(repo, False) for repo in ordered]
    if COMMISSIONER in ordered:
        passes.append((COMMISSIONER, True))
    # A long scan can cross the notification deadline between the private
    # audit and its parent. Evaluate both against the same clock so the
    # child can own delivery before the parent is considered.
    routine_batch = {}
    permit_groups = {}
    deferred_children = set()
    audit_scan_time = datetime.now(timezone.utc)
    for repo, watchdog_only in passes:
        try:
            if watchdog_only and repo not in histories:
                continue
            history = histories[repo] if watchdog_only else list(runs(repo))
        except (OSError, RuntimeError, ValueError, KeyError) as error:
            cause = error.__cause__ or error
            status = cause.code if isinstance(cause, urllib.error.HTTPError) else 'unknown'
            print(f'History unavailable for {repo}: {type(cause).__name__}, HTTP {status}')
            coverage_errors.append(repo)
            continue  # A private API outage must not stop public failure reporting.
        if repo == GUARDIAN:
            for run in history:
                run['_private_report'] = True
                if forecast_request and forecast_request.get('status') == 'verified' and str(run['id']) in forecast_request.get('managedRuns', {}):
                    completed_at = datetime.fromisoformat(forecast_request['verifiedAt'].replace('Z', '+00:00'))
                    if (datetime.fromisoformat(run['created_at'].replace('Z', '+00:00')) <= completed_at <=
                            datetime.fromisoformat(run['updated_at'].replace('Z', '+00:00'))):
                        run['_forecast_verified'] = True
            history = [run for run in history if run['updated_at'] >= private_since]
        elif repo == COMMISSIONER and private_since:
            for run in history:
                run['_audit_report'] = run['updated_at'] >= private_since
        if account_coverage:
            for run in history:
                if not production(run):
                    run['_account_report'] = True
        histories[repo]=history
        successes = recent_successes(state, repo, history)
        for latest in reversed(history):
            if independently_monitored(repo, latest):
                continue
            is_watchdog = repo == COMMISSIONER and PurePosixPath(latest.get('path', '')).name == 'dashboard_watchdog.yml'
            if is_watchdog != watchdog_only:
                continue  # Report underlying child and parent components first.
            impact = production(latest)
            if not impact:
                continue
            if (latest.get('_account_report') and latest.get('conclusion') not in BAD
                    and latest.get('run_attempt', 1) == 1):
                continue  # Keep green metadata for recovery; do not fetch its jobs unnecessarily.
            # Inspect earlier attempts; suppress only evidence-backed recoveries.
            for attempt in range(1, latest.get('run_attempt', 1) + 1):
                key = f'{repo}:{latest["id"]}:{attempt}'
                if key in state['checked']:
                    continue
                if f"{latest['id']}:{attempt}" in successes and key not in state['sent']:
                    continue
                if key in state['sent']:
                    entry = state['sent'][key]
                    if not entry.get('resolved_at') and any(
                            item.get('conclusion') == 'success' and item.get('path') == latest.get('path')
                            and item.get('updated_at', '') > entry.get('failed_at', '')
                            and recovery_scope(repo, item) == recovery_scope(repo, latest) for item in history):
                        try:
                            sent_run = latest if attempt == latest.get('run_attempt', 1) else api(
                                repo, f'actions/runs/{latest["id"]}/attempts/{attempt}')
                            recovery = reconcile_delivered_failure(repo, sent_run, history, entry)
                            if recovery:
                                original_jobs = jobs(repo, sent_run) if cancelled_pages_run(sent_run) else ()
                                remember_recovery(state, repo, sent_run, recovery, entry.get('failed_steps', []),
                                                  original_jobs)
                        except (OSError, RuntimeError, ValueError, KeyError, TypeError):
                            pass  # Retry ledger reconciliation when exact evidence is available.
                    if (not entry.get('resolved_at') and cancelled_pages_run(latest)
                            and attempt == latest.get('run_attempt', 1)):
                        try:
                            published = completed_pages_before_cancel(repo, latest, jobs(repo, latest))
                        except (OSError, RuntimeError, ValueError, KeyError, TypeError):
                            published = None
                        if published:
                            entry.update(resolved_at=published['updated_at'], recovery_url=published['html_url'])
                    continue
                run = latest if attempt == latest.get('run_attempt', 1) else api(repo, f'actions/runs/{latest["id"]}/attempts/{attempt}')
                if repo == GUARDIAN:
                    run['_private_report'] = True
                elif repo == COMMISSIONER and private_since:
                    run['_audit_report'] = run['updated_at'] >= private_since
                if latest.get('_account_report'):
                    run['_account_report'] = True
                if run['status'] != 'completed':
                    continue
                if fafl_repair.owns_retry(state, repo, run):
                    continue  # The original incident owns this exact retry's result.
                if (args.deadlines and run.get('path') == '.github/workflows/' + bonus_watch.WORKFLOW
                        and run.get('head_branch') == 'main'
                        and ' \u00b7 official \u00b7 source manual \u00b7 ' in (run.get('display_title') or '')
                        and any(k.startswith(f'bonus-mfl:{repo}:') and any(
                            timedelta(0) <= gameday_time(run['created_at']) - gameday_time(attempt) <= timedelta(minutes=5)
                            for attempt in rec.get('attempts', ()))
                            for k, rec in state.get('bonus_mfl_recovery', {}).items())):
                    continue  # A bounded missing-entry repair owns notification at its deadline.
                if args.deadlines and preliminary_deadline_owns_run(repo, run):
                    continue  # The league/week receipt watchdog owns this production outcome.
                linked_audit = (repo, PurePosixPath(run.get('path', '')).name) in {
                    (GUARDIAN, 'league-audit.yml'), (COMMISSIONER, 'automation-preflight.yml')}
                if (args.skip_guardian_delivery and not args.dry_run and
                        os.getenv('GITHUB_REPOSITORY')==COMMISSIONER and os.getenv('GITHUB_REF')=='refs/heads/main'
                        and os.getenv('PRIVATE_REPORT_TOKEN') and repo in (DAILY_REPO,FAFL_REPO)
                        and run.get('path')=='.github/workflows/live_bonus_watch.yml'):
                    try:
                        import syntax_release
                        check_time=datetime.now(timezone.utc)
                        repair_record=syntax_release.review(repo,run,state,api,jobs,syntax_queue,check_time)
                        if repair_record:
                            if repair_record.get('published'):
                                result=verify_watch_publication('ADL' if repo==DAILY_REPO else 'FAFL',
                                    dict(run,updated_at=repair_record['verified_at']),check_time)
                                if result and result[0]=='recovered':
                                    state['checked'][key]='Verified live publication after syntax repair '+repair_record['published']
                            continue
                    except (OSError,RuntimeError,ValueError,TypeError,KeyError,ImportError,subprocess.SubprocessError):
                        print('::warning::Syntax repair unverified. Retaining normal alert path.')
                if notification_pending(repo, run, audit_scan_time if linked_audit else datetime.now(timezone.utc)):
                    continue  # Leave unacknowledged for the next periodic scan.
                if str(run['id']) == os.environ.get('GITHUB_RUN_ID') and repo == os.environ['GITHUB_REPOSITORY']:
                    continue
                # A superseded cancellation does not imply an outstanding missed
                # dependency when the same workflow already completed afterward.
                later = next((r for r in history if r.get('conclusion')=='success' and r['updated_at']>run['updated_at'] and incident_scope(repo,r)==incident_scope(repo,run)),None)
                if recovered_watchdog(repo, run, later):
                    state['checked'][key] = 'watchdog superseded by verified same-day checks: ' + later['html_url']
                    continue
                try:
                    job_list = jobs(repo, run)
                except (OSError, RuntimeError, ValueError, KeyError, TypeError) as error:
                    coverage_errors.append(f'{key}: job evidence unavailable ({type(error).__name__})')
                    continue  # Leave this attempt unacknowledged and scan the rest.
                if shared_coverage and repo == COMMISSIONER and owned_basic_failure(run, job_list, shared_coverage):
                    continue  # The durable missed-check incident owns this exact read-only failure.
                assessor_wait = (assessor_startup_disposition(run, job_list, shared_coverage, datetime.now(timezone.utc))
                                 if repo == GUARDIAN else None)
                if assessor_wait == 'verified':
                    state['checked'][key] = 'fresh public coverage assessment verified both leagues'
                    continue
                if assessor_wait == 'pending':
                    continue
                if run.get('_account_report'):
                    from account_failure_coverage import recovered_live_watch_cancellation
                    if recovered_live_watch_cancellation(repo, run, job_list, api, datetime.now(timezone.utc)):
                        state['checked'][key] = 'cancelled queued live watch; newer fresh publication verified'
                        continue
                if shared_coverage and repo == GUARDIAN and (
                        owned_startup_failure(run, job_list, shared_coverage)
                        or covered_access_failure(run, job_list, None, shared_coverage, state['sent'])):
                    # Keep re-evaluating; the durable coverage incident owns delivery.
                    continue
                pickup_only = False
                if shared_coverage and repo == GUARDIAN and PurePosixPath(run.get('path', '')).name in ('guardian.yml', 'initial-lineup.yml'):
                    mode = 'monitor' if PurePosixPath(run['path']).name == 'guardian.yml' else 'initial'
                    try:
                        value = api(repo, f'contents/data/audits/{run["id"]}-{run.get("run_attempt", 1)}-{mode}.json?ref=main')
                        audit = json.loads(base64.b64decode(value['content']))
                        pickup_only = pickup_value_failure(run, audit)
                        if (owned_check_failure(run, job_list, audit, shared_coverage)
                                or covered_access_failure(run, job_list, audit, shared_coverage, state['sent'])):
                            # No permanent acknowledgement: keep evaluating until the
                            # shared owner has delivered or the gap has recovered.
                            continue
                    except (OSError, RuntimeError, ValueError, KeyError, TypeError):
                        pass  # Unknown evidence must not suppress a real failure.
                if delivered_guardian_roster_warning(repo, run, job_list):
                    state['checked'][key] = 'roster needs attention; exact-run warning delivery verified'
                    continue
                rebuild = None
                rebuild_steps = failures(run, job_list)
                if (repo == fafl_repair.REPO and run.get('path') == fafl_repair.PATH
                        and len(rebuild_steps) == 1 and rebuild_steps[0] in fafl_repair.FAILURES):
                    proof = failure_evidence(repo, run, job_list)
                    if proof[1].get('rebuild') in fafl_repair.FAILURES[rebuild_steps[0]]:
                        rebuild = proof
                if rebuild:
                    for candidate in history:
                        if (candidate.get('path') != fafl_repair.PATH or candidate.get('conclusion') != 'success'
                                or candidate.get('updated_at', '') <= run['updated_at']):
                            continue
                        try:
                            if fafl_repair.verified_rebuild(run, candidate, jobs(repo, candidate), api, gameday_time):
                                state['checked'][key] = 'verified FAFL rebuild and Pages publication: ' + candidate['html_url']
                                break
                        except (OSError, RuntimeError, ValueError, KeyError):
                            continue
                    if key in state['checked']:
                        continue
                mail_replacement, mail_wait = weekly_mail_replacement(
                    repo, run, job_list, history, datetime.now(timezone.utc),
                    repair_state=None if args.dry_run else state)
                if mail_replacement:
                    state['checked'][key] = 'verified replacement weekly mail delivery: ' + mail_replacement['html_url']
                    continue
                if mail_wait == 'pending':
                    continue
                fafl_wait = None
                if fafl_unstarted_rebuild(repo, run, job_list):
                    deployed = fafl_cancelled_rebuild_replacement(repo, run, history)
                    if deployed:
                        state['checked'][key] = 'verified replacement FAFL rebuild and Pages deploy: ' + deployed['html_url']
                        continue
                    if datetime.now(timezone.utc) < gameday_time(run['updated_at']) + FAFL_REBUILD_REPLACEMENT_GRACE:
                        continue
                    fafl_wait = 'retry_deadline'
                recovery = None if rebuild or assessor_wait or fafl_wait or mail_wait else verified_recovery(repo, run, job_list, history)
                if recovery:
                    remember_recovery(state, repo, run, recovery, failures(run, job_list), job_list)
                    state['checked'][key] = 'resolved before notification; verified recovery: ' + recovery['html_url']
                    continue
                if office_recovery_pending(repo, run, job_list, datetime.now(timezone.utc)):
                    continue
                if (unstarted_commissioner_dashboard_push(repo, run, job_list)
                        and datetime.now(timezone.utc) - gameday_time(run['updated_at']) < timedelta(minutes=30)
                        and any(candidate.get('status') in {'queued', 'pending', 'in_progress', 'waiting', 'requested'}
                                and commissioner_dashboard_push_replacement(repo, run, candidate)
                                for candidate in history)):
                    continue  # Observe the replacement without replaying a writer.
                gm_wait = gm_dashboard_cancellation_disposition(repo, run, job_list, datetime.now(timezone.utc))
                if gm_wait == 'pending':
                    continue  # Allow a same-mode replacement to start and finish; never dispatch it.
                if recovered_inactivity_startup(repo, run, job_list, later):
                    state['checked'][key] = 'startup failure superseded by verified live inactivity check: ' + later['html_url']
                    continue
                if cancelled_without_runner_after_same_day_success(run, job_list, history):
                    state['checked'][key] = 'cancelled before runner assignment; same-day watchdog already succeeded'
                    continue
                failed = failures(run, job_list)
                if dashboard_permit_recovered(repo, run, failed, later):
                    state['checked'][key] = 'Verified replacement dashboard and SalAdj reports: ' + later['html_url']
                    continue
                watchdog_evidence = watchdog_maintenance_evidence(repo, run, job_list) if failed else None
                if watchdog_evidence and set(watchdog_evidence[2]) <= covered_components(
                        state, watchdog_evidence[0], watchdog_evidence[1]):
                    failed = [line for line in failed if line != WATCHDOG_STEP]
                    if not failed:
                        state['checked'][key] = 'reported by exact maintenance components'
                        continue
                audit_parent = private_parent(run) if repo == GUARDIAN else None
                if audit_parent and failed:
                    parent_id,parent_attempt,kind = audit_parent
                    parent_key = f'{COMMISSIONER}:{parent_id}:{parent_attempt}'
                    previous = state['sent'].get(parent_key,{})
                    name,step = PRIVATE_PARENT_STEPS[kind]
                    if name+': '+step in previous.get('failed_steps',[]):
                        parent = dict(id=parent_id,run_attempt=parent_attempt,path='automation-preflight.yml')
                        parent_job = next((j for j in jobs(COMMISSIONER,parent) if j['name']==name),{})
                        if private_child_link(COMMISSIONER,parent,parent_job,step)==str(run['id']):
                            state['checked'][key]='reported by '+parent_key
                            continue
                if failed and repo == COMMISSIONER and PurePosixPath(run['path']).name == 'automation-preflight.yml':
                    by_name = {j['name']:j for j in job_list}
                    guardian_name, guardian_step = PRIVATE_PARENT_STEPS['guardian']
                    if ((str(run['id']), run.get('run_attempt',1)) in deferred_children
                            and guardian_name + ': ' + guardian_step in failed):
                        failed = [line for line in failed if line != guardian_name + ': ' + guardian_step]
                        if not failed:
                            continue
                    if pending_guardian_scan(run, by_name, failed, coverage_errors, audit_scan_time):
                        # No acknowledgement or receipt. The next scan retries
                        # private evidence, while coverage failure stays visible.
                        continue
                    failed = [line for line in failed if not delivered_private_child(state,repo,run,by_name,line)]
                    if not failed:
                        state['checked'][key]='reported by exact private audit child'
                        continue
                child = daily_child(run) if repo == COMMISSIONER else None
                if child and failed:
                    # An older reporter may already have delivered the parent incident.
                    parent_id, (_, name, step) = child
                    for key_parent, entry in state['sent'].items():
                        if (key_parent.startswith(f'{DAILY_REPO}:{parent_id}:') and
                                name + ': ' + step in entry.get('failed_steps', []) and
                                run['updated_at'] <= entry['failed_at']):
                            attempt_parent = int(key_parent.rsplit(':', 1)[1])
                            parent = dict(id=parent_id,run_attempt=attempt_parent,path='daily_adl_league_maintenance.yml')
                            try:
                                related = next((j for j in jobs(DAILY_REPO,parent) if j['name']==name),None)
                            except (RuntimeError, OSError):
                                related = None
                            if (related and related['started_at'] <= run['updated_at'] <= related['completed_at']
                                    and propagated_child(DAILY_REPO,parent,related,step)==str(run['id'])):
                                state['checked'][key]='reported by '+key_parent
                                break
                    if key in state['checked']:continue
                    # A watchdog can discover a completed parent before it appears
                    # in the reporter's workflow listing. Honor that exact receipt.
                    for entry in state['sent'].values():
                        if (entry.get('maintenance_parent') != child[0] or
                                child[1][1] not in entry.get('maintenance_components', {}) or
                                WATCHDOG_STEP not in entry.get('failed_steps', [])):
                            continue
                        parent = dict(id=int(child[0]), run_attempt=entry['maintenance_attempt'],
                                      path='daily_adl_league_maintenance.yml')
                        try:
                            related = next((j for j in jobs(DAILY_REPO, parent) if j['name'] == child[1][1]), {})
                        except (RuntimeError, OSError):
                            continue
                        if (related.get('started_at', '~') <= run['updated_at'] <= related.get('completed_at', '') and
                                propagated_child(DAILY_REPO, parent, related, child[1][2]) == str(run['id'])):
                            state['checked'][key] = 'reported by exact maintenance watchdog'
                            break
                    if key in state['checked']:continue
                if failed and repo == DAILY_REPO and 'daily_adl_league_maintenance.yml' in run['path']:
                    by_name = {j['name']:j for j in job_list}
                    covered = covered_components(state, run, job_list)
                    failed = [line for line in failed if line.partition(': ')[0] not in covered
                              and not delivered_child(state,repo,run,by_name,line)]
                    if not failed:
                        state['checked'][key]='reported by exact failed child'
                        continue
                if not failed:
                    # The reporter's own success and Pages builds from receipt
                    # commits must not create a perpetual state-commit/build loop.
                    if 'email_workflow_failures.yml' not in run.get('path', '') and run.get('name') != 'pages-build-deployment':
                        state['checked'][key] = run.get('conclusion')
                        if run.get('conclusion') == 'success' and run.get('updated_at') and job_list:
                            successes[f"{run['id']}:{attempt}"] = run['updated_at']
                    continue
                incident = incident_key(repo, run)
                replacement = correction_poll_replacement(repo, run, history, datetime.now(timezone.utc))
                if replacement == 'pending':
                    continue  # The existing production polling cadence supplies the replacement.
                if replacement:
                    state['checked'][key] = f'verified later production correction poll {replacement}'
                    continue
                codes, diagnoses = rebuild or failure_evidence(repo, run, job_list)
                value_job = acquisition_job(run) if repo == GUARDIAN else None
                if (value_job and failed == [value_job + ': ' + LIVE_INPUT_STEP]
                        and codes.get(value_job) == 'postseason-matchup-missing'):
                    check = monitor_after_rollover(run, history, audit_scan_time)
                    if check:
                        state['checked'][key] = 'resolved before notification; verified recovery: ' + check['html_url']
                        continue
                    ended = gameday_time(run['updated_at'])
                    if ended.weekday() == 1 and ended.hour < 9 and ended <= audit_scan_time < ended + timedelta(minutes=60):
                        if audit_parent:
                            deferred_children.add((audit_parent[0],audit_parent[1]))
                        continue
                if (value_job and failed == [value_job + ': ' + ACQUISITION_STEP]
                        and codes.get(value_job) in STALE_VALUES):
                    # The existing private worker owns rebuilds. Check both read-only
                    # audit paths for an actual matching-values pass before mailing.
                    verified = acquisition_passed(history, run['updated_at'], datetime.now(timezone.utc).isoformat())
                    if verified:
                        state['checked'][key] = 'resolved before notification; verified recovery: ' + verified['html_url']
                        continue
                if watch_read_pending(repo, run, failed, diagnoses, datetime.now(timezone.utc)):
                    continue  # Leave open for the next hourly live check. Never replay delivery.
                if pages_service_recovery_pending(run, failed, diagnoses, datetime.now(timezone.utc)):
                    continue  # Wait for publication evidence, not another dispatched deploy.
                live_repair = live_watch_read_recovery(repo, run, failed, diagnoses, datetime.now(timezone.utc))
                if live_repair and live_repair[0] == 'recovered':
                    state['checked'][key] = 'verified later live score publication at ' + live_repair[1]
                    continue
                if live_repair and live_repair[0] == 'pending':
                    continue  # Give the existing watch a chance to publish; do not dispatch a writer.
                owner = receipt_owner(forecast_request, state, run, failed, codes) if repo == GUARDIAN else False
                if value_job and failed == [value_job + ': ' + ACQUISITION_STEP]:
                    owner = forecast_owns_values(forecast_request, state, run, codes.get(value_job))
                if owner:
                    if owner == 'pending':
                        if audit_parent:
                            deferred_children.add((audit_parent[0],audit_parent[1]))
                        continue
                    failed = []  # Verified recovery or already notified. Preserve child linkage.
                    if owner == 'verified':
                        state['checked'][key] = 'verified both league cards and Guardian acquisition values'
                scope,failed = unreported_steps(state,repo,run,history,failed,codes)
                if not failed:
                    state['checked'].setdefault(key, 'duplicate notification for ' + incident)
                    # Retain exact child/parent attribution even when the child
                    # retry was covered by an earlier incident email.
                    if child or audit_parent:
                        record = {'failed_at':run['updated_at']}
                        if child:
                            record.update(daily_parent=child[0],daily_job=child[1][1])
                        if audit_parent:
                            record.update(audit_parent=audit_parent[0],audit_attempt=audit_parent[1],audit_kind=audit_parent[2])
                        state.setdefault('linked_reports',{})[key]=record
                    continue
                available = pending_delivery_steps(state,key,repo,run,history,failed,codes)
                if available != failed:
                    coverage_errors.append(key + ': related delivery requires review')
                    failed = available
                    if not failed:
                        continue  # Not delivered or acknowledged; keep the safety net visible.
                repair = (assessor_wait or mail_wait or fafl_wait or gm_wait or (live_repair[0] if live_repair else
                          repair_disposition(repo, run, history, datetime.now(timezone.utc))))
                if not (rebuild or assessor_wait or fafl_wait or mail_wait or watchdog_evidence):
                    confirmed = final_recovery_check(repo, run, job_list)
                    if confirmed:
                        state['checked'][key] = 'verified before delivery: ' + confirmed['html_url']
                        continue
                if rebuild and args.deadlines and failed == rebuild_steps:
                    try:
                        retry = fafl_repair.consider_rebuild(state, repo, run, failed, diagnoses, datetime.now(timezone.utc),
                                                             dry=args.dry_run, read=api, dispatch=request_fafl_rebuild,
                                                             save=save, stamp=gameday_time)
                    except (OSError, RuntimeError, ValueError, KeyError) as error:
                        coverage_errors.append('FAFL rebuild repair receipt: ' + type(error).__name__)
                        retry = 'replay_unavailable'
                    repair = retry or repair
                if (args.deadlines and repair == 'no_safe_retry' and not args.dry_run
                        and failed == failures(run, job_list)):
                    try:
                        replay = consider_replay(state, repo, run, failed, diagnoses, datetime.now(timezone.utc),
                                                 dry_run=False, read=api, request=request_read_only_replay, save=save)
                    except (OSError, RuntimeError, ValueError) as error:
                        coverage_errors.append('Read-only repair receipt: ' + type(error).__name__)
                        replay = 'replay_unavailable'
                    repair = replay or repair
                if repair == 'pending':
                    continue  # Re-evaluate completed work and exact recovery on the next scan.
                routine_codes = None if any(j.get('conclusion') == 'skipped' for j in job_list) else codes
                if routine_investigation_pending(repo, run, failed, datetime.now(timezone.utc), routine_codes):
                    continue
                if child and DAILY_REPO in ordered:
                    group = permit_parent(run, failed, codes, datetime.now(timezone.utc))
                    if group:
                        # No acknowledgement here. Only an exact parent delivery can cover this child.
                        permit_groups.setdefault(group, {})[child[1][1]] = (failed[0], run['id'])
                        continue
                try:publication=correction_publication(repo,run)
                except (OSError,RuntimeError,ValueError,KeyError,TypeError):publication=None
                later_cycle = later_daily_cycle(repo, run, history)
                detail = impact
                if pickup_only and failed == ['guardian: Run npm run check']:
                    detail = ('FAFL delayed pickup could not verify matching acquisition values. '
                              'The ADL and FAFL lineup checks completed without errors. '
                              'Review the private CHI Tools values before making a pickup.')
                subject, body = message(repo, run, detail, failed, later, publication, later_cycle)
                body += '\n\nRecovery check: ' + {
                    'retry_unverified': 'a matching retry completed, but the failed work is still unverified.',
                    'retry_deadline': 'a matching retry did not verify recovery before the notification deadline.',
                    'coverage_receipt_deadline': 'No fresh public coverage assessment verified both ADL and FAFL within 30 minutes. Check Guardian coverage; this does not by itself establish that a required lineup check was missed.',
                    'no_safe_retry': 'no safe automatic replay was available; please review the failed checks.',
                    'replay_rejected': 'GitHub did not accept the reviewed read-only replay.',
                    'replay_unavailable': 'The reporter could not verify or record a safe read-only replay.',
                    'replay_limit': 'The read-only replay limit was reached; no additional replay was requested.',
                }[repair]
                observed = sorted(set(diagnoses.values()) - {'unclassified'})
                if observed:
                    body += '\nDiagnosis from the failed job logs: ' + ', '.join(observed) + '.'
                    body += '\n' + ' '.join(action for code, _, action in FAILURE_RULES if code in observed)
                body += recurring_failure_context(state, repo, run, failed, codes)
                if child:
                    body += f'\n\nDaily maintenance parent: https://github.com/{DAILY_REPO}/actions/runs/{child[0]}'
                if watchdog_evidence and WATCHDOG_STEP in failed:
                    body += (f"\n\nDaily maintenance parent: https://github.com/{DAILY_REPO}/actions/runs/{watchdog_evidence[0]['id']}"
                             + '\nUnresolved components: ' + ', '.join(
                                 f'{name}={status}' for name, status in watchdog_evidence[2].items()))
                affected={j['name']:j.get('conclusion') for j in job_list if j.get('conclusion') in BAD|{'skipped'}}
                skipped=[name for name,status in affected.items() if status=='skipped']
                if run.get('name') == 'Daily ADL League Maintenance':
                    passed = [j['name'] for j in job_list if j.get('conclusion') == 'success'
                              and not j['name'].startswith('Daily intent')]
                    if passed:body+='\n\nCompleted successfully: '+', '.join(passed)
                if repo == DAILY_REPO:
                    for component, (line, number) in permit_groups.get((str(run['id']), run.get('run_attempt', 1)), {}).items():
                        if any(f.startswith(component + ': ') for f in failed):
                            body += (f'\n\nMFL permit unavailable, request withheld — {line}'
                                     f'\nhttps://github.com/{COMMISSIONER}/actions/runs/{number}')
                if skipped:body+='\n\nSkipped jobs: '+', '.join(skipped)
                if (not child and not audit_parent and not skipped
                        and routine_candidate(repo, run, failed, codes)
                        and 'failure:' + key not in state.get('delivery_receipts', {})):
                    routine_batch[key] = dict(incident_key=incident, scope=scope, failed_steps=failed,
                                              cause_codes=codes, affected_jobs=affected,
                                              failed_at=run['updated_at'], repair_disposition=repair)
                    continue
                if args.dry_run:
                    print(body + '\n')
                else:
                    state.setdefault('delivery_incidents', {})[key] = {
                        'incident_key': incident, 'scope': scope, 'failed_steps': failed,
                        'cause_codes': codes, 'affected_jobs': affected, 'failed_at': run['updated_at']}
                    try:
                        mail.deliver_once(state, 'failure:' + key,
                                          lambda: mail.send_email(subject, body, 'failure:' + key),
                                          lambda: save(state))
                    except Exception as error:
                        # One uncertain delivery must not hide unrelated incidents.
                        # Do not acknowledge this incident or blindly replay SMTP.
                        coverage_errors.append(key + ': ' + type(error).__name__)
                        continue
                state['sent'][key] = {'sent_at': datetime.now(timezone.utc).isoformat(),
                                      'subject': subject, 'incident_key': incident, 'scope': scope,
                                      'failed_steps': failed, 'cause_codes':codes,'affected_jobs':affected,
                                      'failed_at':run['updated_at'], 'repair_disposition':repair,
                                      **({'diagnoses': diagnoses} if observed else {})}
                if child:
                    state['sent'][key].update(daily_parent=child[0],daily_job=child[1][1])
                if audit_parent:
                    state['sent'][key].update(audit_parent=audit_parent[0],audit_attempt=audit_parent[1],audit_kind=audit_parent[2])
                if watchdog_evidence and WATCHDOG_STEP in failed:
                    state['sent'][key].update(maintenance_parent=str(watchdog_evidence[0]['id']),
                        maintenance_attempt=watchdog_evidence[0].get('run_attempt', 1),
                        maintenance_components=watchdog_evidence[2])
                week_match=re.search(r'(weekly update|correction update) · Week (\d+)',run.get('display_title',''))
                if week_match:
                    local=datetime.fromisoformat(run['created_at'].replace('Z','+00:00')).astimezone(ZoneInfo('America/New_York'))
                    process='preliminary' if week_match[1]=='weekly update' else 'corrections'
                    day=local.date()+timedelta(days=int(process=='preliminary' and local.weekday()==0))
                    state['sent'][key]['delivery']=[repo,str(day),process,int(week_match[2])]
                if not args.dry_run:
                    save(state)
                    print('SMTP accepted failure report: ' + key)
    routine_digest(state, routine_batch, audit_scan_time, args.dry_run, coverage_errors)
    deliver_recovery_notices(state, args.dry_run, coverage_errors, audit_only=True)
    if args.deadlines:
        check_deadlines(state,args.dry_run,datetime.now(timezone.utc),histories,coverage_errors)
    if coverage_errors:
        if not args.dry_run and state != original:
            save(state)
        raise RuntimeError('Failure coverage unavailable; native notifications must remain enabled: '+', '.join(coverage_errors))
    if not args.dry_run:
        if args.deadlines:
            state.setdefault('automation_repair_enabled_at', datetime.now(timezone.utc).isoformat())
        state.setdefault('recovery_notices_since', now.isoformat())
        state['healthyAt'] = datetime.now(timezone.utc).isoformat()
        state['healthSchema'] = 1
        save(state)
        if syntax_queue:
            try:
                import syntax_release
                syntax_release.dispatch(syntax_queue[0],api)
            except (OSError,RuntimeError,ValueError,TypeError,KeyError,ImportError):
                print('::warning::Syntax dispatch uncertain; do not repeat.')
    if (args.deadlines and args.skip_guardian_delivery and not args.dry_run
            and os.getenv('GITHUB_REPOSITORY')==COMMISSIONER and os.getenv('GITHUB_REF')=='refs/heads/main'
            and os.getenv('CHI_FORECAST_REQUEST_MONITOR')=='true' and os.getenv('PRIVATE_REPORT_TOKEN')
            and os.getenv('CHI_SITE_SERVICE_TOKEN')):
        from value_dispatch import monitor as monitor_values
        monitor_values()
    print('Production failure scan complete.')


def routine_investigation_pending(repo, run, failed, now, codes=None):
    if acquisition_failure(repo, run, failed):
        # One hourly pass, a 30-minute build, and 15 minutes for scheduling.
        return now < gameday_time(run['updated_at']) + timedelta(minutes=105)
    # Give the hourly investigator one pass after automatic repairs. Never
    # extend the window on each scan or defer live / safety checks.
    return (run.get('event') in ('schedule', 'workflow_dispatch') and routine_candidate(repo, run, failed, codes)
            and now < gameday_time(run['updated_at']) + REPAIR_WINDOW)


def notification_pending(repo, run, now):
    if run.get('conclusion') not in BAD:
        return False
    delay = 10 if repo == GUARDIAN and PurePosixPath(run.get('path','')).name in {'guardian.yml','initial-lineup.yml'} else 15
    if weekly_preliminary_run(repo, run):
        delay = 60  # Let the weekly readiness poll retry a full publication before escalating.
    ended = datetime.fromisoformat(run['updated_at'].replace('Z','+00:00'))
    return now - ended < timedelta(minutes=delay)


def weekly_completion_delivery_recorded(state, process, league, receipt):
    key = mail.report_key(process, [{'league': league, 'receipt': receipt}])
    return bool(state.get('sent', {}).get(key, {}).get('sent_at')
                or state.get('delivery_receipts', {}).get(key, {}).get('status') == 'accepted')


def preliminary_receipt_verified(receipt, now):
    try:
        return (str(receipt.get('run_id', '')).isdigit()
                and int(receipt['run_id']) > 0
                and gameday_time(receipt['completed_at']) <= now)
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def verified_final_lineup(season, week):
    path = f'data/adl_final_lineup_outcomes/{season}-{week}.json'
    item = api(GUARDIAN, f'contents/{path}?ref=main', allow_missing=True)
    if item is None:
        return False
    receipt = json.loads(base64.b64decode(item['content']))
    return ((receipt.get('season'), receipt.get('week')) == (season, week)
            and (receipt.get('status'), receipt.get('delivery')) in {
                ('clean', 'not_needed'), ('findings', 'accepted'), ('findings', 'previously_delivered')})


def dispatch_final_lineup(week):
    url = f'https://api.github.com/repos/{COMMISSIONER}/actions/workflows/{FINAL_LINEUP_WORKFLOW}/dispatches'
    token = os.environ.get('PRIVATE_REPORT_TOKEN')
    if not token:
        return 'credential unavailable'
    request = urllib.request.Request(url, method='POST',
        data=json.dumps({'ref': 'main', 'inputs': {'final_review_week': str(week)}}).encode(),
        headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json',
                 'Accept': 'application/vnd.github+json', 'User-Agent': 'League-incident-reporter'})
    try:
        with urllib.request.urlopen(request, timeout=20):
            return 'requested'
    except urllib.error.HTTPError as error:
        return f'dispatch HTTP {error.code}'
    except (OSError, http.client.HTTPException):
        return 'dispatch unconfirmed'


def final_lineup_run_state(local, week):
    history = api(COMMISSIONER, f'actions/workflows/{FINAL_LINEUP_WORKFLOW}/runs?branch=main&per_page=20')['workflow_runs']
    title = f'{FINAL_LINEUP_RUN_PREFIX}{week}'
    tuesday = local.date() - timedelta(days=local.weekday() - 1)
    replacement = any(r.get('display_title') == title
                      and gameday_time(r['created_at']).astimezone(local.tzinfo).date() >= tuesday
                      for r in history)
    return replacement, any(r.get('status') != 'completed' for r in history)


def check_final_lineup(state, dry, now, local, season, week, overdue):
    # Week 12 and earlier in 2026 predate these receipts and have already been reviewed.
    if local.weekday() == 0 or not 1 <= week <= 17 or (season == 2026 and week <= 12):
        return
    key = f'final-lineup:{season}:{week}'
    if key in state['sent'] or verified_final_lineup(season, week):
        return
    repairs = state.setdefault('final_lineup_recovery', {})
    attempt = repairs.get(key)
    if attempt is None:
        replacement_exists, active = final_lineup_run_state(local, week)
        if dry:
            print(f'{key}: would track or request a review-only recovery')
            return
        # Save before dispatch so an ambiguous POST is never repeated.
        attempt = {'started_at': now.isoformat(), 'result': 'dispatch unconfirmed'}
        repairs[key] = attempt
        save(state)
        if replacement_exists or active:
            attempt['result'] = 'waiting for existing review'
        else:
            attempt['result'] = dispatch_final_lineup(week)
        save(state)
        return
    elapsed = now - gameday_time(attempt['started_at'])
    if attempt['result'] == 'waiting for existing review' and not dry and elapsed < FINAL_LINEUP_WAIT:
        replacement_exists, active = final_lineup_run_state(local, week)
        if not active and not replacement_exists:
            attempt.update(started_at=now.isoformat(), result='dispatch unconfirmed')
            save(state)
            attempt['result'] = dispatch_final_lineup(week)
            save(state)
            return
    if elapsed >= FINAL_LINEUP_WAIT:
        overdue(COMMISSIONER, f'Week {week} final lineup review',
                f'No verified final lineup review and delivery receipt for {season} Week {week}. '
                f'Review-only recovery: {attempt["result"]}. Check the review outcome before resending the digest.',
                key=key)


def check_due_bonus(state, repo, preliminary, local, now, dry, overdue):
    league, lid = ('ADL', '60206') if repo == DAILY_REPO else ('FAFL', '22686')
    season, week = preliminary.get('season'), preliminary.get('week')
    if (type(week) is not int or type(season) is not int or not 1 <= week <= 17
            or season not in {local.year, local.year - 1}
            or (str(preliminary.get('league_id')), preliminary.get('status'), preliminary.get('process'))
            != (lid, 'success', 'preliminary') or preliminary.get('payouts_verified') is not True
            or not preliminary_receipt_verified(preliminary, now)):
        return
    due = max((w for w in bonus_watch.eligible_weeks(week)
               if bonus_watch.due_at(season, w, local) <= local), default=0)
    if not due:
        return
    key = f'bonus-mfl:{repo}:{season}:{due}'
    records = state.setdefault('bonus_mfl_recovery', {})
    if records.get(key, {}).get('verified_at'):
        return
    receipt = mail.document(repo, 'data/bonus_mfl_sync_metadata.json') or {}
    if bonus_watch.verified(receipt, league, season, due, now):
        records[key] = {'verified_at': receipt['verified_at']}
        return
    runs = api(repo, f'actions/workflows/{bonus_watch.WORKFLOW}/runs?branch=main&per_page=30')['workflow_runs']
    token = os.environ.get('PRIVATE_REPORT_TOKEN')
    env = {**os.environ, 'GH_TOKEN': token} if token else os.environ
    official = [r for r in runs if r.get('event') == 'workflow_dispatch'
                and ' \u00b7 official \u00b7 source manual \u00b7 ' in (r.get('display_title') or '')]
    for run in official[:3]:
        if (run.get('conclusion') != 'success'
                or gameday_time(run['created_at']) < bonus_watch.due_at(season, due, local)):
            continue
        with TemporaryDirectory() as directory:
            result = subprocess.run(['gh', 'run', 'download', str(run['id']), '--repo', repo,
                                     '--name', f'bonus-mfl-official-{run.get("run_attempt", 1)}', '--dir', directory],
                                    env=env, capture_output=True, timeout=30)
            path = Path(directory) / 'bonus_mfl_sync_metadata.json'
            if result.returncode != 0 or not path.is_file():
                continue
            receipt = json.loads(path.read_text(encoding='utf-8'))
            if bonus_watch.verified(receipt, league, season, due, now, run['id']):
                records[key] = {'verified_at': receipt['verified_at'], 'run_id': str(run['id'])}
                return
    if dry:
        return
    record = records.setdefault(key, {'opened': now.isoformat()})

    def request():
        if token:
            subprocess.run(['gh', 'workflow', 'run', bonus_watch.WORKFLOW, '--repo', repo, '--ref', 'main',
                            '-f', f'week={week}', '-f', 'mode=official'],
                           env=env, capture_output=True, timeout=20, check=False)

    bonus_watch.reconcile(record, now, active=any(r.get('status') != 'completed' for r in runs),
                          request=request, save=lambda: save(state),
                          alert=lambda: overdue(repo, f'Week {due} MFL Bonus Games',
                              f'{league} still has no verified MFL readback for every Bonus Game due through Week {due}. '
                              'Check the official bonus sync before entering any adjustments manually.', key=key))


def confirmation_detail(repo, league, process, week, receipt):
    run = str(receipt.get('run_id', ''))
    detail = f'{league} published. Confirmation delivery is unverified.'
    if not run.isdigit():
        return detail
    detail += f' https://github.com/{repo}/actions/runs/{run}'
    if process == 'corrections' and 12 <= week <= 17:
        try:
            jobs = api(repo, f'actions/runs/{run}/jobs?per_page=100')['jobs']
            publishers = [j for j in jobs if j.get('name') == 'refresh' and j.get('conclusion') == 'success']
            if len(publishers) == 1:
                required = {}
                if mail.postseason_result_checks(week):
                    required[mail.POSTSEASON_RESULTS_STEP] = 'results'
                if week < 17:
                    required['Enter and verify next postseason schedule in MFL'] = 'schedule'
                skipped = [label for name, label in required.items()
                           if [step.get('conclusion') for step in publishers[0].get('steps', [])
                               if step.get('name') == name] == ['skipped']]
                if skipped:
                    detail += '\nSkipped MFL postseason ' + ' and '.join(skipped) + ' verification. Verify those checks before confirming.'
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
            detail += '\nJob details unavailable.'
    return detail


def check_deadlines(state,dry,now,histories=None,delivery_errors=None):
    local=now.astimezone(ZoneInfo('America/New_York'))
    if local.hour<10:return
    day=local.date();season=day.year-(day.month==1)
    sept=day.replace(year=season,month=9,day=1)
    week=(day-(sept+timedelta(days=(-sept.weekday())%7+7))).days//7+1
    def overdue(repo,capability,detail,*,key=None):
        key=key or f'deadline:{repo}:{day}:{capability}'
        if key in state['sent']:return
        subject=f'[League automation overdue] {repo.split("/")[-1]}: {capability}'
        if dry:print(subject,detail);return
        try:
            mail.deliver_once(state, 'failure:'+key,
                              lambda: mail.send_email(subject,detail,'failure:'+key),
                              lambda: save(state))
        except Exception as error:
            if delivery_errors is None:
                raise
            delivery_errors.append(key + ': ' + type(error).__name__)
            return
        state['sent'][key]={'subject':subject,'sent_at':now.isoformat()};save(state)
    try:
        check_final_lineup(state, dry, now, local, season, week, overdue)
    except Exception as error:
        if delivery_errors is None:
            raise
        delivery_errors.append('Final lineup watchdog: ' + type(error).__name__)
    repo=REPOS[0]
    daily=api(repo,'actions/workflows/daily_adl_league_maintenance.yml/runs?branch=main&per_page=50')['workflow_runs']
    today=[r for r in daily if r.get('display_title')=='Daily ADL League Maintenance' and
           (started:=datetime.fromisoformat(r['created_at'].replace('Z','+00:00')).astimezone(local.tzinfo)).date()==day and started.hour>=5]
    if not today:
        overdue(repo,'daily maintenance','No main-branch daily maintenance run was found for '+str(day)+'. Check the scheduler.')
    elif not any(r['status']=='completed' for r in today):
        overdue(repo,'daily maintenance','Daily maintenance has not finished: '+today[0]['html_url'])
    for repo in (DAILY_REPO, FAFL_REPO):
        try:
            check_due_bonus(state, repo, mail.document(repo, 'data/refresh_receipts/preliminary.json') or {},
                            local, now, dry, overdue)
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
            if delivery_errors is None:
                raise
            delivery_errors.append(f'{repo} Bonus Games coverage: {type(error).__name__}')
    process={1:'preliminary',3:'corrections'}.get(day.weekday())
    if not process or not 1<=week<=17:return
    if process == 'preliminary' and local.hour < 11:
        return  # Give the backup poll and weekly worker time to finish.
    email_state = None
    pending = {}
    capability = f'Week {week} {process} confirmation email'
    combined = f'deadline:both:{day}:{capability}'
    grouped_status = state.get('delivery_receipts', {}).get('failure:'+combined, {}).get('status')
    for repo,league in zip(REPOS[:2],['60206','22686']):
        receipt=mail.document(repo,'data/refresh_receipts/'+process+'.json') or {}
        if ((receipt.get('season'),str(receipt.get('league_id')),receipt.get('week'),receipt.get('process'),receipt.get('status'))
                == (season,league,week,process,'success') and receipt.get('payouts_verified') is True
                and (preliminary_receipt_verified(receipt, now) if process == 'preliminary' else receipt.get('bonus_mfl_verified') is True)):
            if receipt.get('run_id') and receipt.get('completed_at') and now - gameday_time(receipt['completed_at']) >= timedelta(minutes=30):
                if email_state is None:
                    email_state = mail.document(COMMISSIONER, mail.STATE_PATH) or {}
                short_league = {'60206': 'ADL', '22686': 'FAFL'}[league]
                if not weekly_completion_delivery_recorded(email_state, process, short_league, receipt):
                    legacy = f'deadline:{repo}:{day}:{capability}'
                    if legacy not in state['sent'] and combined not in state['sent'] and grouped_status != 'accepted':
                        pending[repo] = confirmation_detail(repo, short_league, process, week, receipt)
            continue
        # An already-notified failure of this delivery owns the incident.
        known=[entry for entry in state['sent'].values() if entry.get('delivery')==[repo,str(day),process,week]]
        if process == 'preliminary' and known:
            continue  # Do not resend an alert already delivered by the old per-run reporter.
        if (process == 'preliminary' and local.hour < 12
                and any(run.get('status') in {'queued', 'in_progress', 'waiting', 'requested', 'pending'}
                        and preliminary_deadline_owns_run(repo, run)
                        and gameday_time(run['created_at']).astimezone(GAMEDAY_EASTERN).date() == day
                        for run in (histories or {}).get(repo, ()))):
            continue  # Recheck the receipt, but do not wait past noon Eastern.
        if known and not any(r.get('conclusion')=='success' and incident_scope(repo,r)==entry['scope']
                             and r['updated_at']>entry['failed_at'] for entry in known for r in (histories or {}).get(repo,[])):continue
        overdue(repo,f'Week {week} {process}',f'No verified {process} publication receipt for {season} Week {week}. Check the poller and weekly worker; publication has not been confirmed.')
    # Preserve the original delivery keys for singles and ambiguous in-flight sends.
    # Never retry an uncertain combined delivery as a single after one league recovers.
    prior = state.get('delivery_receipts', {})
    legacy_attempt = any(f'failure:deadline:{r}:{day}:{capability}' in prior for r in pending)
    advice = 'Check delivery history before resending. Do not replay league updates to resend a report.'
    if pending and (grouped_status in ('sending', 'partial', 'uncertain') or
                    (len(pending) == 2 and not legacy_attempt)):
        overdue('ADL and FAFL', capability, '\n\n'.join([*pending.values(), advice]), key=combined)
    else:
        for repo, detail in pending.items():
            overdue(repo, capability, detail+'\n\n'+advice)


if __name__ == '__main__':
    main()
