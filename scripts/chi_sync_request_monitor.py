"""Relay owner refresh metadata only. All model work stays in private Actions."""
import json
import os
import time
import uuid
from datetime import timedelta
from http.client import IncompleteRead
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from guardian_health_monitor import REPO, stamp
from private_actions_policy import paused

URL = 'https://chi-team-tools.fili-mikey.chatgpt.site/api/chi-sync?worker=1'
WORKFLOW = 'sync_chi_team_tools.yml'


def exchange(body=None):
    request = Request(URL, data=None if body is None else json.dumps(body).encode(), headers={
        'User-Agent': 'League-incident-reporter/1.0', 'OAI-Sites-Authorization': 'Bearer ' + os.environ['CHI_SITE_SERVICE_TOKEN'], 'Content-Type': 'application/json'})
    # Retry reads only. A lost response to a mutation does not prove it failed.
    timeouts = (8, 12, 20) if body is None else (30,)
    for attempt, timeout in enumerate(timeouts):
        try:
            with urlopen(request, timeout=timeout) as response:
                result = json.load(response)
            if body is None and (not isinstance(result, dict) or 'current' not in result):
                raise ValueError('Unexpected CHI sync response shape')
            return result
        except (URLError, TimeoutError, ConnectionError, IncompleteRead, json.JSONDecodeError) as error:
            if (attempt == len(timeouts) - 1 or
                    isinstance(error, HTTPError) and error.code not in (408, 500, 502, 503, 504)):
                raise
            time.sleep(2 ** attempt)


def dispatch(request_id, owner_requested=False):
    request = Request(f'https://api.github.com/repos/{REPO}/actions/workflows/{WORKFLOW}/dispatches',
                      method='POST', data=json.dumps({'ref': 'main', 'inputs': {'request_id': request_id,
                                                   'owner_requested': owner_requested}}).encode(),
                      headers={'Authorization': 'Bearer ' + os.environ['PRIVATE_REPORT_TOKEN'],
                               'Content-Type': 'application/json'})
    with urlopen(request, timeout=30) as response:
        response.read()


def review(api, now, dry, report, site=exchange, launch=dispatch):
    current = site().get('current')
    if not current or current.get('status') in ('completed', 'failed'):
        return current
    request_id = current['id']
    if str(uuid.UUID(request_id)) != request_id or str(uuid.UUID(current['episode'])) != current['episode']:
        raise ValueError('Invalid sync request identity')
    if current['status'] == 'queued' and current.get('reason') != 'manual' and paused(api):
        print('Automatic CHI sync intentionally deferred; explicit owner refreshes remain eligible.')
        return current
    age = now - stamp(current['requestedAt'])
    due = age >= timedelta(minutes=25)
    # A confirmed dispatch may not yet appear under its request title while
    # GitHub is waiting for a runner. Only automatic opens get queue grace.
    accepted_open = current['status'] == 'dispatched' and current.get('reason') == 'open'

    def still_pending():
        latest = site().get('current')
        return latest and all(latest.get(k) == current.get(k)
                              for k in ('id', 'episode', 'requestedAt', 'status', 'reason'))

    if current['status'] in ('claimed', 'dispatched'):
        # A failed/completed worker has its own reporter. Never create a second
        # missed-start incident or resend an ambiguously accepted dispatch.
        runs = api(REPO, f'actions/workflows/{WORKFLOW}/runs?per_page=100')['workflow_runs']
        run = next((item for item in runs if item.get('display_title') ==
                    'Sync private CHI Team Tools trades - request ' + request_id), None)
        if run and run.get('status') == 'completed':
            if run.get('conclusion') != 'success' and not dry:
                site({'action': 'finish', 'id': request_id, 'outcome': 'failure'})
            elif due and run.get('conclusion') == 'success' and still_pending():
                # A successful run without its fresh receipt is not recovery.
                report(current)
            return current
        if run:
            # The existing workflow reporter owns worker timeouts/failures.
            return current
    if due:
        if accepted_open and age < timedelta(hours=1):
            print('CHI background sync accepted, awaiting run visibility or completion receipt.')
            return current
        # A completion or replacement may have raced the workflow lookup.
        if not still_pending():
            return current
        report(current)
        if not dry:
            site({'action': 'finish', 'id': request_id, 'outcome': 'failure'})
        return current
    if current['status'] != 'queued' or dry:
        return current
    claim_id = str(uuid.uuid4())
    claimed = site({'action': 'claim', 'id': request_id, 'claimId': claim_id}).get('current', {})
    if claimed.get('claimId') != claim_id or claimed.get('status') != 'claimed':
        return current
    if current.get('reason') == 'manual':
        launch(request_id, owner_requested=True)
    else:
        launch(request_id)
    site({'action': 'dispatched', 'id': request_id, 'claimId': claim_id})
    return current
