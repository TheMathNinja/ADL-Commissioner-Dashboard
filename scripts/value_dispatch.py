"""Check private status metadata only. Never log requests, snapshots or values."""
import json, math, os
from datetime import datetime,timedelta,timezone
from urllib.request import Request,urlopen
from guardian_fallback import document,private,REPO
import guardian_budget

PATH='actions/workflows/cloud-values.yml/'

def eligible(record, runs, now):
    bill=record['billing']
    if (guardian_budget.tier(record,now)!=0 or record['discretionaryPaused'] is not False
        or bill['plan']!='free' or bill['billedActionsUSD']!=0 or bill['nonstandardComputeUSD']!=0
        or record['runtimeStatus']!='available'
        or now-datetime.fromisoformat(bill['checkedAt'])>timedelta(hours=12)):
        return False
    missing=record['planProjection']['unmeasuredScheduledWorkflows']
    # Two daily initial-lineup windows, five-minute timeout each, plus rounding.
    # Reserve the full month when the current software lacks live observations.
    reserve=0
    if not isinstance(missing,list) or len(missing)!=len(set(missing)):
        return False
    if set(missing)-{'initial-lineup.yml','sync_chi_team_tools.yml'}:
        return False
    if 'initial-lineup.yml' in missing:
        reserve+=12*31
    if 'sync_chi_team_tools.yml' in missing:
        # One 06:00 Eastern run per day, 12-minute timeout plus rounding.
        # Include both boundary dates even when UTC and Eastern differ.
        import calendar
        reserve+=13*(calendar.monthrange(now.year,now.month)[1]-now.day+2)
    if not missing and record['forecastVerified'] is not True:
        return False
    if (record['projectedMonthEnd']+reserve+125>min(1500,bill['includedMinutes']-500)
        or bill['remainingLinuxEquivalentMinutes']<625+reserve):
        return False
    if runs['total_count']!=len(runs['workflow_runs']):
        return False
    used=0
    for r in runs['workflow_runs']:
        start=datetime.fromisoformat(r['created_at'])
        if r['status']!='completed' or now-start<timedelta(minutes=50):
            return False
        used+=max(1,math.ceil((datetime.fromisoformat(r['updated_at'])-start).total_seconds()/60))
    return used+31<=120

def site(endpoint):
    from urllib.request import build_opener
    from lineup_publication import NoRedirect
    if endpoint not in ('forecast-refresh?view=status','weekly-values','weekly-projections'):
        raise ValueError('Status metadata only')
    suffix='&' if '?' in endpoint else '?'
    url='https://chi-team-tools.fili-mikey.chatgpt.site/api/'+endpoint+suffix+'worker=1'
    token=os.environ['CHI_SITE_SERVICE_TOKEN'].removeprefix('Bearer ').strip()
    req=Request(url,headers={'OAI-Sites-Authorization':'Bearer '+token,'Cache-Control':'no-store'})
    with build_opener(NoRedirect()).open(req,timeout=10) as response:
        return json.loads(response.read(1048576))


def phase(data,now):
    job=data.get('job') or {}
    current=data.get('current') or {}
    try:
        requested=datetime.fromisoformat(job['requestedAt'])
        age=now-requested
        if (not job.get('id') or job['season']!=2026 or age<timedelta() or
                type(job.get('throughWeek')) is not int or not 1<=job['throughWeek']<=17):
            return 'unverified'
        if job['status'] in ('queued','running'):
            if age>=timedelta(minutes=105):
                return 'stalled'
            return 'slow' if age>=timedelta(minutes=45) else 'pending'
        if job['status']=='failed':
            return 'failed'
        generated=datetime.fromisoformat(current['generatedAt'])
        finished=datetime.fromisoformat(job['finishedAt'])
        if (job['status']=='completed' and job['throughWeek']==current['throughWeek']
                and requested<=generated<=finished<=now and now-generated<timedelta(hours=24)
                and (not job.get('upstreamSignature') or job['upstreamSignature']==
                     (current.get('receipt') or {}).get('upstreamSignature'))):
            return 'completed'
    except (ValueError,KeyError,TypeError):
        pass
    return 'unverified'


def check(now):
    data=site('forecast-refresh?view=status')
    status=phase(data,now)
    if status in ('slow','stalled','failed'):
        beat=(site('weekly-projections').get('runner') or {}).get('lastSeen')
        try:
            live=timedelta()<=now-datetime.fromisoformat(beat)<timedelta(minutes=5)
        except (TypeError,ValueError):
            live=False
        if status=='failed':
            detail=str(data['job'].get('error','')).lower()
            return 'timeout' if 'timeout' in detail or 'timed out' in detail else 'failed'
        return status if live else 'worker-unverified'
    if status!='completed':
        return status
    bank=site('weekly-values').get('manifest') or {}
    current=data['current']
    matches=(bank.get('forecastGeneratedAt')==current['generatedAt']
             and bank.get('throughWeek')==current['throughWeek'])
    # The original worker starts the build immediately after snapshot publication.
    # Leave its 60-minute process limit intact while it owns this generation.
    finished=datetime.fromisoformat(data['job']['finishedAt'])
    if not matches and now-finished<timedelta(minutes=60):
        return 'local-build'
    if matches and bank.get('valueDirectoryVersion')==2 and bank.get('adlFloorRevision'):
        import base64,hashlib
        blob=private('contents/chi-values/nfc/data/adl-nfc-v2.json?ref=main')
        if hashlib.sha256(base64.b64decode(blob['content'])).hexdigest()==bank['adlFloorRevision']:
            return 'revision-present'  # Never a recovery receipt.
    since=(now-timedelta(days=1)).strftime('%Y-%m-%dT%H:%M:%SZ')
    runs=private(PATH+'runs?per_page=100&created=%3E%3D'+since)
    if not eligible(document(guardian_budget.PATH)[0],runs,now):
        return 'held'
    # Reuse the hourly allowance, never add a second attempt for the same
    # completed forecast. Native scheduled checks remain independent.
    for r in runs['workflow_runs']:
        start=datetime.fromisoformat(r['created_at'])
        if now-start<timedelta(hours=1) or start>=finished:
            return 'held'
    latest=site('forecast-refresh?view=status')
    if (phase(latest,now)!='completed' or latest['job']['id']!=data['job']['id']
            or latest['current']['generatedAt']!=current['generatedAt']
            or (site('weekly-values').get('manifest') or {}).get('id')!=bank.get('id')):
        return 'superseded'
    req=Request(f'https://api.github.com/repos/{REPO}/'+PATH+'dispatches',
                headers={'Authorization':'Bearer '+os.environ['PRIVATE_REPORT_TOKEN'],
                         'Content-Type':'application/json'},
                data=json.dumps({'ref':'main'}).encode())
    with urlopen(req,timeout=15):
        return 'requested'


def monitor():
    # The external scheduler uses production dispatches. Read-only runs
    # and untrusted callers must never request a private workflow.
    event=os.getenv('GITHUB_EVENT_NAME')
    production=(event=='workflow_dispatch' and os.getenv('GITHUB_ACTOR')=='TheMathNinja'
                and os.getenv('DRY_RUN')=='false' and os.getenv('VERIFY_COVERAGE')=='false'
                and os.getenv('GITHUB_REPOSITORY')=='TheMathNinja/ADL-Commissioner-Dashboard'
                and os.getenv('GITHUB_REF')=='refs/heads/main')
    if ((event!='schedule' and not production) or
            os.getenv('PRIVATE_DISCRETIONARY_ACTIONS')=='paused'):
        return
    try:
        status=check(datetime.now(timezone.utc))
    except Exception:
        status='unverified'
    # Fixed diagnostic labels only. The bot checks the corresponding private
    # receipts. This must never interrupt the independent safety reporter.
    prefix='::warning::' if status in ('worker-unverified','stalled','failed','timeout','unverified') else ''
    print(prefix+'Acquisition observation: '+status)


if __name__=='__main__':
    # Legacy hourly workflow still invokes this path without Site access.
    # There is one dispatcher, in the serialized scheduled reporter.
    print('Completion checks handled by the existing scheduled reporter.')
