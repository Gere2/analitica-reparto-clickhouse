const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
function fixture(fetchResponse = async () => Response.json({criteo:null, glovo:null}), resolve4 = async () => ['127.0.0.1']){
  const calls = [], warnings = [];
  const env = {ATLAS_SHARE_ORIGIN:'https://validation-only.trycloudflare.com', ATLAS_SHARE_TOKEN:'test-only-server-token'};
  class Resolver { resolve4(hostname) {return resolve4(hostname);} }
  const context = vm.createContext({module:{exports:{}}, URL, AbortSignal, Buffer, process:{env},
    require:name => {assert.equal(name, 'node:dns/promises'); return {Resolver};},
    console:{warn:line => warnings.push(JSON.parse(line))},
    fetch:async(url,options)=>{calls.push({url:String(url),options});return fetchResponse(url,options);}});
  vm.runInContext(readFileSync(join(__dirname,'../api/proxy.js'),'utf8'),context);
  const response={code:200,headers:{},setHeader(k,v){this.headers[k]=v;},status(code){this.code=code;return this;},json(body){this.body=body;return this;}};
  return {proxy:context.module.exports,response,calls,warnings,env};
}
test('downloaded datasets cross the server proxy as an authenticated read without exposing credentials',async()=>{
  const {proxy,response,calls}=fixture();await proxy({method:'GET',query:{endpoint:'datasets'},url:'/api/datasets'},response);
  assert.equal(response.code,200);assert.equal(calls[0].url,'https://validation-only.trycloudflare.com/api/datasets');assert.equal(calls[0].options.headers.Authorization,'Bearer test-only-server-token');
  assert.doesNotMatch(JSON.stringify(response),/test-only-server-token/);assert.equal(response.headers['Cache-Control'],'no-store');
});
for(const [name,request,code] of [
  ['dataset SQL parameters',{method:'GET',query:{endpoint:'datasets'},url:'/api/datasets?sql=SELECT%201'},400],
  ['dataset writes',{method:'POST',query:{endpoint:'datasets'},url:'/api/datasets'},405],
  ['unlisted database routes',{method:'GET',query:{endpoint:'play'},url:'/api/play'},404]
])test('proxy rejects '+name+' before contacting the server',async()=>{
  const {proxy,response,calls}=fixture();await proxy(request,response);assert.equal(response.code,code);assert.equal(calls.length,0);
});
for(const endpoint of ['journey?kind=ai','performance','benchmark?workload=atlas','historical?dataset=glovo&country=ES&city=MAD'])test('analytical read is forwarded: '+endpoint,async()=>{
  const {proxy,response,calls}=fixture();await proxy({method:'GET',query:{endpoint:endpoint.split('?')[0]},url:'/api/'+endpoint},response);
  assert.equal(response.code,200);assert.equal(calls.length,1);assert.match(calls[0].url,/validation-only\.trycloudflare\.com\/api\//);
});
for(const endpoint of ['performance?sql=SELECT+1','journey?kind=all&kind=ai','journey?run_id=no','benchmark?workload=system.users','historical?dataset=otto&period=ALL','historical?dataset=glovo&country=ALL&city=MAD'])test('analytical filters reject unsafe or incompatible scope: '+endpoint,async()=>{
  const {proxy,response,calls}=fixture();await proxy({method:'GET',query:{endpoint:endpoint.split('?')[0]},url:'/api/'+endpoint},response);
  assert.equal(response.code,400);assert.equal(calls.length,0);
});

test('classroom checkout forwards one bounded write with server-side credentials',async()=>{
  const {proxy,response,calls}=fixture();const body={room_id:'room',client_id:'client',alias:'Alex',product_id:'bowl'};
  await proxy({method:'POST',query:{endpoint:'classroom-order'},url:'/api/classroom-order',body},response);
  assert.equal(response.code,200);assert.equal(calls.length,1);assert.equal(calls[0].options.method,'POST');
  assert.deepEqual(JSON.parse(calls[0].options.body),body);assert.doesNotMatch(JSON.stringify(response),/test-only-server-token/);
});
test('classroom POST size and unrelated write routes remain bounded',async()=>{
  const {proxy,response,calls}=fixture();
  await proxy({method:'POST',query:{endpoint:'classroom-order'},url:'/api/classroom-order',body:'x'.repeat(2049)},response);
  assert.equal(response.code,413);assert.equal(calls.length,0);
});

const unavailableMessage = 'The demo server is not available. It will be retried.';
test('GPS presenter forwards only a fixed action, never an arbitrary event or host control',async()=>{
  const {proxy,response,calls}=fixture(()=>Response.json({receipt:{accepted:1}},{status:202}));
  const key='a'.repeat(22), body={action:'send',key};
  for(const [url,payload,code] of [
    ['/api/gps-host',body,405],['/api/operations',body,405],
    ['/api/live-scale',{action:'start',target:50000},405],
    ['/api/gps-demo',{...body,action:'fleet_tick'},400],
    ['/api/gps-demo',{...body,action:'fleet_view'},400],
    ['/api/gps-demo',{...body,action:'open'},400],
    ['/api/gps-demo',{...body,event_id:'provided'},400],
    ['/api/gps-demo?key=private',body,400],
    ['/api/gps-demo',{action:'retry',key:'x'},400],
    ['/api/gps-demo','x'.repeat(257),413]
  ]){
    await proxy({method:'POST',url,body:payload},response);
    assert.equal(response.code,code);
  }
  assert.equal(calls.length,0);
  await proxy({method:'POST',url:'/api/gps-demo',body},response);
  assert.equal(response.code,202);
  assert.deepEqual(JSON.parse(calls[0].options.body),body);
  assert.equal(calls[0].url,'https://validation-only.trycloudflare.com/api/gps-demo');
});
const track = {method:'GET', url:'/api/track?courier_id=private-courier'};
for (const [reason, fail, upstreamStatus] of [
  ['dns', () => {throw new TypeError('private host', {cause:{code:'ENOTFOUND'}});}],
  ['timeout', () => {throw new DOMException('private host', 'TimeoutError');}],
  ['request_failed', () => {throw new Error('private failure');}],
  ['upstream_http', () => new Response('private gateway body', {status:401}), 401],
  ['invalid_json', () => new Response('private content'), 200]
]) test('proxy reports ' + reason + ' privately while returning the public 503', async () => {
  const {proxy,response,warnings} = fixture(fail);
  await proxy(track, response);
  assert.equal(response.code, 503);
  assert.equal(JSON.stringify(response.body), JSON.stringify({error:unavailableMessage}));
  const expected = {event:'atlas_proxy_failure', endpoint:'track', reason};
  if (upstreamStatus !== undefined) expected.upstreamStatus = upstreamStatus;
  assert.deepEqual(warnings, [expected]);
});

for (const [origin, reason, publicMessage] of [
  ['', 'missing_configuration', 'The connection to the lab is not configured yet'],
  ['garbled origin', 'invalid_origin', unavailableMessage],
  ['https://example.org', 'invalid_origin', unavailableMessage]
]) test('proxy reports configuration failure for ' + JSON.stringify(origin), async () => {
  const {proxy,response,calls,warnings,env} = fixture();
  env.ATLAS_SHARE_ORIGIN = origin;
  await proxy(track, response);
  assert.equal(calls.length, 0);
  assert.equal(response.code, 503);
  assert.equal(response.body.error, publicMessage);
  assert.deepEqual(warnings, [{event:'atlas_proxy_failure', endpoint:'track', reason}]);
});

for (const status of [200, 409, 403, 503]) test('classroom preserves the upstream JSON and status ' + status, async () => {
  const body = {detail:'private order detail'};
  const {proxy,response,warnings} = fixture(() => Response.json(body, {status}));
  await proxy({method:'POST', url:'/api/classroom-order', body:{alias:'private alias'}}, response);
  assert.equal(response.code, status);
  assert.deepEqual(response.body, body);
  assert.deepEqual(warnings, status === 200 || status === 409 ? [] : [
    {event:'atlas_proxy_failure', endpoint:'classroom-order', reason:'upstream_http', upstreamStatus:status}
  ]);
});

test('classroom records the status even when the tunnel returns an HTML error', async () => {
  const {proxy,response,warnings} = fixture(() => new Response('<html>unavailable</html>', {status:502}));
  await proxy({method:'GET', url:'/api/classroom?room_id=private-room'}, response);
  assert.equal(response.code, 503);
  assert.equal(response.body.error, unavailableMessage);
  assert.deepEqual(warnings, [{event:'atlas_proxy_failure', endpoint:'classroom', reason:'invalid_json', upstreamStatus:502}]);
});

for (const [dnsCode, expected] of [['ENOTFOUND','dns'], ['ENODATA','request_failed'], ['ETIMEOUT','request_failed']]) {
  test('opaque fetch failure shares a DNS check and handles ' + dnsCode, async () => {
    const hosts = [];
    const {proxy,response,warnings} = fixture(() => {throw new TypeError('fetch failed');}, async hostname => {
      hosts.push(hostname);
      throw Object.assign(new Error('resolver details'), {code:dnsCode});
    });
    await Promise.all([proxy(track, response), proxy(track, response)]);
    assert.deepEqual(hosts, ['validation-only.trycloudflare.com']);
    assert.equal(response.code, 503);
    assert.deepEqual(warnings.map(entry => entry.reason), [expected, expected]);
  });
}
