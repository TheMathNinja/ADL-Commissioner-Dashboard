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
