"""2026 ADL only. Close standalone drops and new nominations at Sunday kickoff."""
import os
import re
import time
from datetime import datetime, timedelta
from urllib.parse import urljoin, urlsplit, parse_qs

from adl_auction_calendar import BASE, commissioner, series, SETUP, label, check, links
from adl_week16_deposits import ET, deadline, draft

ABILITIES = BASE+'options?L=60206&O=93'
TARGETS = {f'{field}{i:04}' for field in ('DROP','START_AUCTION') for i in range(1,33)}
CUTOFF = datetime(2027,1,3,13,tzinfo=ET)
FINAL = datetime(2027,1,7,12,tzinfo=ET)
END = datetime(2027,1,11,tzinfo=ET)


def now():
    return datetime.now(ET)


def controls(form):
    data = {}
    for n in form.select('input[name],select[name],textarea[name],button[name]'):
        key = n['name']
        typ = n.get('type')
        if n.has_attr('disabled') or (typ in ('radio','checkbox') and not n.has_attr('checked')):
            continue
        check(key not in data,'Duplicate control')
        if n.name == 'select':
            opt = n.select_one('option[selected]') or n.select_one('option')
            data[key] = opt.get('value',label(opt))
        else:
            check(typ in ('radio','checkbox','hidden','text'), 'Unknown input')
            data[key] = n.get('value','on' if typ == 'checkbox' else '')
    check(data.get('LEAGUE_ID')=='60206','Unexpected league')
    return data


def read_abilities(client):
    form, = client.load(ABILITIES).select('form')
    check(urljoin(BASE,form['action']) == BASE+'owner_abilities_setup'
          and form.get('method','').lower()=='post' and not form.get('onsubmit'),'Wrong abilities form')
    fields = [n['name'] for n in form.select('input[type=checkbox][name]')]
    check(len(set(fields)) == len(fields)==561 and not form.select('input[disabled]'),'Unexpected abilities controls')
    for idx in range(1,33):
        for key in ('DROP','START_AUCTION','WAIVERS','LINEUPS'):
            check(f'{key}{idx:04}' in fields, 'Missing franchise permission')
    data = controls(form)
    print('Active standalone drop and nomination permissions:',len(TARGETS & data.keys()))
    print('Ability controls:',[n.get('name') for n in form.select('input[type=radio]')])
    return data


def lock(client, write):
    before = read_abilities(client)
    if not write or not TARGETS.intersection(before):
        return
    check(deadline(draft.mfl(2026,'nflSchedule',W=17)) == CUTOFF, 'Week 17 schedule changed')
    if 0 < (CUTOFF-now()).total_seconds() <= 180:
        time.sleep(max(0,(CUTOFF-now()).total_seconds()))
    check(CUTOFF <= now() < END, 'Outside the 2026 cutoff')
    check("LOCKOUT" in before and read_abilities(client)==before,'Permissions changed during review')
    payload = {key:value for key,value in before.items()
               if key not in TARGETS and key not in {'DROP','START_AUCTION'}
               and not re.fullmatch(r'\d{4}',key)}
    client.load(BASE+'owner_abilities_setup',data=payload)
    saved = read_abilities(client)
    individual = lambda data: {k:v for k,v in data.items() if re.search(r'[A-Z_]\d{4}$',k)}
    check(saved.get("LOCKOUT")==before["LOCKOUT"] and individual(saved)==individual(payload) and not TARGETS.intersection(saved),'Verify owner permissions')
    print('All 32 restrictions verified, remaining owner abilities preserved')


def waiver_rows(setup):
    check(all(r[2]==16 for r in series(setup).values()),'Unexpected auction series')
    result = {}
    for row in setup.select('tr'):
        if row.find('tr') or not label(row).startswith('Process Waivers '):
            continue
        for day in range(7):
            start = datetime(2026,4,6+day)
            day_label = start.strftime('%a %b %-d %Y 5:00 a.m. ET')
            for repeats in ([39] if day < 2 else [38,39]):
                end = (start+timedelta(weeks=repeats)).strftime('%a %b %-d %Y 5:00 a.m. ET')
                if label(row) == f'Process Waivers {day_label} {repeats} ({end}) Edit Delete':
                    url, = links(row,'Edit')
                    query = parse_qs(urlsplit(url).query)
                    check(url.startswith(BASE+'options?') and query.get('O')==['110']
                          and query.get('L')==['60206'] and set(query)=={'L','O','EVENT_ID'}
                          and day not in result,'Wrong edit URL')
                    result[day] = (url,query['EVENT_ID'][0],repeats)
    check(len(result)==7,'Expected seven weekly waiver series')
    return result


def waivers(client, write):
    from adl_auction_calendar import published_calendar, verify
    rows = waiver_rows(client.load(SETUP))
    events = published_calendar()
    for conference in ('AFC','NFC'):
        verify(events,conference,16)
    for day, (url, event_id, repeats) in rows.items():
        key = ('Jan 2027',str(day+4),'Process Waivers starts at 5:00 a.m.')
        check(events[key]==int(repeats==39),'Waiver calendar mismatch')
        if day<2 or repeats==38:
            continue
        form, = client.load(url).select('form')
        check(urljoin(BASE,form['action'])==BASE+'league_calendar_setup' and
              form.get('method','').lower()=='post' and not form.get('onsubmit')
              and form.select_one('input[type=submit][value="Save Event"]'),'Unexpected waiver form')
        data = controls(form)
        expected = dict(EVENT_ID=event_id, LEAGUE_ID='60206', EVENT_TYPE='WAIVER_REVERSE',
                        START_TYPE='datetime',EVENT_START_YEAR='2026',EVENT_START_MONTH='3',
                        EVENT_START_DAY=str(6+day), EVENT_START_HOUR='5', EVENT_START_MINUTES='00',
                        EVENT_START_AM_PM='AM', END_TYPE='none', ENABLE_HAPPENS='Yes',TIMES_HAPPENS='39')
        print("Reviewed waiver controls", {k:v for k,v in data.items() if k.startswith(("EVENT_", "START_", "END_", "TIMES_", "ENABLE_"))}, set(data)-set(expected))
        check({k:v for k,v in data.items() if k!='ORIG_TIME'}==expected
              and 'ORIG_TIME' in data and any(n.get("value",label(n))==label(n)=="38" for n in form.select("select[name=TIMES_HAPPENS] option:not([disabled])")),
              'Unexpected waiver recurrence')
        if not write:
            continue
        check(now()<datetime(2027,1,6,5,tzinfo=ET),'Waiver edit window closed')
        data['TIMES_HAPPENS']='38'
        client.load(BASE+'league_calendar_setup',data=data)
        check(waiver_rows(client.load(SETUP))[day][2]==38,'Repeat count did not save')
        print('Removed final Jan',day+4,'waiver occurrence')
        del events[key]
    if write:
        check(published_calendar()==events,'Unexpected calendar change')
        print('Verified Jan 5 final waivers and',sum(events.values()),'preserved entries')


def run(action):
    if action=='scheduled':
        if not CUTOFF-timedelta(minutes=50) <= now() < END:
            return
        if CUTOFF > now():
            time.sleep(max(0,(CUTOFF-now()).total_seconds()-120))
    for attempt in range(5):
        try:
            client = commissioner()
            if action=='waivers':
                waivers(client,True)
            else:
                lock(client, action=='scheduled')
                if action=='review':
                    waivers(client,False)
            return
        except RuntimeError as exc:
            if 'redirected the editor read' not in str(exc) or attempt==4:
                raise
            print('Commissioner session expired. Rechecking saved state before continuing.')
            time.sleep(20*(attempt+1))


if __name__=='__main__':
    run(os.environ.get('MODE','review'))
