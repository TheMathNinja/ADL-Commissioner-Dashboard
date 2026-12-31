"""Limit the 2026 ADL in-season auctions to 17 openings, including September 8."""
import os
from collections import Counter
from urllib.request import Request, urlopen
from bs4 import BeautifulSoup
from mfl_budget import guarded_open
import re
from urllib.parse import urljoin, urlsplit, parse_qs
from adl_home_calendar import BASE, HOME, Editor, check, label, links

SETUP = BASE+'options?L=60206&O=110'


def commissioner():
    check(HOME == 'https://www46.myfantasyleague.com/2026/home/60206', 'Wrong league')
    client = Editor()
    page = client.load(HOME)
    switch = links(page, 'Become Commissioner')
    if switch:
        url, = switch
        check(url.startswith(BASE+'logout?') and 'BECOME' in parse_qs(urlsplit(url).query),
              'Unexpected commissioner link')
        client.load(url, role=True)
        page = client.load(HOME)
    check(links(page, r'(?:League )?Setup') and not links(page, 'Become Commissioner'),
          'Commissioner session unavailable')
    return client


def series(page):
    result = {}
    for row in page.select('tr'):
        if row.find('tr'):
            continue
        line = label(row)
        match = re.fullmatch(
            r'Auction for (AFC|NFC) Tue Sep 8 2026 12:00 p[.]m[.] ET until Mon Sep 14 2026 11:00 p[.]m[.] ET '
            r'(17 \(Tue Jan 5 2027|16 \(Tue Dec 29 2026) 12:00 p[.]m[.] ET\) Edit Delete', line)
        if not match:
            continue
        conference = match[1]
        url, = links(row,'Edit')
        parts = urlsplit(url)
        args = parse_qs(parts.query)
        check(url.startswith(BASE+'options?') and args.get('L') == ['60206']
              and args.get("O")==["110"] and set(args)=={'L','O','EVENT_ID'} and conference not in result,'Unexpected calendar link')
        print(conference, 'edit option',args['O'], 'repeats',match[2][:2])
        result[conference] = (url,args['EVENT_ID'][0],int(match[2][:2]))
    check(set(result)=={'AFC','NFC'},'Expected two conference series')
    return result


REPORT = BASE+'options?L=60206&O=137'


def published_calendar():
    req = Request(REPORT,headers={'User-Agent':'ADL-Homepage-Calendar/1.0','Cache-Control':'no-cache'})
    with guarded_open(urlopen, req, timeout=25) as response:
        page = BeautifulSoup(response.read().decode('utf-8'), 'html.parser')
    events = calendar(page)
    print('Public calendar:',sum(events.values()),'events',
          [e for e in events if e[0]=='Jan 2027' and e[1] in ('4','5','11')
           and re.match('Auction|Process Waivers',e[2])])
    return events


def calendar(page):
    events = Counter()
    for month in page.select('table#monthly_calendar'):
        header = label(month.select_one('.month_header th'))
        name = re.search(r'[A-Z][a-z]{2} 202[67]',header)[0]
        for cell in month.select('td'):
            day = cell.select_one('.calendarday')
            if day:
                events.update((name, label(day), label(event)) for event in cell.select('li'))
    return events


def extra(conf):
    return Counter([('Jan 2027','5',f'Auction for {conf} starts at 12:00 p.m.'),
                    ('Jan 2027','11',f'Auction for {conf} ends at 11:00 p.m.')])


def verify(events, conference, repeats):
    for date in [('Dec 2026','29',f'Auction for {conference} starts at 12:00 p.m.'),
                 ('Jan 2027','4',f'Auction for {conference} ends at 11:00 p.m.'),
                 ('Jan 2027','5','Process Waivers starts at 5:00 a.m.')]:
        check(events[date]==1,'Unexpected final auction or waiver dates')
    for date in extra(conference):
        check(events[date]==repeats-16,'Calendar differs from setup')


def payload(page, conference, event_id):
    form, = page.select('form')
    check(form.get('method','').lower() == 'post' and
          urljoin(BASE,form['action']) == BASE+'league_calendar_setup' and
          form.select_one('input[type=submit][value="Save Event"]'), 'Unexpected league calendar form')
    data = {}
    for node in form.select('input[name],select[name],textarea[name],button[name]'):
        if node.has_attr('disabled') or (node.get('type')=='radio' and not node.has_attr('checked')):
            continue
        key = node['name']
        check(key not in data,'Duplicate event field')
        if node.name == 'select':
            option = node.select_one('option[selected]') or node.select_one('option')
            data[key] = option.get('value',label(option))
            if key == 'TIMES_HAPPENS':
                check(any(opt.get('value', label(opt)) == '16' and label(opt)=='16'
                          for opt in node.select('option:not([disabled])')), '16 repeats unavailable')
        else:
            data[key] = node.get('value','')
    expected = {
        'LEAGUE_ID':'60206', 'EVENT_ID':event_id,
        'EVENT_TYPE':'AUCTION_START_CONFERENCE'+{'AFC':'01','NFC':'00'}[conference],
        'START_TYPE':'datetime', 'END_TYPE':'datetime',
        'EVENT_START_MONTH':'8','EVENT_START_DAY':'8','EVENT_START_YEAR':'2026',
        'EVENT_START_HOUR':'12','EVENT_START_MINUTES':'00','EVENT_START_AM_PM':'PM',
        'EVENT_END_MONTH':'8','EVENT_END_DAY':'14','EVENT_END_YEAR':'2026',
        'EVENT_END_HOUR':'11','EVENT_END_MINUTES':'00','EVENT_END_AM_PM':'PM',
        'ENABLE_HAPPENS':'Yes','TIMES_HAPPENS':'17'
    }
    print('Event fields differing from reviewed values:',
          [k for k in expected if expected[k]!=data.get(k)],set(data)-set(expected))
    check('ORIG_TIME' in data and {k:v for k,v in data.items() if k!='ORIG_TIME'} == expected,
          'Event differs from reviewed recurrence')
    data['TIMES_HAPPENS'] = '16'
    return data


def main():
    publish = os.environ.get('PUBLISH')=='true'
    client = commissioner()
    rows = series(client.load(SETUP))
    expected = published_calendar()
    changes = {}
    for conference, (url, event_id, repeats) in rows.items():
        if repeats == 17:
            check(event_id == {'AFC':'8333533','NFC':'8333532'}[conference],'Series ID changed')
            changes[conference] = payload(client.load(url), conference, event_id)
            print(conference,'verified proposed change from 17 to 16 repeats')
    for conference, (_, _, repeats) in rows.items():
        verify(expected, conference, repeats)
    if not publish:
        return
    for conference, data in changes.items():
        check(rows[conference] == series(client.load(SETUP))[conference],'Series changed during review')
        client.load(BASE+'league_calendar_setup', data=data)
        check(series(client.load(SETUP))[conference][2] == 16, 'MFL did not save repeat count')
        expected -= extra(conference)
        print(conference,'verified 16 saved repeats')
    events = published_calendar()
    check(expected == events,'Unexpected calendar changes')
    for conference in rows:
        verify(events,conference,16)
    print('Verified both final closes on Jan 4, Jan 5 waivers, no further auctions and',
          sum(events.values()),'unchanged events')


if __name__ == '__main__':
    main()
