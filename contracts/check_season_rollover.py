"""Exercise both real parsers without network calls. Future schedules are synthetic."""
import datetime as dt
import json
from pathlib import Path
import subprocess
import sys

scheduler = Path(__file__).resolve().parents[1] / 'scripts/CloudPolling.gs'


def fixture(year):
    start = dt.datetime(year, 9, 1, 21, tzinfo=dt.timezone.utc)
    start += dt.timedelta(days=(6-start.weekday())%7 + (7 if year%2 else 0))
    weeks = []
    for w in range(1, 18):
        # Deliberately skip a complete week after Week 6 in alternate seasons.
        kickoff = start + dt.timedelta(weeks=w-1 + int(year%2 and w>6))
        weeks.append(dict(week=w, matchup=[
            dict(kickoff=str(int(kickoff.timestamp())), team=[{'id':str(i)}, {'id':str(i+1)}])
            for i in range(0,32,2)]))
    return {'fullNflSchedule':{'nflSchedule':weeks}}


js = """
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
for(const path of process.argv.slice(1))vm.runInThisContext(fs.readFileSync(path,'utf8'));
global.Utilities={formatDate:d=>d.toISOString().slice(0,10)};
for(const [key,payload] of Object.entries(JSON.parse(fs.readFileSync(0,'utf8')))){
  const year=Number(key);
  for(const f of [cloudSeasonYear_,bonusSeasonYear_]){
    assert.equal(f(new Date(Date.UTC(year,1,1,4,59))),year-1);
    assert.equal(f(new Date(Date.UTC(year,1,1,5))),year);
  }
  const dates=leagueParseDates_(year,payload);
  leagueCorrectionDates_.year=year;
  leagueCorrectionDates_.dates=dates;
  for(const [week,date] of Object.entries(dates)){
    assert.equal(cloudTargetWeekParts_(year,...date.split('-').map(Number)),Number(week));
  }
  for(const [week,date] of Object.entries(bonusDueDates_(year))) assert.equal(date,dates[week]);
  payload.fullNflSchedule.nflSchedule.pop();
  assert.throws(()=>leagueParseDates_(year,payload));
  console.log(JSON.stringify(dates));
}
"""
check = """
from football_season import season_year,schedule_dates
import datetime as dt, json, sys
for key, (payload, dates) in json.load(sys.stdin).items():
    year=int(key)
    parsed=schedule_dates(payload,year)
    assert dates=={str(w):day.isoformat() for w,day in parsed.items()}
    assert all(day.weekday()==3 for day in parsed.values())
    assert season_year(dt.datetime(year,2,1,5,tzinfo=dt.timezone.utc))==year
    payload['fullNflSchedule']['nflSchedule'].pop()
    try: schedule_dates(payload,year)
    except ValueError: pass
    else: raise AssertionError('Accepted incomplete season')
"""
cases = {year:fixture(year) for year in range(2027,2061)}
for folder in sys.argv[1:]:
    root = Path(folder).resolve()
    rows = subprocess.check_output(['node','-e',js,scheduler,root/'scripts/BonusMFL.gs'],
                                   input=json.dumps(cases),text=True).splitlines()
    assert len(rows)==len(cases)
    pairs = {year:[cases[year],json.loads(row)] for year,row in zip(cases,rows)}
    subprocess.run([sys.executable,'-c',check],input=json.dumps(pairs),text=True,cwd=root/'scripts',check=True)
    print(root.name, 'synthetic MFL schedules 2027–2060 passed')
