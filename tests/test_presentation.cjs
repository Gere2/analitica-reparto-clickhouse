const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const vm = require('node:vm');

const read = file => readFileSync(join(__dirname, '..', file), 'utf8');

test('the public deck and local deck include the same twelve slides and skip automatic loopback access on HTTPS', () => {
  const local = read('web/plan-b.html');
  assert.equal(read('web/presentacion.html'), local);
  assert.equal((local.match(/<section class="slide /g)||[]).length, 12);
  assert.match(local, /const skipLiveTour=sharedDeck \|\|/);
  assert.match(local, /const sharedDeck=location.protocol==='https:'/);
  assert.doesNotMatch(read('web/ensayo.html'), /We kept version one/);
});

test('public availability banner checks both live routes and hides again only on recovery', async () => {
  let retry, statusOK = false, operationsOK = false;
  const calls = [];
  const button = {addEventListener(_, fn) {retry = fn;}};
  const notice = {setAttribute(){}, querySelector(){return button;}};
  const page = {addEventListener(){}};
  const document = {createElement:()=>notice, body:{append(){}}, addEventListener(){}};
  const fetch = async path => {
    calls.push(path);
    const status = path === '/api/status';
    return {ok:status ? statusOK : operationsOK, json:async()=>status ? {transport:'kafka'} : {couriers:[]}};
  };
  vm.runInNewContext(read('web/shared-availability.js'), {
    document, window:page, self:page, top:page, fetch, AbortController, setTimeout(){}, clearTimeout(){}
  });
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(notice.hidden,false);
  assert.match(notice.innerHTML,/href="\/presentacion"/);
  assert.match(notice.innerHTML,/href="\/ensayo"/);
  statusOK = true;
  await retry();
  assert.equal(notice.hidden,false);
  operationsOK = true;
  await retry();
  assert.equal(notice.hidden,true);
  assert.deepEqual(calls,['/api/status','/api/status','/api/operations','/api/status','/api/operations']);
});
