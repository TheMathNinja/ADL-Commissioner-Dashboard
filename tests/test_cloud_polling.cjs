const assert=require('assert'),fs=require('fs'),vm=require('vm');
const source=fs.readFileSync('scripts/CloudPolling.gs','utf8');
const alerts=[];
const context=vm.createContext({MailApp:{sendEmail:(...args)=>alerts.push(args)}});vm.runInContext(source,context);
assert.equal(vm.runInContext('CLOUD_SCHEDULER.intervalMinutes',context),5);
const quotaHeaders={'X-RateLimit-Remaining':'0','X-RateLimit-Reset':'200'};
let calls=[];
context.UrlFetchApp={fetch:(url,opts)=>{
  calls.push({url,opts});
  if(url.includes('raw.githubusercontent.com')) return {getResponseCode:()=>200,getContentText:()=>'{\"week\":11}'};
  if(opts.headers) return {getResponseCode:()=>403,getAllHeaders:()=>quotaHeaders};
  return {getResponseCode:()=>200,getContentText:()=>'{\"workflow_runs\":[]}'};
}};
assert.equal(vm.runInContext("cloudRepoJson_('ADL-GM-Dashboard','data/refresh_receipts/preliminary.json','secret').week",context),11);
assert.equal(calls.length,1);
assert(!calls[0].opts.headers.Authorization);
assert.throws(()=>vm.runInContext("cloudRepoJson_('Chicago-Bears-Lineup-Guardian','data/refresh_receipts/preliminary.json','secret')",context),/HTTP 403/);
assert(!calls.at(-1).url.includes('raw.githubusercontent.com'));
assert.equal(vm.runInContext("cloudWorkflowRuns_({repo:'FAFL-GM-Dashboard',workflow:'refresh.yml'},'secret',10).length",context),0);
assert.equal(calls.at(-1).opts.headers,undefined);
assert.equal(context.cloudRateReset_({getResponseCode:()=>403,getAllHeaders:()=>quotaHeaders},100000),200000);
assert.equal(context.cloudRateReset_({getResponseCode:()=>403,getAllHeaders:()=>({})},100000),0);
const quotaState={};
context.quotaProps={getProperty:key=>quotaState[key]||null,setProperty:(key,value)=>{quotaState[key]=value;}};
let posts=0;
context.console={warn:()=>{},log:()=>{}};
context.UrlFetchApp.fetch=()=>{posts++;return {
  getResponseCode:()=>403,getContentText:()=>'{\"message\":\"Rate limited\"}',getAllHeaders:()=>({'Retry-After':'90'})
};};
const tryDispatch=`dispatchOnce_({repo:'ADL-GM-Dashboard',workflow:'poll_preliminary_scores.yml'},'secret',new Date(),quotaProps)`;
assert.equal(vm.runInContext(tryDispatch,context),false);
assert.equal(vm.runInContext(tryDispatch,context),false);
assert.equal(posts,1);
assert(!Object.keys(quotaState).some(key=>key.startsWith('CLOUD_SCHEDULER_SENT_')));
assert.equal(alerts.length,0);
const window=(day,clock,year=2026,month=10)=>vm.runInContext(`cloudPollWindowParts_(${day},'${clock}',${year},${month})`,context);
assert.equal(window(1,'23:14'),'');
assert.equal(window(1,'23:15'),'preliminary');
assert.equal(window(1,'23:20'),'preliminary');
assert.equal(window(1,'23:25'),'preliminary');
assert.equal(window(1,'23:30'),'preliminary');
assert.equal(window(2,'23:59'),'preliminary');
assert.equal(window(4,'03:44'),'');
assert.equal(window(4,'03:45'),'');
assert.equal(window(4,'03:59'),'');
assert.equal(window(4,'04:00'),'corrections');
assert.equal(window(5,'00:00'),'');
assert.equal(window(2,'12:00',2026,8),'');
assert.equal(window(2,'12:00',2027,1),'preliminary');
assert.equal(window(2,'12:00',2027,2),'');
const cron=(expr,m,h,dom,mon,dow)=>vm.runInContext(`cronMatchesUtcParts_('${expr}',${m},${h},${dom},${mon},${dow})`,context);
assert(cron('0 10 * * *',0,10,1,10,4));
assert(!cron('0 10 * * *',1,10,1,10,4));
assert(cron('5 */6 * 9-12,1 *',5,18,1,10,4));
assert(cron('5 */6 * 9-12,1 *',5,0,1,1,4));
assert(!cron('5 */6 * 9-12,1 *',5,1,1,10,4));
assert(!cron('5 */6 * 9-12,1 *',5,18,1,8,4));
assert(cron('7 16 31 8 *',7,16,31,8,1));
assert(!cron('7 16 31 8 *',7,16,30,8,1));
const localInputs=(year,month,day)=>vm.runInContext(`JSON.stringify(cloudLocalInputsParts_({workflow:'daily_adl_league_maintenance.yml',inputs:{send_email:'true',enable_mfl_salary_writes:'false'}},${year},${month},${day}))`,context);
assert.equal(localInputs(2026,7,1),'{"send_email":"true","enable_mfl_salary_writes":"false"}');
assert.equal(localInputs(2027,6,30),'{"send_email":"true","enable_mfl_salary_writes":"false"}');
assert.equal(localInputs(2027,7,1),'{"send_email":"true","enable_mfl_salary_writes":"true"}');
const targetWeek=(year,month,day)=>vm.runInContext(`cloudTargetWeekParts_(2026,${year},${month},${day})`,context);
assert.equal(targetWeek(2026,9,13),0);
assert.equal(targetWeek(2026,9,14),1);
assert.equal(targetWeek(2026,10,1),3);
assert.equal(targetWeek(2027,1,4),17);
assert.equal(targetWeek(2027,1,11),0);
const localMatch=(job,year,month,day,hour,minute)=>vm.runInContext(`localJobMatchesParts_(${JSON.stringify(job)},${year},${month},${day},${hour},${minute})`,context);
assert(localMatch({hour:6,minute:15,months:[2,3,4,5,6,7,8]},2026,6,1,6,15));
assert(!localMatch({hour:6,minute:15,months:[2,3,4,5,6,7,8]},2026,10,1,6,15));
assert(localMatch({hour:12,minute:7,month:8,day:31},2026,8,31,12,7));
assert(!localMatch({hour:12,minute:7,month:8,day:31},2026,8,30,12,7));
const dueWithAdvancedCursor=vm.runInContext(`latestDueMinute_({hour:5,minute:17},new Date('2026-10-04T09:30:58Z'),new Date('2026-10-04T09:29:58Z'),function(job,date){return date.getUTCHours()===9&&date.getUTCMinutes()===17;}).toISOString()`,context);
assert.equal(dueWithAdvancedCursor,'2026-10-04T09:17:00.000Z');
const dueAfterLongOutage=vm.runInContext(`latestDueMinute_({hour:5,minute:17},new Date('2026-10-04T12:00:58Z'),new Date('2026-10-04T11:59:58Z'),function(job,date){return date.getUTCHours()===9&&date.getUTCMinutes()===17;}).toISOString()`,context);
assert.equal(dueAfterLongOutage,'2026-10-04T09:17:00.000Z');
vm.runInContext(`
  cloudWorkflowRuns_=function(){return [1,2,3].map(function(id){return {
    id:id,status:'completed',conclusion:'failure',head_sha:'abcdef123456'
  };});};
  testProps={
    values:{CLOUD_CIRCUIT_PROBE_ADL_GM_Dashboard_poll_score_corrections_yml_interval:String(new Date('2026-10-22T14:59:00Z').getTime())},
    getProperty:function(key){return this.values[key]||null;},
    setProperty:function(key,value){this.values[key]=value;},
    deleteProperty:function(key){delete this.values[key];}
  };
  PropertiesService={getScriptProperties:function(){return testProps;}};
`,context);
const circuitOpen=vm.runInContext(`cloudPollingCircuitOpen_(
  {repo:'ADL-GM-Dashboard',workflow:'poll_score_corrections.yml'},null,testProps,new Date('2026-10-22T15:00:00Z'))`,context);
assert.equal(circuitOpen,true);
assert.equal(alerts.length,1);
const hourlyProbe=vm.runInContext(`cloudPollingCircuitOpen_(
  {repo:'ADL-GM-Dashboard',workflow:'poll_score_corrections.yml'},null,testProps,new Date('2026-10-22T16:00:00Z'))`,context);
assert.equal(hourlyProbe,false);
const inFlight=(runs)=>vm.runInContext(`cloudWorkflowInFlightFromRuns_(${JSON.stringify(runs)})`,context);
assert(inFlight([{status:'completed'},{status:'queued'}]));
assert(inFlight([{status:'in_progress'}]));
assert(!inFlight([{status:'completed',conclusion:'success'},{status:'completed',conclusion:'failure'}]));
const receipt=(value,job,process,week)=>vm.runInContext(`cloudRefreshReceiptMatches_(${JSON.stringify(value)},${JSON.stringify(job)},'${process}',${week})`,context);
assert(receipt({season:2026,league_id:'60206',week:3,status:'success',process:'preliminary'},{leagueId:'60206'},'preliminary',3));
assert(!receipt({season:2026,league_id:'60206',week:3,status:'success',process:'corrections',bonus_mfl_verified:false},{leagueId:'60206'},'corrections',3));
assert(receipt({season:2026,league_id:'60206',week:3,status:'success',process:'corrections',bonus_mfl_verified:true},{leagueId:'60206'},'corrections',3));
const jobs=vm.runInContext('allCloudJobs_().map(j=>j.repo+"/"+j.workflow)',context);
assert.equal(jobs.length,10);
assert(jobs.includes('ADL-Commissioner-Dashboard/fafl-inactivity-watch.yml'));
['ADL-GM-Dashboard/poll_preliminary_scores.yml','FAFL-GM-Dashboard/poll_score_corrections.yml',
 'ADL-GM-Dashboard/daily_adl_league_maintenance.yml',
 'ADL-Commissioner-Dashboard/offseason-inactivity-monitor.yml','ADL-Commissioner-Dashboard/lineup-designation-snapshots.yml',
 'ADL-Commissioner-Dashboard/dashboard_watchdog.yml'].forEach(job=>assert(jobs.includes(job),job));
assert(!jobs.includes('ADL-Commissioner-Dashboard/email_workflow_failures.yml'));
const watchdog=vm.runInContext('CLOUD_SCHEDULER.localJobs.find(j=>j.workflow==="dashboard_watchdog.yml")',context);
assert.equal(watchdog.hour,6);
assert.equal(watchdog.minute,57);
console.log('Cloud league scheduler tests passed.');
const crypto=require('crypto');let dateCalls=0;
const formatter=new Intl.DateTimeFormat('en-US',{timeZone:'America/New_York',year:'numeric',month:'numeric',day:'numeric',hour:'numeric',minute:'numeric',hourCycle:'h23'});
context.Utilities={formatDate(date,tz,pattern){assert.equal(pattern,'yyyy,M,d,H,m');dateCalls++;const parts=Object.fromEntries(formatter.formatToParts(date).map(p=>[p.type,p.value]));return ['year','month','day','hour','minute'].map(k=>Number(parts[k])).join(',');},DigestAlgorithm:{SHA_256:'sha256'},Charset:{UTF_8:'utf8'},computeDigest:(alg,text)=>[...crypto.createHash(alg).update(text).digest()]};
vm.runInContext(`localJobMatchesDate_.cache=Object.create(null); for(const hour of [5,6,8,14,20])latestDueMinute_({timezone:'America/New_York',hour:hour,minute:17},new Date('2026-10-29T15:44:00Z'),null,localJobMatchesDate_);`,context);
assert(dateCalls<=1561,'Timezone conversion should be shared across every job, not repeated for every job/field');
const feed={playerScores:{week:'7',playerScore:[{id:'20',score:'2.00'},{id:'3',score:'0.0'},{id:'100',score:'-1.5'}]}};
context.UrlFetchApp={fetch:()=>({getResponseCode:()=>200,getContentText:()=>JSON.stringify(feed)})};
const digest=vm.runInContext(`cloudPlayerScoreDigest_({leagueId:'60206'},7)`,context);
assert.equal(digest,crypto.createHash('sha256').update('{"100":"-1.5","20":"2","3":"0"}').digest('hex'));
context.cloudRepoJson_=(repo,path)=>path.includes('processed_player_scores')?{season:2026,league_id:'60206',weeks:{7:{digest}}}:{season:2026,league_id:'60206',week:7,status:'success',process:'corrections',bonus_mfl_verified:true};
assert(vm.runInContext(`cloudRefreshComplete_({repo:'ADL-GM-Dashboard',leagueId:'60206'},'corrections',7,null,testProps)`,context));
feed.playerScores.playerScore[0].score='3';
assert(!vm.runInContext(`cloudRefreshComplete_({repo:'ADL-GM-Dashboard',leagueId:'60206'},'corrections',7,null,testProps)`,context),'A cached successful receipt must not hide a subsequent stat correction');
context.UrlFetchApp.fetch=()=>{throw Error('Google-to-MFL probe unavailable');};context.console={warn:()=>{}};
assert(!vm.runInContext(`cloudRefreshComplete_({repo:'ADL-GM-Dashboard',leagueId:'60206'},'corrections',7,null,testProps)`,context),'A failed direct probe must fall back to the independent checker, not stop polling');
console.log('Timezone conversion cache and continued Thursday score freshness checks passed.');
let lockHeld=false,dispatchCount=0;
context.LockService={getScriptLock:()=>({tryLock:()=>{lockHeld=true;return true;},releaseLock:()=>{lockHeld=false;}})};
context.cloudPollWindow_=()=>'';context.cloudTargetWeek_=()=>7;context.latestDueMinute_=()=>new Date();context.cloudLocalInputs_=()=>({});
context.dispatchOnce_=()=>{assert(!lockHeld,'Cloud network work must not hold the lock needed by Guardian');dispatchCount++;};
context.testProps.values.GITHUB_WORKFLOW_TOKEN='test';
vm.runInContext('runCloudLeagueScheduler()',context);
assert(dispatchCount>0);assert(!context.testProps.values.CLOUD_SCHEDULER_EXECUTION_LEASE);
context.testProps.values.CLOUD_SCHEDULER_EXECUTION_LEASE=JSON.stringify({owner:'other',until:Date.now()+60000});dispatchCount=0;
vm.runInContext('runCloudLeagueScheduler()',context);assert.equal(dispatchCount,0);assert(!lockHeld);
console.log('Per-scheduler lease prevents overlap without blocking Guardian on long network calls.');

// New York uses whole-hour offsets across both DST transitions. Keep the
// existing formatter authoritative for every possible matching minute.
{
 const ny = new Intl.DateTimeFormat('en-US',{timeZone:'America/New_York',year:'numeric',month:'numeric',day:'numeric',hour:'numeric',minute:'numeric',hourCycle:'h23'});
 let calls=0;
 function format(date){
   const p=Object.fromEntries(ny.formatToParts(date).map(v=>[v.type,v.value]));
   return [p.year,p.month,p.day,p.hour,p.minute].join(',');
 }
 const ctx=vm.createContext({Utilities:{formatDate(d){calls++;return format(d)}}});
 vm.runInContext(source,ctx);
 for(const iso of ['2026-03-08T07:59Z','2026-11-01T07:59Z','2027-01-01T06:00Z']){
   const date=new Date(iso);
   const expected=(j,d)=>ctx.localJobMatchesParts_(j,...format(d).split(',').map(Number));
   for(const hour of [0,1,2,3,23]){
     const job={timezone:'America/New_York',hour,minute:17};
     assert.equal(ctx.latestDueMinute_(job,date,null,ctx.localJobMatchesDate_)?.getTime(),ctx.latestDueMinute_(job,date,null,expected)?.getTime());
   }
 }
 assert.ok(calls<=81,'avoid formatting impossible minutes');
 const old=calls;
 ctx.localJobMatchesDate_({timezone:'Asia/Kathmandu',minute:17,hour:2},new Date('2026-10-01T20:32Z'));
 assert.equal(calls,old+1);
}
