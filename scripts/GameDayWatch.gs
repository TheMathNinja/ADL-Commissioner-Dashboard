// Add alongside CloudPolling.gs and GameDayRecovery.gs. No Actions dispatch,
// hosted compute or email. Store only public estimates on the data branch.
function installGameDayWatch(){
  const props=PropertiesService.getScriptProperties();
  if(!props.getProperty('GITHUB_WORKFLOW_TOKEN'))throw Error('Existing GitHub connection required');
  runGameDayWatch();
  if(!ScriptApp.getProjectTriggers().some(t=>t.getHandlerFunction()==='runGameDayWatch'))
    ScriptApp.newTrigger('runGameDayWatch').timeBased().everyMinutes(5).create();
}
function runGameDayWatch(){
  const props=PropertiesService.getScriptProperties();
  const now=Date.now(),month=new Date(now).getUTCMonth();
  if(month>0&&month<8)return;
  const lock=LockService.getUserLock();
  if(!lock.tryLock(1000))return;
  try{
    for(const league of ['FAFL','ADL']){
      const key='GameDayHealth_'+league;
      const state=JSON.parse(props.getProperty(key)||'{}');
      if(state.retryAt>now)continue;
      try{
        const health=checkGameDay_(league,props.getProperty('GITHUB_WORKFLOW_TOKEN'),now);
        props.setProperty(key,JSON.stringify({checked:now,failures:0,...health}));
      }catch(e){
        const failures=(state.failures||0)+1;
        props.setProperty(key,JSON.stringify({checked:now,failures,retryAt:now+Math.min(3,failures)*300000}));
        console.warn(league+' GameDay unavailable, retry '+failures);
      }
    }
  }finally{lock.releaseLock()}
}
function checkGameDay_(league,token,now){
  const repo='TheMathNinja/'+league+'-GM-Dashboard',branch='live-bonus-watch';
  function get(url,options){
    const {allowMissing,...request}=options||{};const res=UrlFetchApp.fetch(url,{muteHttpExceptions:true,...request});
    if(res.getResponseCode()===404&&options?.allowMissing)return null;
    if(![200,201].includes(res.getResponseCode()))throw Error('Read or write unavailable');
    return JSON.parse(res.getContentText());
  }
  const url='https://raw.githubusercontent.com/'+repo+'/'+branch+'/';
  const base=get(url+'gameday.json?monitor='+Math.floor(now/300000));
  const age=now-Date.parse(base.fetchedAt);
  if(base.league!==league||base.teams.length!==32||!(age>=0&&age<86400000))throw Error('Stale data');
  if(base.complete||age<300000)return {status:'current',source:base.fetchedAt};
  const feed=get('https://mfl-live-refresh.fili-mikey.chatgpt.site/live?league='+league+'&week='+base.week+'&refresh='+now);
  const lookup=get('https://themathninja.github.io/'+league+'-GM-Dashboard/assets/settled-nig.json');
  const patch=settledForecast(base,feed,lookup,Date.now());
  const count=Object.keys(patch.updates).length;
  if(count){
    const api='https://api.github.com/repos/'+repo+'/contents/recovery.json';
    const headers={Authorization:'Bearer '+token,Accept:'application/vnd.github+json'};
    const prior=get(api+'?ref='+branch,{headers,allowMissing:true});
    const body={message:'Refresh verified GameDay estimates [skip ci]',branch,content:Utilities.base64Encode(JSON.stringify(patch))};
    if(prior)body.sha=prior.sha;
    get(api,{method:'put',headers,contentType:'application/json',payload:JSON.stringify(body)});
  }
  return {status:count?'recovered':'verified',count,source:base.fetchedAt,scores:patch.checked};
}
