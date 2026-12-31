"""Freeze ADL salary rankings separately from weekly cap charges. Never reprice a contract."""
import csv
import io
import json
import math
import os
import subprocess
import time
from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

from adl_closeout import FINAL, END, now, check, BASE
from adl_week16_deposits import Ledger, draft
from nfl_teams import mfl_team, MFL_TEAMS

BOOK = '1Pyw8qVfiBlXNuX0lW0LdjRnBiijfbo2BXHfZMWwLLaw'
GM = 'TheMathNinja/ADL-GM-Dashboard'
OUTPUT = Path('data/salary_snapshots/end26.json')
POSITIONS = 'QB RB WR TE PK/PN PK PN DT DE LB CB S'.split()
TITLE = 'End26 Sal'
TEMPLATE = 'End25 Sal'
TEMPLATE_ID = 1175780818
NEW_ID = 2026010701


def export(kind):
    body = json.loads(draft.read(BASE+'export?TYPE='+kind+'&L=60206&JSON=1'))
    return body[kind]


def freeze(franchises, rosters, players, final):
    teams = {f['id']:f for f in franchises}
    check(len(teams)==32 and {f['abbrev'] for f in franchises}==MFL_TEAMS,'Check ADL teams')
    check(len(rosters)==32 and {f['id'] for f in rosters}==teams.keys(),'Incomplete ADL rosters')
    pool = {p['id']:p for p in players}
    seen, rows = set(), []
    for f in sorted(rosters,key=lambda item:item['id']):
        fid = f['id']
        team = teams[fid]
        conf = 'NFC' if int(fid)<=16 else 'AFC'
        check(1<=int(fid)<=32 and str(f['week']) in ('17','18'),'Unexpected MFL week or team')
        active = [p for p in f['player'] if p['status']=='ROSTER']
        if final:
            check(40<=len(active)<=45 and sum(int(p['contractYear']) for p in active)<=120,
                  'Commissioner roster review required for '+team['abbrev'])
        for contract in sorted(f['player'],key=lambda item:item['id']):
            pid = contract['id']
            check((conf,pid) not in seen,'Duplicate player in conference')
            seen.add((conf,pid))
            p = pool[pid]
            pos = 'DT' if p['position']=='DEF' else p['position']
            salary = Decimal(contract['salary'])
            check(salary.is_finite() and 0<salary<300 and salary==salary.quantize(Decimal('.01')),
                  'Missing or invalid salary. Review MFL first.')
            check(pos in POSITIONS and pos!='PK/PN' and p['name'].strip(),'Unknown player or position')
            check(contract['status'] in ('ROSTER','INJURED_RESERVE','TAXI_SQUAD'),'Unknown roster list')
            nfl = mfl_team(p['team'],strict=True)
            rows.append(dict(franchise_id=fid,franchise_name=team['name'],franchise=team['abbrev'],
                             conference=conf, player_id=pid, player_name=p['name'], player_team=nfl,
                             player_pos=pos, roster_status=contract['status'],salary=float(salary),
                             years=int(contract['contractYear'])))
    return rows


def curves(rows):
    result = []
    for position in POSITIONS:
        group = sorted((p for p in rows if p['player_pos'] in position.split('/')),
                       key=lambda p:(-p['salary'],p['player_name'],p['franchise'],p['player_id']))
        check(4<=len(group)<=400,'Unexpected '+position+' salary count')
        # Exactly the synthetic rank 0 and -1 formulas in the historical template.
        a,b,c,d = [p['salary'] for p in group[:4]]
        step = (2*b-c-d)/3
        for rank in (-1,0):
            result.append(dict(salary_source=TITLE,position=position,rank=rank,
                               player=None,conference=None,salary=a+(1-rank)*step))
        for rank,p in enumerate(group,1):
            result.append(dict(salary_source=TITLE,position=position,rank=rank,
                               player=' '.join(p[k] for k in ('player_name','player_team','player_pos')),
                               conference=p['conference'],salary=p['salary']))
    return result


def get_gm(path):
    return subprocess.check_output(['gh','api','repos/'+GM+'/contents/data/'+path+'?ref=main',
                                    '-H','Accept: application/vnd.github.raw+json'],text=True)


def reconcile(rows,gm_csv):
    live = Counter((p['franchise'],p['player_id'],p['salary'],p['years']) for p in rows)
    gm = Counter((p['franchise'],p['player_id'],float(p['prev_salary']),int(p['prev_years']))
                 for p in csv.DictReader(io.StringIO(gm_csv)))
    check(gm==live,'Live and GM salaries or years disagree. Refresh rosters and review before publication.')


def cap_check(book,week):
    data, = book.get("'Cap Rollover'!A3:HB34")
    check(len(data)==32 and {r[0] for r in data}==MFL_TEAMS,'Missing Cap Rollover teams')
    for row in data:
        check(all(isinstance(row[w*12],(float,int)) and row[w*12]>0 for w in range(1,week+1)),
              'Outstanding weekly cap charges for '+row[0])
        check(isinstance(row[205],(float,int)) and isinstance(row[207],(float,int)),
              'Missing average or franchise cap')
        if week==17:
            check(abs(row[205]-sum(row[w*12] for w in range(1,18))/17)<=0.005001,
                  'Annual cap average mismatch for '+row[0])
            if row[205]>row[207]:
                print('::warning::Commissioner payout review required for annual overage '+row[0])


def requests(curve):
    result = [{'duplicateSheet':{'sourceSheetId':TEMPLATE_ID,'newSheetId':NEW_ID,'newSheetName':TITLE}}]
    for i,pos in enumerate(POSITIONS):
        values = [p for p in curve if p['position']==pos and p['rank']>0]
        records = [{'values':[{'userEnteredValue':{'stringValue':p['player']}},
                              {'userEnteredValue':{'stringValue':p['conference']}},
                              {'userEnteredValue':{'numberValue':p['salary']}}]} for p in values]
        # A bounded update clears any remaining old rows, keeping all formatting.
        result.append({'updateCells':{'range':{'sheetId':NEW_ID,'startRowIndex':4,'endRowIndex':404,
                                              'startColumnIndex':4*i+1,'endColumnIndex':4*i+4},
                                      'rows':records,'fields':'userEnteredValue'}})
    return result


def validate_grid(values, curve):
    check(len(values)==404 and values[0][1::4]==POSITIONS,'Invalid salary layout')
    for i,pos in enumerate(POSITIONS):
        start = i*4+1
        expected = [x for x in curve if x['position']==pos]
        for rank,row in enumerate(values[2:],-1):
            check(row[0]==rank,'Wrong salary rank')
            cells = (row+['']*48)[start:start+3]
            if rank+1 >= len(expected):
                check(cells==['','',''],'Old salary data retained')
                continue
            ref = expected[rank+1]
            check(cells[:2]==[ref['player'] or '',ref['conference'] or ''] and
                  math.isclose(cells[2],ref['salary'],rel_tol=0,abs_tol=1e-8),
                  f'Check {TITLE} {pos} rank {rank}')


def publish(book, curve, write):
    url = book.url.removesuffix('/values')
    check(url.endswith('/'+BOOK),'Wrong workbook')
    resp = book.session.get(url, params={'fields':'sheets(properties(sheetId,title,gridProperties))'},timeout=30)
    resp.raise_for_status()
    tabs = {s['properties']['title']:s['properties'] for s in resp.json()['sheets']}
    template = tabs[TEMPLATE]
    check(template['sheetId']==TEMPLATE_ID and template['gridProperties']['rowCount']==404
          and template['gridProperties']['columnCount']==48,'Salary template changed')
    layout, = book.get("'End25 Sal'!A1:AV4", mode='FORMULA')
    check(layout[0][1::4]==POSITIONS and all(str(v).startswith('=') for row in layout[2:4]
          for v in row[3::4]),'Review salary template formulas')
    if TITLE not in tabs:
        check(not OUTPUT.exists(),'Published End26 Sal tab missing')
        if not write:
            print('End26 Sal does not exist yet. Verified template. No changes.')
            return
        check(FINAL<=now()<END,'Outside final salary window')
        res = book.session.post(url+':batchUpdate',json={'requests':requests(curve)},timeout=90)
        res.raise_for_status()
    else:
        check(tabs[TITLE]['sheetId']==NEW_ID,'Existing End26 Sal tab is independently managed')
    values, = book.get("'End26 Sal'!A1:AV404")
    validate_grid(values, curve)
    print('Verified all 12 End26 Sal tables including formulas and trailing rows.')


def main(write):
    if write and not (FINAL-timedelta(minutes=45)<=now()<END):
        return
    if write and now()<FINAL:
        time.sleep(max(0,(FINAL-now()).total_seconds()))
    if write:
        check(FINAL<=now()<END,'Outside publication window')
        marker = Path('data/cap_accounting/2026/2026w17_ADLsalarycapcomplete.csv')
        with marker.open() as f:
            receipt, = csv.DictReader(f)
        check(receipt['season']=='2026' and receipt['week']=='17' and
              datetime.fromisoformat(receipt['completed_at_utc'])<=now(),'Missing Week 17 certification')
    book = Ledger()
    cap_check(book,17 if write else 16)
    if OUTPUT.exists():
        data = json.loads(OUTPUT.read_text())
        check(data['season']==2026 and data['curve']==curves(data['rosters']),'Stored curve mismatch')
        publish(book,data['curve'],False)
        print('Existing publication retained')
        return
    league = export('league')
    check(league['id']=='60206','Wrong league')
    rosters = export('rosters')['franchise']
    rows = freeze(league['franchises']['franchise'],rosters,export('players')['player'],write)
    try:
        reconcile(rows,get_gm('current_rosters.csv'))
    except RuntimeError:
        if write and os.getenv('GITHUB_OUTPUT'):
            with open(os.environ['GITHUB_OUTPUT'],'a') as out:
                print('stale=true',file=out)
        raise
    if write:
        meta, = csv.DictReader(io.StringIO(get_gm('roster_metadata.csv')))
        asof = datetime.fromisoformat(meta['refreshed_at'].replace(' UTC','+00:00'))
        check(meta['season']=='2026' and datetime(2027,1,5,5,tzinfo=FINAL.tzinfo)<=asof<=now(),
              'GM roster refresh must follow the final waiver run')
        check(rows==freeze(league['franchises']['franchise'],export('rosters')['franchise'],
                           export('players')['player'],True),'MFL changed during verification')
    curve = curves(rows)
    print('ADL 2026. Verified',len(rows),'contracts and',len(curve),'ranking rows across 32 teams')
    publish(book,curve,write)
    if write:
        OUTPUT.parent.mkdir(parents=True,exist_ok=True)
        with OUTPUT.open('x') as f:
            json.dump(dict(season=2026,source=TITLE,published_at=now().isoformat(),sheet_id=NEW_ID,
                           rosters=rows,curve=curve),f,ensure_ascii=False,separators=(',',':'))
            f.write('\n')


if __name__=='__main__':
    main(os.environ.get('MODE')=='scheduled')
