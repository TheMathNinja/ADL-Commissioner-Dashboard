// Run locally from the parent of both dashboards. No workflow dispatch.
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),zlib=require('node:zlib'),path=require('node:path');
const read=p=>fs.readFileSync(p,'utf8');
const code=read(path.join(__dirname,'../scripts/GameDayRecovery.gs'));
const watchdog=read(path.join(__dirname,'../scripts/GameDayWatch.gs'));
for(const league of ['ADL','FAFL']){
 const repo=league.toLowerCase(),assets=repo+'/docs/assets/';
 assert(read(assets+'gameday-recovery.js').startsWith(code));
 const base=JSON.parse(zlib.gunzipSync(fs.readFileSync(repo+'/data/forecast-seed.json.gz')));
 const tables=JSON.parse(read(assets+'settled-nig.json'));
 const checked=Date.parse(base.fetchedAt)+600000,stamp=new Date(checked).toISOString();
 const feed={league,week:base.week,season:base.season,checkedAt:stamp,scoresCheckedAt:stamp,rostersCheckedAt:stamp,lineupsCheckedAt:stamp,profiles:{},rosters:[],teams:[]};
 for(const t of base.teams){
  feed.rosters.push({id:t.id,players:t.starters.map(p=>({id:p.id,status:'ROSTER'}))});
  feed.teams.push({id:t.id,score:t.score,players:t.starters.map(p=>{
   feed.profiles[p.id]={team:p.nflTeam,position:p.position};
   return {id:p.id,score:p.score,status:'starter',gameSecondsRemaining:p.seconds};
  })});
 }
 const api=require(path.resolve(assets+'gameday-recovery.js'));
 const result=api(base,feed,tables,checked);
 assert.deepEqual(result.updates,{});
 assert.throws(()=>api(base,feed,tables,checked+120000));
 assert.throws(()=>api(base,{...feed,week:1},tables,checked));
 // A changed opponent requires a fresh draw even with identical starters.
 require(path.resolve(assets+'bonus-live-watch.js'));
 const core=globalThis.BonusLiveWatchCore;
 const corrected=structuredClone(base);
 const [left]=corrected.teams.filter(t=>t.opponentIds.length===1);
 const byId=id=>corrected.teams.find(t=>t.id===id);
 const other=corrected.teams.find(t=>t.opponentIds.length===1&&t.id!==left.id&&!left.opponentIds.includes(t.id));
 const first=byId(left.opponentIds[0]),second=byId(other.opponentIds[0]);
 for(const [a,b] of [[left,second],[other,first]]){
  a.opponentIds=[b.id];b.opponentIds=[a.id];
 }
 const aligned=core.recoverySchedule(base,corrected);
 const redraw=api(aligned,feed,tables,checked);
 assert.equal(redraw.updates[left.id].liveMatchups[second.id].win,redraw.updates[second.id].liveMatchups[left.id].loss);
 assert(!redraw.updates[left.id].liveMatchups[first.id]);
 // A newly active copy can use another franchise's projection only after
 // the fresh MFL feed verifies that it is on this team's active roster.
 const move=structuredClone(feed);
 const dest=move.teams.find(t=>t.id===left.id);
 const added=base.teams.flatMap(t=>t.starters).find(p=>p.gameStatus==='Pregame'&&p.projectionSource==='Fantasy Sharks'&&
  ![...left.starters,...left.bench].some(x=>x.id===p.id));
 const remove=dest.players.find(p=>p.gameSecondsRemaining===3600);
 remove.status='nonstarter';
 dest.players.push({id:added.id,status:'starter',score:0,gameSecondsRemaining:3600});
 assert.throws(()=>api(base,move,tables,checked));
 move.rosters.find(t=>t.id===dest.id).players.push({id:added.id,status:'ROSTER'});
 assert(api(base,move,tables,checked).updates[left.id].players.some(([id])=>id===added.id));
 // Give a pregame seed a settled starter for the correction test.
 if(!feed.teams.some(t=>t.players.some(p=>!p.gameSecondsRemaining))){
  const player=base.teams[0].starters[0];
  base.teams[0].projectedScore-=player.liveProjection;
  Object.assign(player,{gameStatus:'Final',seconds:0,projectionSeconds:0,liveProjection:player.score});
  feed.teams[0].players[0].gameSecondsRemaining=0;
 }
 const t=feed.teams.find(t=>t.players.some(p=>!p.gameSecondsRemaining));
 const q=t.players.find(p=>!p.gameSecondsRemaining);
 q.score+=2;
 assert.throws(()=>api(base,feed,tables,checked));
 t.score+=2;
 const patch=api(base,feed,tables,checked);
 assert(Math.abs(patch.updates[t.id].total-base.teams.find(a=>a.id===t.id).projectedScore-2)<.00001);
 let writes=0;
 const ctx={Date:{now:()=>checked},Utilities:{base64Encode:x=>Buffer.from(x).toString('base64')},UrlFetchApp:{fetch:(url,o)=>{
  assert(!url.includes('vercel')&&!url.includes('/actions/'));
  if(o.method==='put'){
   writes++;
   const data=JSON.parse(o.payload);
   assert.equal(data.branch,'live-bonus-watch');
   assert(data.message.includes('[skip ci]'));
   assert.deepEqual(JSON.parse(Buffer.from(data.content,'base64')),patch);
  }
  return {getResponseCode:()=>url.includes('/contents/')&&!o.method?404:200,getContentText:()=>JSON.stringify(url.includes('gameday.json')?base:url.includes('settled-nig')?tables:url.includes('mfl-live')?feed:{})};
 }}};
 ctx.Date.parse=Date.parse;
 vm.runInNewContext(code+watchdog,ctx);
 assert.equal(ctx.checkGameDay_(league,'test',checked).status,'recovered');
 assert.equal(writes,1);
 // A real live clock needs the browser's time-dependent shapes.
 const moving=structuredClone(base);
 const player=moving.teams.find(a=>a.id===t.id).starters.find(p=>p.id===q.id);
 player.gameStatus='2Q 1:00';player.seconds=960;player.kickoff=Math.floor(checked/1000)-3000;
 q.gameSecondsRemaining=900;
 const grid=JSON.parse(read(assets+'live-nig.json'));
 const live=api(moving,feed,tables,checked,{grid,finals:[]});
 assert.equal(Object.keys(live.updates).length,32);
 const recovered=live.updates[t.id].players.find(r=>r[0]===q.id);
 assert.equal(recovered[3],900);
 assert(Number.isFinite(recovered[2]));
 assert.throws(()=>api(moving,feed,tables,checked+120000,{grid,finals:[]}));
 q.gameSecondsRemaining=1800;
 assert.throws(()=>ctx.checkGameDay_(league,'test',checked));
 assert.equal(writes,1);
 console.log(league,'scheduler and browser parity, score correction and stale input gates passed');
}
