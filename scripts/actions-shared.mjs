// The coordinator receives only an opaque permit, status and Retry-After.
// MFL headers, URLs, login data and transaction bodies stay on the runner.
const origin = 'https://league-mfl-budget.fili-mikey.workers.dev';
export class MflCoordinationError extends Error {}
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
const withheld = (reason='wait budget') => new MflCoordinationError('MFL permit unavailable; request withheld ('+reason+')');
class TemporaryPermitError extends MflCoordinationError {
  constructor(reason,delay){
    super(withheld(reason).message);
    this.delay=delay;
  }
}
async function post(path, payload, ms) {
  const key = process.env.MFL_ACTIONS_TOKEN;
  if (!key || key.length < 32) throw withheld('configuration');
  try {
    const queued=path==='permit' && ms>=6500;
    const r = await fetch(origin + '/' + path, {
      method: 'POST', redirect: 'error', signal: AbortSignal.timeout(Math.max(1,Math.floor(ms))),
      headers: {'Content-Type':'application/json','User-Agent':'MFL-Shared-Actions/1.0','X-Client':'actions',...(queued?{'X-MFL-Queue':'v1'}:{}),Authorization:'Bearer '+key},
      body: JSON.stringify(payload)
    });
    if(path==='permit' && [502,503,504].includes(r.status)){
      const hint=r.headers?.get?.('retry-after');
      const delay=hint==null ? 1000 : /^\d+$/.test(hint) ? Number(hint)*1000 : Date.parse(hint)-Date.now();
      if(!Number.isFinite(delay)) throw withheld('invalid retry delay');
      throw new TemporaryPermitError('HTTP '+r.status,Math.max(1000,delay));
    }
    if(![200,429].includes(r.status)) throw withheld('HTTP '+r.status);
    const data = await r.json();
    if (r.status === 429 && path === 'permit' && Number.isSafeInteger(data.wait) && data.wait > 0) return data.wait;
    if (r.status === 200 && path === 'permit' && typeof data.token === 'string' && data.token.length >= 16) {
      const held=data.heldMs===undefined?0:data.heldMs;
      if(!Number.isInteger(held)||held<0||held>=5500||(held&&!queued))throw withheld('invalid permit timing');
      return {token:data.token,held};
    }
    if (r.status === 200 && path === 'report' && data.accepted === true) return true;
  } catch(error) {
    if(error instanceof MflCoordinationError)throw error;
    if(path==='permit' && (error.name==='TimeoutError'||error instanceof TypeError))
      throw new TemporaryPermitError('transport',1000);
    throw withheld('invalid response');
  }
  throw withheld('invalid response');
}
// Remember timing only. A fresh grant remains mandatory for every send.
let nextProbe=0;
export async function acquire(ms=15000) {
  const end = performance.now()+ms;
  let stale=0, recovered=false;
  for(let i=0; i<16; i++){
    // Recheck after waking because another caller may have taken this slot.
    while(performance.now()<nextProbe){
      if(nextProbe>=end) throw withheld();
      await pause(Math.max(1,Math.ceil(nextProbe-performance.now())));
    }
    const start=performance.now();
    if(start>=end) break;
    // Claim the local slot before yielding to concurrent readers.
    const slot=start+1000;
    nextProbe=slot;
    let value;
    try {
      value=await post('permit',{},Math.min(7000,end-start));
    } catch(error) {
      // Only retry the permission check, never the protected MFL operation.
      if(!(error instanceof TemporaryPermitError))throw error;
      nextProbe=Math.max(nextProbe,performance.now()+error.delay);
      if(recovered || nextProbe>=end)throw error;
      recovered=true;
      continue;
    }
    if(typeof value==='object'){
      const received=performance.now();
      if(received>=end)break;
      if(received-start+5<value.held || received-start-value.held>1000){
        if(++stale>=3)throw withheld('stale grants');
        continue; // discard the old grant and ask the coordinator again
      }
      nextProbe=Math.max(nextProbe,start+value.held+1000);
      return value.token;
    }
    const refusedUntil=performance.now()+value;
    nextProbe=nextProbe===slot ? refusedUntil : Math.max(nextProbe,refusedUntil);
    // Wait the full refusal interval before spending another request.
    const wait=Math.max(5,value+Math.random()*90/(1+i)**2);
    if(performance.now()+wait>=end) break;
    await pause(wait);
  }
  throw withheld();
}
export async function report(token,status,retry='') {
  // Avoid a guaranteed refusal after upstream throttling, even if feedback fails.
  if(status===429 || (status===503 && retry)){
    const ms=/^[0-9]+$/.test(retry)?Number(retry)*1000:Date.parse(retry)-Date.now();
    nextProbe=Math.max(nextProbe,performance.now()+Math.max(6000,Number.isFinite(ms)?ms:0));
  }
  if(token===null)return;
  try {await post('report',{token,status,retry:String(retry||'').slice(0,64)},2000);}
  catch {console.warn('::warning::MFL feedback unavailable; preserve the original outcome');}
}
export function isMfl(url){
  const u=new URL(url);
  return u.protocol==='https:' && /(^|\.)myfantasyleague\.com$/i.test(u.hostname);
}
function publicExport(url,options){
  if((options.method||'GET')!=='GET'||options.body!=null||
     Object.keys(options).some(k=>!['method','body','signal','redirect','headers'].includes(k))||
     [...new Headers(options.headers).keys()].some(k=>!['accept','user-agent'].includes(k)))return false;
  const u=new URL(url),q=u.searchParams;
  if(u.origin!=='https://api.myfantasyleague.com'||u.username||u.password||u.hash||
     !/^\/[0-9]{4}\/export$/.test(u.pathname)||q.get('JSON')!=='1')return false;
  const kind=q.get('TYPE');
  if(!['league','rosters','nflSchedule','injuries','players','nflByeWeeks','liveScoring','weeklyResults','rules'].includes(kind))return false;
  if(!['60206','22686'].includes(q.get('L')) &&
     (q.has('L')||!['nflSchedule','injuries','players','nflByeWeeks'].includes(kind)))return false;
  for(const [k,v] of q){
    if(q.getAll(k).length!==1)return false;
    if(!['TYPE','JSON','L'].includes(k)&&(!['W','FRANCHISE','DETAILS'].includes(k)||!/^\d{1,5}$/.test(v)))return false;
  }
  return true;
}

async function localSlot(signal){
  const end=performance.now()+15000;
  while(performance.now()<nextProbe){
    signal?.throwIfAborted();
    if(nextProbe>=end)throw withheld();
    await pause(Math.max(1,Math.ceil(nextProbe-performance.now())));
  }
  signal?.throwIfAborted();
  nextProbe=performance.now()+1000;
  return null;
}

export async function coordinatedFetch(url,options={}) {
  if(!isMfl(url))return fetch(url,options);
  for(let hop=0;hop<6;hop++){
    if((process.env.MFL_ACTIONS_TOKEN||'').length<32)throw withheld();
    // After throttling the shared clock can space grants 16s apart.
    // Allow one full interval plus transport slack for the initial login.
    // Keep the same probe cap, fresh-grant check and single protected send.
    const login=hop===0 && options.method==='POST' &&
      /^https:\/\/api\.myfantasyleague\.com\/[0-9]{4}\/login$/.test(url);
    const token=hop===0 && publicExport(url,options) ? await localSlot(options.signal) : await acquire(login ? 20000 : 15000);
    let r;
    try{
      options.signal?.throwIfAborted();
      r=await fetch(url,{...options,redirect:'manual'});
    } finally {
      await report(token,r?.status||599,r?.headers?.get?.('retry-after'));
    }
    if(options.redirect==='manual'||![301,302,303,307,308].includes(r.status))return r;
    const location=r.headers.get('location');
    if(!location || (options.method||'GET')!=='GET')return r;
    const to=new URL(location,url);
    if(!isMfl(to)||to.port||to.username||to.password)throw withheld();
    await r.body?.cancel();
    url=to.href;
  }
  throw withheld();
}

