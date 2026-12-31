// Shared between the free scheduler and browser. Never extrapolate a live clock.
function settledForecast(base,feed,lookup,now,live=null){
 const age=now-Date.parse(base.fetchedAt),m=base.liveProbabilityModel.parameters;
 if(!(age>=0&&age<86400000)||base.league!==feed.league||base.week!==feed.week||base.season!==feed.season||
    base.teams.length!==32||feed.teams.length!==32||base.unverifiedFinalScores||
    ![feed.scoresCheckedAt,feed.checkedAt,feed.lineupsCheckedAt,feed.rostersCheckedAt].every(s=>{
     const ms=now-Date.parse(s);return ms>=-3000&&ms<=90000&&ms<age;
    }))throw Error('Incompatible snapshot');
 const updates={},counts={},prior={},teams={},cal=base.liveProbabilityModel.pregameCalibration;
 const fitKey=String(base.season*100+Math.min(15,base.week));
 const rosters=new Map(feed.rosters.map(t=>[t.id,new Set(t.players.filter(p=>p.status==='ROSTER').map(p=>p.id))]));
 for(const t of base.teams){
  for(const p of t.starters)prior[p.id]=(prior[p.id]||0)+1;
 }
 for(const t of feed.teams){
  const starters=t.players.filter(p=>p.status==='starter');
  if(teams[t.id]||!starters.length||new Set(starters.map(p=>p.id)).size!==starters.length||
    !starters.every(p=>rosters.get(t.id)?.has(p.id)&&Number.isFinite(p.score))||
    !Number.isFinite(t.score)||Math.abs(starters.reduce((n,p)=>n+p.score,0)-t.score)>.051)throw Error('Incomplete lineup');
  teams[t.id]={starters,score:t.score};
  for(const p of starters)counts[p.id]=(counts[p.id]||0)+1;
 }
 const dot=(x,w)=>x.reduce((s,v,i)=>s+v*w[i],0);
 // Local estimate only. MFL supplies one consistent clock and scoring sample.
 function liveMoments(p,row){
  const f=row.gameSecondsRemaining/3600,a=1-f,mu=p.calibratedPregameProjection??p.pregameProjection??0;
  const spec=m.conditionalPositions[p.position],ot=m.conditionalOT;
  const inactive=['O','I','S','H','IR','PUP','NFI'].includes(feed.profiles[p.id].injuryStatus);
  const player={...p,seconds:row.gameSecondsRemaining,score:row.score,projectionSeconds:inactive?0:row.gameSecondsRemaining,
   gameStatus:'Live',liveProjection:row.score,calibratedPregameProjection:mu,f};
  if(inactive)return player;
  if(!spec||p.pregameProjection==null)return {...player,liveProjection:row.score+mu*f};
  // Match the server's neutral default if the NFL score is unavailable.
  const lead=live.leads?.[p.nflGame]?.[p.nflTeam]??0;
  const g=Math.min(5,Math.abs(lead)/7),ll=Math.max(-3,Math.min(3,lead/14));
  const pot=1/(1+Math.exp(-Math.log(ot.p0/(1-ot.p0))-dot([a,a*a,g,g*g,g*a,g*a*a,g===0?a:0,g<=3/7?a*a:0,g<=8/7?a*a:0],ot.coef)));
  const knots=[0,1/30,1/12,1/6,1/3,.5,2/3,5/6,1];
  const tents=knots.slice(1,-1).map((k,i)=>Math.max(0,Math.min((f-knots[i])/(k-knots[i]),(knots[i+2]-f)/(knots[i+2]-k))));
  const surprise=row.score-a*mu,x=[...tents,...tents.map(v=>v*mu)];
  if(spec.full)x.push(f*surprise,f*a*ll*mu,f*a**3*ll*mu);
  const mean=mu*(1-spec.rho)*f+dot(x.map((v,i)=>v/spec.scale[i]),spec.coef)+spec.beta*mu*pot;
  const q=(mu/spec.ref)**2;
  const sd=Math.sqrt(Math.max(.0025,spec.ref**2*dot([f,f*f,q*f,q*f*f,(surprise/spec.ref)**2*f*f,pot,pot*q],spec.var)));
  return {...player,sd,liveProjection:row.score+mean};
 }
 // A league may roster multiple copies. Reuse only same-week pregame
 // inputs by player ID. Eligibility and starter status come from the fresh feed.
 const directory=new Map();
 for(const team of base.teams)for(const player of [...team.starters,...team.bench]){
  if(player.gameStatus==='Pregame'&&player.kickoff*1000>now&&player.seconds===3600&&
     player.score===0&&player.rosterStatus==='ROSTER'&&Number.isFinite(player.pregameProjection))
   directory.set(player.id,player);
 }
 const changed=new Set();
 for(const old of base.teams){
  const current=teams[old.id],known=new Map([...old.starters,...old.bench].map(p=>[p.id,p]));
  const was=new Set(old.starters.map(p=>p.id));
  const players=[];
  if(base.rerunSchedule||live?.grid||old.score!==current.score||old.starters.length!==current.starters.length)changed.add(old.id);
  for(const row of current.starters){
   const p=known.get(row.id)??directory.get(row.id),meta=feed.profiles[row.id];
   if(!p||!meta||meta.team!==p.nflTeam||meta.position!==p.position)throw Error('Changed roster');
   if(!was.has(p.id)||p.score!==row.score)changed.add(old.id);
   if(live&&p.nflGame&&p.kickoff>0&&p.kickoff*1000<=now){
    const seconds=row.gameSecondsRemaining;
    if(Number.isInteger(seconds)&&seconds>0&&seconds<3600&&p.gameStatus!=='Final'){
     changed.add(old.id);players.push(liveMoments(p,row));continue;
    }
    if(seconds===0&&live.finals.includes(p.nflGame)){
     changed.add(old.id);players.push({...p,gameStatus:'Final',seconds:0,score:row.score,liveProjection:row.score});continue;
    }
   }
   if(p.gameStatus==='Final'&&row.gameSecondsRemaining===0){
    players.push({...p,score:row.score,liveProjection:row.score});continue;
   }
   if(p.gameStatus!=='Pregame'||!(p.kickoff*1000>now)||row.gameSecondsRemaining!==3600||row.score!==0||
      (meta.injuryStatus&&meta.injuryStatus!==p.injuryStatus))throw Error('Unsettled game or injury');
   let mu=p.calibratedPregameProjection??p.pregameProjection??0;
   if((counts[p.id]!==prior[p.id]||!was.has(p.id))&&p.projectionSeconds>0){
    const n={...p.pooledStarts,[base.league]:counts[p.id]};
    const steps=[n.ADL>=1,n.ADL>=2,n.FAFL>=1,n.FAFL>=2],s=steps.reduce((v,x)=>v+Number(x),0);
    const v=Math.max(0,p.pregameProjection),fit=cal.candidateBWeeks?.[fitKey]?.[p.position],a=cal.modelAWeeks?.[fitKey];
    if(p.projectionSource==='Fantasy Sharks'&&fit&&!cal.playerFSOverrides?.[p.id]){
     const z=v**fit.power;
     mu=dot([1,z,...steps,s*z,s+(4-s)*z/(z+fit.median)],fit.weights);
    }else if(p.projectionSource==='YTD PPG'&&a?.positions[p.position]&&p.fsProjectionFeedAvailable&&!cal.playerYTDOverrides?.[p.id]){
     mu=a.positions[p.position].reduce((total,w)=>total+Math.max(0,dot([1,v,...steps],w))/2,0);
     if(['DT','DE'].includes(p.position))mu=Math.max(0,a.dl[0]+a.dl[1]*mu);
    }else if(p.pregameProjection!=null)throw Error('Unverified fit');
    changed.add(old.id);
   }
   const spec=m.conditionalPositions[p.position],pot=m.conditionalOT.p0;
   const mean=!p.projectionSeconds?0:spec&&p.pregameProjection!=null?mu*(1-spec.rho+spec.beta*pot):mu;
   players.push({...p,calibratedPregameProjection:mu,liveProjection:Math.round(mean*1e6)/1e6});
  }
  current.players=players;
  current.total=players.reduce((v,p)=>v+p.liveProjection,0);
  if(!Number.isFinite(current.total))throw Error('Invalid total');
 }
 const needed=new Set();
 for(const t of base.teams){
  const ids=[t.id,...t.opponentIds,...Object.keys(t.postseasonWin?.banked||{})];
  if(ids.some(id=>changed.has(id)))ids.forEach(id=>needed.add(id));
 }
 // Independent repeatable Monte Carlo stream with the production NIG marginals,
 // shared player identities and NFL game factors. Keep untouched official odds.
 const N=20000,cache=new Map(),samples={};
 let seed=1926187;
 function normal(){
  seed=(Math.imul(seed,1664525)+1013904223)>>>0;
  const u=(seed+.5)/4294967296;
  seed=(Math.imul(seed,1664525)+1013904223)>>>0;
  return Math.sqrt(-2*Math.log(u))*Math.cos(2*Math.PI*seed/4294967296);
 }
 function stream(k){
  if(!cache.has(k))cache.set(k,Float64Array.from({length:N},normal));
  return cache.get(k);
 }
 const vals=Object.values(teams).flatMap(t=>t.players).filter(p=>p.pregameProjection!=null);
 const level=Math.min(2*m.referenceLevel,Math.max(.5*m.referenceLevel,vals.reduce((n,p)=>n+Math.max(0,p.calibratedPregameProjection??p.pregameProjection),0)/(vals.length||1)));
 for(const id of needed){
  const t=teams[id],draws=new Float64Array(N).fill(t.total);
  for(const p of t.players){
   if(p.gameStatus==='Final'||!p.projectionSeconds)continue;
   const mu=p.calibratedPregameProjection,pos=p.position,spec=m.conditionalPositions[pos],pot=m.conditionalOT.p0;
   const fallback=!spec||p.pregameProjection==null,variance=m.positions[pos]||m.fallback;
   const x=fallback?0:(mu/spec.ref)**2;
   const sd=fallback?Math.sqrt((p.f??1)*(variance.floorVariance*level**2+variance.projectionVariance*Math.max(mu,0)**2)):p.sd??
     Math.sqrt(Math.max(.0025,spec.ref**2*dot([1,1,x,x,0,pot,pot*x],spec.var)));
   const z=stream('p'+p.id),g=stream('g'+p.nflGame),h=stream('h'+p.nflGame);
   const a=Math.sqrt(1-m.paceVariance-m.advantageVariance),b=Math.sqrt(m.paceVariance),c=p.gameSide*Math.sqrt(m.advantageVariance);
   let table=lookup.tables[pos];
   if(p.f&&!fallback){
    const grid=live.grid;
    if(!grid||['g0','skew','power'].some(k=>grid.shapes[pos][k]!==m.continuousShapes[pos][k]))throw Error('Missing live shape');
    const i=Math.max(1,grid.fractions.findIndex(v=>v>=p.f));
    const w=Math.log(p.f/grid.fractions[i-1])/Math.log(grid.fractions[i]/grid.fractions[i-1]);
    table=grid.tables[pos][i].map((v,k)=>w*v+(1-w)*grid.tables[pos][i-1][k]);
   }
   if(!fallback&&(!table||['g0','skew','power'].some(k=>lookup.shapes[pos][k]!==m.continuousShapes[pos][k])))throw Error('Shape mismatch');
   for(let i=0;i<N;i++){
    const v=a*z[i]+b*g[i]+c*h[i],idx=Math.min(599.999999,Math.max(0,300+50*v)),k=Math.floor(idx);
    draws[i]+=sd*(fallback?v:table[k]+(idx-k)*(table[k+1]-table[k]));
   }
  }
  samples[id]=Int32Array.from(draws,v=>{if(!Number.isFinite(v))throw Error('Invalid sample');return Math.round(v*10)});
 }
 for(const t of base.teams){
  if(!needed.has(t.id))continue;
  const patch=updates[t.id]={score:teams[t.id].score,total:teams[t.id].total,players:teams[t.id].players.map(p=>[p.id,p.score,p.liveProjection,...(live?[p.seconds]:[])]),liveMatchups:{}};
  const own=samples[t.id];
  for(const id of t.opponentIds){
   let win=0,tie=0;
   for(let i=0;i<N;i++){win+=own[i]>samples[id][i];tie+=own[i]===samples[id][i]}
   patch.liveMatchups[id]={win:win/N,tie:tie/N,loss:(N-win-tie)/N};
  }
  if(t.postseasonWin){
   const bank=t.postseasonWin.banked,ids=Object.keys(bank);
   let wins=0;
   for(let i=0;i<N;i++){
    let best=ids[0];
    for(const id of ids)if(samples[id][i]+bank[id]>samples[best][i]+bank[best])best=id;
    wins+=best===t.id;
   }
   patch.postseasonWin={...t.postseasonWin,win:wins/N};
  }
 }
 return {league:base.league,week:base.week,season:base.season,base:base.fetchedAt,checked:feed.scoresCheckedAt,updates};
}
if(typeof module!=='undefined')module.exports=settledForecast;
