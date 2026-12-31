"""Inspect the 2026 ADL League Calendar Setup. No transaction submissions."""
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
            r'Auction for (AFC|NFC) Tue Sep 8 2026 12:00 p.m. ET until Mon Sep 14 2026 11:00 p.m. ET '
            r'(17 \(Tue Jan 5 2027|16 \(Tue Dec 29 2026) 12:00 p.m. ET\) Edit Delete', line)
        if not match:
            if re.search('Process Waivers|Drop Players|Add Players|Nominat',line,re.I) and len(line)<180:
                print('Other dates:',line)
            continue
        conference = match[1]
        url, = links(row,'Edit')
        parts = urlsplit(url)
        args = parse_qs(parts.query)
        check(url.startswith(BASE+'options?') and args.get('L') == ['60206']
              and set(args)=={'L','O','EVENT_ID'} and conference not in result,'Unexpected calendar link')
        print(conference, 'edit option',args['O'], 'repeats',match[2][:2])
        result[conference] = (url,args['EVENT_ID'][0],int(match[2][:2]))
    check(set(result)=={'AFC','NFC'},'Expected two conference series')
    return result


def inspect(client, url):
    page = client.load(url)
    for form in page.select('form'):
        print('Form',urlsplit(form['action']).path,form.get('method'),bool(form.get('onsubmit')))
        for field in form.select('select,input,textarea,button'):
            name = field.get('name','-')
            value = field.get('value','')
            if field.name=='select':
                opt = field.select_one('option[selected]') or field.select_one('option')
                if opt:
                    value = (opt.get('value',label(opt))+' '+label(opt))[:80]
            print(name,field.get('type',field.name),'checked' if field.has_attr('checked') else '',
                  'disabled' if field.has_attr('disabled') else '',
                  value if name.startswith(('EVENT_', 'START_', 'END_','ENABLE_', 'TIMES_','LEAGUE_ID')) or field.get('type')=='submit' else '')
    print([label(n)[:160] for n in page.select('tr') if not n.find('tr') and re.search('repeat|additional time',label(n),re.I)][:3])


if __name__ == '__main__':
    client = commissioner()
    for url, _, _ in series(client.load(SETUP)).values():
        inspect(client,url)
