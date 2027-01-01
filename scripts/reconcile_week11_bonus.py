"""Replace only audited, obsolete Week 12 adjustments using the MFL form."""
import os
import re
import time
from urllib.error import HTTPError
from urllib.parse import urljoin
from bs4 import BeautifulSoup
from adl_home_calendar import BASE, LEAGUE, LEAGUE_ID, HOME, Editor, check, label, links

def load(client):
    url=BASE+'csetup?L='+LEAGUE_ID+'&C=STANDADJ'
    for trial in range(3):
        try:
            page=client.load(url)
            if page.select_one('form[name=sadj]'):break
        except RuntimeError as exc:
            if not isinstance(exc.__context__, HTTPError):raise
            target=urljoin(url,exc.__context__.headers.get('Location',''))
            if not target.startswith(BASE):
                time.sleep(10)
                continue
            print('Redirect path',re.sub('[^A-Za-z_].*','',target[len(BASE):])[:28])
            if target.startswith(BASE+'options?'):
                page=client.load(target)
                if page.select_one('form[name=sadj]'):break
        time.sleep(8)
    else:raise RuntimeError('No standings editor')
    form, = page.select('form[name=sadj]')
    check(form['method'].lower()=='post' and form['action']=='csetup', 'Wrong standings editor')
    hidden = {t['name']: t.get('value','') for t in form.select('input[type=hidden][name]')}
    check(hidden['LEAGUE_ID']==LEAGUE_ID and hidden['C']=='STANDADJ' and hidden['form_name']=='sadj', 'Wrong form')
    found={}
    for row in form.select('tr[id^=row_D_]'):
        key = re.fullmatch(r'row_D_(\d+)_(\d{4})',row['id'])
        check(key and f'row_D_{int(key[1])}_{key[2]}' not in found,'Invalid or repeated adjustment')
        cells=[label(t) for t in row.select('td')]
        check(int(cells[2])==int(key[1]), 'Wrong week')
        found[f'row_D_{int(key[1])}_{key[2]}']=(cells[3],cells[4])
    return form,hidden,found

PLAN={
  "ADL": {
    "0025": [
      [
        1,
        0,
        1,
        "Q4 Bonus Game (#10 - 56 APW) + RS Bonus Game T"
      ],
      [
        1,
        0,
        1,
        "Q4 Bonus Game (#10 - 57 APW) + RS Bonus Game T"
      ]
    ],
    "0004": [
      [
        2,
        0,
        0,
        "Q4 Bonus Game (#12 - 49 APW) + RS Bonus Game W"
      ],
      [
        2,
        0,
        0,
        "Q4 Bonus Game (#14 - 48 APW) + RS Bonus Game W"
      ]
    ],
    "0011": [
      [
        2,
        0,
        0,
        "Q4 Bonus Game (#13 - 49 APW) + RS Bonus Game W"
      ],
      [
        2,
        0,
        0,
        "Q4 Bonus Game (#12 - 49 APW) + RS Bonus Game W"
      ]
    ],
    "0028": [
      [
        1,
        1,
        0,
        "Q4 Bonus Game (#14 - 49 APW) + RS Bonus Game L"
      ],
      [
        0,
        1,
        1,
        "Q4 Bonus Game (#16 - 48 APW) + RS Bonus Game L"
      ]
    ],
    "0006": [
      [
        0,
        1,
        1,
        "Q4 Bonus Game (#16 - 48 APW) + RS Bonus Game L"
      ],
      [
        1,
        1,
        0,
        "Q4 Bonus Game (#13 - 49 APW) + RS Bonus Game L"
      ]
    ],
    "0010": [
      [
        1,
        1,
        0,
        "Q4 Bonus Game (#27 - 28 APW) + RS Bonus Game W"
      ],
      [
        1,
        1,
        0,
        "Q4 Bonus Game (#27 - 28.5 APW) + RS Bonus Game W"
      ]
    ],
    "0019": [
      [
        0,
        2,
        0,
        "Q4 Bonus Game (#30 - 17.5 APW) + RS Bonus Game L"
      ],
      [
        0,
        2,
        0,
        "Q4 Bonus Game (#30 - 17 APW) + RS Bonus Game L"
      ]
    ]
  },
  "FAFL": {
    "0013": [
      [
        0,
        2,
        0,
        "Q4 Bonus Game (#26 - 34 APW) + RS Bonus Game L"
      ],
      [
        0,
        2,
        0,
        "Q4 Bonus Game (#26 - 33 APW) + RS Bonus Game L"
      ]
    ],
    "0004": [
      [
        0,
        2,
        0,
        "Q4 Bonus Game (#30 - 21 APW) + RS Bonus Game L"
      ],
      [
        0,
        2,
        0,
        "Q4 Bonus Game (#30 - 22 APW) + RS Bonus Game L"
      ]
    ]
  }
}

def canonical(value):
    parts,note=value
    counts={'Wins':0,'Losses':0,'Ties':0}
    for part in parts.split(','):
        item=re.fullmatch(r'\+?(\d+) (Wins|Losses|Ties)',part.strip())
        check(item,'Unexpected WLT for Q4 adjustment')
        counts[item[2]]+=int(item[1])
    return [*counts.values(),note]

def pending(rows):
    result={}
    for fid,(prior,wanted) in PLAN[LEAGUE].items():
        key='row_D_12_'+fid
        if key in rows and canonical(rows[key])==wanted:
            continue
        check(key in rows and canonical(rows[key])==prior,'Unknown existing Q4 adjustment')
        result[fid]=wanted
    return result

def add_fields(form,hidden,changes):
    check('input_expires' in hidden and form.select_one('input[name=ASUBMIT]')['value']=='Adjust Standings','Wrong submit form')
    body={**hidden,'ASUBMIT':'Adjust Standings'}
    for fid,(wins,losses,ties,note) in changes.items():
        choose=form.select_one('select[name=WEEK'+fid+']')
        opt,=[x for x in choose.select('option[value]') if x['value'].isdigit() and int(x['value'])==12]
        body['WEEK'+fid]=opt['value']
        for field,val in zip(('W','L','T','EXP'),(wins,losses,ties,note)):
            check(form.select_one('input[name='+field+fid+']'),'Missing adjustment input')
            body[field+fid]=str(val or '')
    return body

def submit(client,body):
    # Never repeat a POST on a transport error. Re-read the standings.
    try:
        client.load(BASE+'csetup',body)
    except Exception as error:
        print('Checking uncertain response',type(error).__name__)
    time.sleep(3)
    return load(client)

def apply(client):
    form,hidden,rows=load(client)
    changes=pending(rows)
    if not changes:
        print(LEAGUE,'all requested rows already correct')
        return
    for w in (3,6,9,12):
        for i in range(1,33):
            key=f'row_D_{w}_{i:04}'
            check(key in rows and rows[key][1].startswith(f'Q{w//3} Bonus Game ('),'Incomplete prior bonus rows')
    form,hidden,live=load(client)
    check(live==rows,'Standings changed since review')
    add_fields(form,hidden,changes)
    remove='Delete Selected Standings Adjustments'
    check(form.select_one('input[name=DSUBMIT]')['value']==remove,'Wrong replacement form')
    body={**hidden,'DSUBMIT':remove}
    expected=rows.copy()
    for fid in changes:
        k='row_D_12_'+fid
        expected.pop(k)
        toggle,=form.find(id=k).select('input[type=checkbox]')
        check(toggle['name']=='D_12_'+fid and not toggle.has_attr('checked'),'Unexpected selector')
        body[toggle['name']]=toggle.get('value','on')
    print(LEAGUE,'replacing obsolete adjustments',sorted(changes))
    form,hidden,interim=submit(client,body)
    check(interim==expected,'MFL did not clear exactly the specified obsolete rows')
    _,_,after=submit(client,add_fields(form,hidden,changes))
    untouched={k:v for k,v in after.items() if k not in {'row_D_12_'+f for f in changes}}
    check(untouched==expected,'Unexpected unrelated change')
    print('Readback',[(k,after.get('row_D_12_'+k)) for k in changes])
    check(not pending(after) and len(after)==len(rows),'Recheck standings')
    print('Verified all replacements and all other adjustments')

def main():
    client=Editor()
    page=client.load(HOME)
    switch=links(page,'Become Commissioner')
    if switch:
        url,=switch
        check(url.startswith(BASE+'logout?') and 'BECOME=' in url,'Wrong role')
        client.load(url,role=True)
        client.load(HOME)
    if os.environ['PUBLISH']=='true':
        apply(client)
    else:
        print(LEAGUE,'expected changes',sorted(pending(load(client)[2])))

if __name__=='__main__':main()
