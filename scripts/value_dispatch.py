"""Use only private run metadata. No CHI inputs or results in the public job."""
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
    if missing==['initial-lineup.yml']:
        reserve=12*31
    elif missing or record['forecastVerified'] is not True:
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

def main():
    now=datetime.now(timezone.utc)
    since=(now-timedelta(days=1)).strftime('%Y-%m-%dT%H:%M:%SZ')
    runs=private(PATH+'runs?per_page=100&created=%3E%3D'+since)
    if eligible(document(guardian_budget.PATH)[0],runs,now):
        req=Request(f'https://api.github.com/repos/{REPO}/'+PATH+'dispatches',
                    headers={'Authorization':'Bearer '+os.environ['PRIVATE_REPORT_TOKEN'],
                             'Content-Type':'application/json'},
                    data=json.dumps({'ref':'main'}).encode())
        with urlopen(req,timeout=15):
            pass

if __name__=='__main__':
    try:
        main()
    except Exception:
        raise SystemExit('Private scheduling unavailable. No repeated dispatch.')
