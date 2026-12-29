"""Check the same private weekly publication Lineup Pro consumes. Never log rows."""
from datetime import timedelta
from http.client import HTTPException
import json
import os
import urllib.request
from lineup_publication_check import LEAGUES, missing, period, timestamp


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def read():
    token = os.environ['CHI_SITE_SERVICE_TOKEN'].removeprefix('Bearer ').strip()
    url = 'https://chi-team-tools.fili-mikey.chatgpt.site/api/weekly-projections?worker=1&snapshot=1'
    req = urllib.request.Request(url, headers={'OAI-Sites-Authorization':'Bearer ' + token,
                                               'Cache-Control':'no-cache'})
    with urllib.request.build_opener(NoRedirect()).open(req, timeout=15) as response:
        return json.load(response)


def review(state, now, report, fetch=read):
    active = period(now)
    if not active:
        return
    week, start = active
    prior = state.get('lineup_publication', {})
    if prior.get('week') != week:
        prior = {}
    last = timestamp(prior.get('checked'))
    # A failed read gets another chance on the existing scan schedule.
    interval = timedelta(minutes=20 if prior.get('gap') else 240)
    if last and timedelta(0) <= now-last < interval:
        return
    try:
        data = fetch()
        absent = missing(data, week, now)
        job = data.get('job') or {}
        phase = job.get('status') if job.get('week') == week else None
        if phase not in ('queued','running','failed','completed'):
            phase = 'unconfirmed'
    except (HTTPException, OSError, KeyError, ValueError, TypeError, AttributeError):
        absent, phase = list(LEAGUES), 'unavailable'
    record = {'week':week, 'checked':now.isoformat(), 'gap':bool(absent)}
    state['lineup_publication'] = record
    if not absent:
        return
    opened = timestamp(prior.get('opened')) or now
    record['opened'] = opened.isoformat()
    print(f'::warning::Lineup Pro Week {week} publication unverified. Recheck required.')
    # Allow the normal rollover and hourly repair cycle. No private job dispatch.
    if now-start >= timedelta(minutes=105) and now-opened >= timedelta(minutes=65):
        report(week, absent, phase)
