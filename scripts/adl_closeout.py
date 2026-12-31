"""ADL closeout. Verify commissioner controls before enabling scheduled writes."""
from urllib.parse import urlsplit
from adl_auction_calendar import BASE, commissioner, series, SETUP, label
from collections import Counter


def inspect():
    client = commissioner()
    page = client.load(BASE+'options?L=60206&O=93')
    for form in page.select('form'):
        print('Abilities',urlsplit(form['action']).path,form.get('method'),bool(form.get('onsubmit')))
        print('Headers',[label(n)[:52] for n in form.select('th')][:28])
        print('Inputs',Counter(n.get('type') for n in form.select('input')))
        for n in form.select('input')[:55]:
            print(n.get('name'),n.get('type'),n.get('value') if n.get('type') in ['checkbox','submit'] else '',n.has_attr('disabled'))
    setup = client.load(SETUP)
    series(setup)
    for o in setup.select('select[name=EVENT_TYPE] option'):
        print('Option',label(o)[:65])
    for row in setup.select('tr'):
        if not row.find('tr') and label(row).startswith('Process Waivers'):
            print(label(row))


if __name__=='__main__':
    inspect()
