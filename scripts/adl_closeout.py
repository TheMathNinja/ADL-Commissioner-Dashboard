"""2026 ADL only. Close standalone drops and new nominations at Sunday kickoff."""
import os
import re
import time
from datetime import datetime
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
    check(CUTOFF <= now() < END, 'Outside the 2026 cutoff')
    check(read_abilities(client)==before,'Permissions changed during review')
    payload = {key:value for key,value in before.items()
               if key not in TARGETS and key not in {'DROP','START_AUCTION'}
               and not re.fullmatch(r'\d{4}',key)}
    client.load(BASE+'owner_abilities_setup',data=payload)
    saved = read_abilities(client)
    individual = lambda data: {k:v for k,v in data.items() if re.search(r'[A-Z_]\d{4}$',k)}
    check(individual(saved)==individual(payload) and not TARGETS.intersection(saved),'Verify owner permissions')
    print('All 32 restrictions verified, remaining owner abilities preserved')


def waivers(client):
    setup = client.load(SETUP)
    check(all(r[2]==16 for r in series(setup).values()),'Unexpected auction series')
    for row in setup.select('tr'):
        if row.find('tr') or not label(row).startswith('Process Waivers Wed Apr 8 '):
            continue
        url, = links(row,'Edit')
        check(url.startswith(BASE+'options?') and parse_qs(urlsplit(url).query)['O']==['110'],'Wrong edit URL')
        form, = client.load(url).select('form')
        print('Waiver fields:',{k:v for k,v in controls(form).items() if k.startswith(('EVENT_', 'START_', 'END_', 'ENABLE_', 'TIMES_'))})
        print('Edit action',urlsplit(form['action']).path)


if __name__=='__main__':
    client = commissioner()
    lock(client,False)
    waivers(client)
