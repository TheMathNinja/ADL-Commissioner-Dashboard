"""Inspect 2026 MFL Bonus Game rows without logging any unrelated fields."""
import os
import re
from adl_home_calendar import BASE, LEAGUE, LEAGUE_ID, HOME, Editor, check, label, links

def load(client):
    page = client.load(BASE+'csetup?L='+LEAGUE_ID+'&C=STANDADJ')
    form, = page.select('form[name=sadj]')
    check(form['method'].lower()=='post' and form['action']=='csetup', 'Wrong standings editor')
    hidden = {t['name']: t.get('value','') for t in form.select('input[type=hidden][name]')}
    check(hidden['LEAGUE_ID']==LEAGUE_ID and hidden['C']=='STANDADJ' and hidden['form_name']=='sadj', 'Wrong form')
    found={}
    for row in form.select('tr[id^=row_D_]'):
        key = re.fullmatch(r'row_D_(\d+)_(\d{4})',row['id'])
        check(key and row['id'] not in found,'Invalid or repeated adjustment')
        cells=[label(t) for t in row.select('td')]
        check(cells[2]==key[1], 'Wrong week')
        found[row['id']]=(cells[3],cells[4])
    return form,hidden,found

def main():
    client=Editor()
    page=client.load(HOME)
    switch=links(page,'Become Commissioner')
    if switch:
        url,=switch
        check(url.startswith(BASE+'logout?') and 'BECOME=' in url,'Wrong role')
        client.load(url,role=True)
    form,hidden,rows=load(client)
    print(LEAGUE,len(rows),'entries',sorted(hidden))
    print('Fields',[(i.get('name'),i.get('type'),i.get('value') if i.get('type') in ('checkbox','submit') else '-') for i in form.select('input') if i.get('name','').endswith('0006') or i.get('type')=='submit'])
    print('Instructions', [label(t)[:400] for t in form.select('p,th,caption') if re.search('delete|replace|remove|adjust',label(t),re.I)][:6])
    for k,v in sorted(rows.items()):
        if k.startswith('row_D_12_'):print(k,*v)
    check(os.environ['PUBLISH']=='false','Read only')

if __name__=='__main__':main()
