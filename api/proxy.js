'use strict';
const {Resolver} = require('node:dns/promises');
const routes = new Set(['simulation','operations','status','track','summary','inventory','catalog','datasets','journey','performance','benchmark','historical','classroom','classroom-order']);
let lastDnsCheck;

function logFailure(endpoint, reason, upstreamStatus) {
  console.warn(JSON.stringify({event: 'atlas_proxy_failure', endpoint, reason, upstreamStatus}));
}

function failureReason(error) {
  const code = error?.cause?.code || error?.code;
  if (code === 'ENOTFOUND' || code === 'EAI_AGAIN') return 'dns';
  if (['AbortError', 'TimeoutError'].includes(error?.name) ||
      ['ETIMEDOUT', 'UND_ERR_CONNECT_TIMEOUT', 'UND_ERR_HEADERS_TIMEOUT', 'UND_ERR_BODY_TIMEOUT'].includes(code)) return 'timeout';
  if (error?.name === 'SyntaxError') return 'invalid_json';
  return 'request_failed';
}

// Some fetch runtimes omit the network cause. Share the lookup across dashboard polls.
async function checkHostname(hostname) {
  try {
    const resolver = new Resolver({timeout:500, tries:1});
    await resolver.resolve4(hostname);
  } catch (error) {
    if (error.code === 'ENOTFOUND') return 'dns';
  }
  return 'request_failed';
}

function reasonForOpaqueFailure(hostname) {
  if (!lastDnsCheck || lastDnsCheck.hostname !== hostname || lastDnsCheck.expires <= Date.now()) {
    lastDnsCheck = {hostname, expires:Date.now() + 30000, reason:checkHostname(hostname)};
  }
  return lastDnsCheck.reason;
}

function unavailable(res) {
  return res.status(503).json({error:'The demo server is not available. It will be retried.'});
}

module.exports = async (req, res) => {
  res.setHeader('Cache-Control','no-store');
  const query = new URL(req.url, 'https://atlas.invalid').searchParams;
  const endpoint = req.query?.endpoint || query.get('endpoint') || req.url.split('?')[0].replace('/api/','');
  const gps = endpoint === 'gps-demo';
  const write = gps || endpoint === 'classroom-order';
  if(req.method !== (write ? 'POST' : 'GET')) return res.status(405).json({error:'Method unavailable'});
  if(!gps && !routes.has(endpoint)) return res.status(404).json({error:'Route not available'});
  const origin = process.env.ATLAS_SHARE_ORIGIN;
  const token = process.env.ATLAS_SHARE_TOKEN;
  if(!origin || !token) {
    logFailure(endpoint, 'missing_configuration');
    return res.status(503).json({error:'The connection to the lab is not configured yet'});
  }
  let target;
  try {
    const base = new URL(origin);
    if(base.protocol !== 'https:' || !base.hostname.endsWith('.trycloudflare.com')) throw new Error('Invalid origin');
    target = new URL('/api/' + endpoint, base);
  } catch {
    logFailure(endpoint, 'invalid_origin');
    return unavailable(res);
  }
  let upstreamStatus;
  let contactingGateway = false;
  try {
    const allowed = new Set(({classroom:['room_id'],track:['run_id','courier_id'],summary:['city_id','source_kind'],journey:['run_id','kind'],benchmark:['workload'],historical:['dataset','period','country','city']})[endpoint]||[]);
    for(const [key,value] of query) {
      if(key==='endpoint') continue;
      if(!allowed.has(key) || target.searchParams.has(key)) return res.status(400).json({error:'Parameters not available'});
      target.searchParams.set(key,value);
    }
    const p=target.searchParams,invalid=()=>res.status(400).json({error:'Analytical filter not available'});
    if(endpoint==='journey'&&((p.has('kind')&&!['all','ai','simulated'].includes(p.get('kind')))||(p.has('run_id')&&!/^[a-f\d]{8}-(?:[a-f\d]{4}-){3}[a-f\d]{12}$/i.test(p.get('run_id')))))return invalid();
    if(endpoint==='benchmark'&&p.has('workload')&&!['atlas','otto'].includes(p.get('workload')))return invalid();
    if(endpoint==='historical'){
      const dataset=p.get('dataset')||'otto';
      if(!['otto','rees46','eleme','glovo','criteo'].includes(dataset))return invalid();
      if(p.has('period')&&(!['rees46','eleme'].includes(dataset)||!(dataset==='rees46'?['ALL','201910','201911','201912','202001','202002','202003','202004']:['ALL','1','2','3','4','5','6','7','8']).includes(p.get('period'))))return invalid();
      if((p.has('country')||p.has('city'))&&dataset!=='glovo')return invalid();
      if(p.has('country')&&!/^(ALL|[A-Z]{2})$/.test(p.get('country')))return invalid();
      if(p.has('city')&&((p.get('country')||'ES')==='ALL'||! /^[A-Z0-9_-]{2,10}$/.test(p.get('city'))))return invalid();
    }
    let payload;
    if(write){
      payload=typeof req.body==='string'?req.body:JSON.stringify(req.body);
      if(!payload||Buffer.byteLength(payload)>(gps?256:2048))return res.status(413).json({error:'Request is too large'});
      if(gps){
        let body;
        try { body=JSON.parse(payload); } catch { return res.status(400).json({error:'Invalid presenter request.'}); }
        if(!body || Object.keys(body).sort().join(',')!=='action,key' ||
          !['inspect','send','retry'].includes(body.action) ||
          typeof body.key!=='string' || !/^[\w-]{22}$/.test(body.key))
          return res.status(400).json({error:'Invalid presenter code or action.'});
        payload=JSON.stringify(body);
      }
    }
    const analytical=['journey','performance','benchmark','historical'].includes(endpoint);
    contactingGateway = true;
    const response = await fetch(target,{method:write?'POST':'GET',body:payload,headers:{Authorization:'Bearer '+token,...(write?{'Content-Type':'application/json'}:{})},signal:AbortSignal.timeout(analytical?25000:12000),redirect:'error'});
    upstreamStatus = response.status;
    if (gps && [200,202,400,403,409].includes(upstreamStatus)) {
      return res.status(upstreamStatus).json(await response.json());
    }
    const classroom = endpoint === 'classroom' || endpoint === 'classroom-order';
    if (!response.ok && !classroom) {
      logFailure(endpoint, 'upstream_http', upstreamStatus);
      return unavailable(res);
    }
    const data = await response.json();
    if (classroom && (upstreamStatus === 401 || upstreamStatus === 403 || upstreamStatus >= 500)) {
      logFailure(endpoint, 'upstream_http', upstreamStatus);
    }
    return res.status(classroom ? upstreamStatus : 200).json(data);
  } catch(error) {
    let reason = failureReason(error);
    if (contactingGateway && upstreamStatus === undefined && reason === 'request_failed') {
      reason = await reasonForOpaqueFailure(target.hostname);
    }
    logFailure(endpoint, reason, upstreamStatus);
    return unavailable(res);
  }
};
