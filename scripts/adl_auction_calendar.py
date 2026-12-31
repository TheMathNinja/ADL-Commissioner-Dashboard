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


def inspect(page):
    print('League calendar setup:', 'Calendar' in label(page.title))
    for form in page.select('form')[:5]:
        print('Form', urlsplit(form.get('action','')).path[-35:], form.get('method'),
              sorted({n['name'] for n in form.select('[name]') if re.fullmatch('[a-zA-Z0-9_]{1,40}',n['name'])})[:60])
    keys = set()
    for row in page.select('tr'):
        if not row.find('tr') and 'auction' in label(row).lower() and len(label(row)) < 190:
            line = label(row)
            if not re.search('NFC|AFC|Conference',line,re.I):
                continue
            print('Event',line[:185])
            for a in row.select('a[href]'):
                u = urlsplit(a['href'])
                fields = parse_qs(u.query)
                info = (label(a)[:24],u.path.split('/')[-1][:28],','.join(sorted(fields)))
                if info not in keys:
                    print('Action', info)
                    keys.add(info)
    for n in page.select('select[name]'):
        opts = [label(o)[:110] for o in n.select('option') if 'auction' in label(o).lower()]
        if opts:
            print('Auction options', n['name'],opts[-5:])


if __name__ == '__main__':
    inspect(commissioner().load(SETUP))
