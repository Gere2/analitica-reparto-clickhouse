'use strict';
(() => {
  if (!presentingGPS) return;
  document.body.classList.add('present-gps');
  document.title = 'GPS trace · Delivery Atlas';
  document.querySelector('.brand').href = '/?tour=off';
  document.querySelector('header nav').innerHTML = `
    <button id="live-gps" aria-pressed="true">Live GPS</button>
    <a href="/?tour=off#tracking">Exit to dashboard</a>`;
  // Keep the dashboard's original Leaflet map, controls and courier details.
  const main = document.querySelector('main');
  const tracking = $('tracking');
  main.prepend(tracking);
  tracking.querySelector('.map-tools span').textContent = 'Synthetic GPS · Madrid';
  tracking.querySelector('.map-panel h2').textContent = 'Madrid · One courier';
  const panel = document.createElement('section');
  panel.id = 'gps-session';
  panel.innerHTML = `
    <div id="gps-connect">
      <h1>One event. Two requests.</h1>
      <p class="caption">Follow one synthetic GPS update from Kafka to the Madrid map.</p>
      <div id="host-box" hidden>
        <button id="gps-open">Prepare a courier</button>
        <button class="secondary" id="gps-close" hidden>End session</button>
        <div id="gps-share" hidden>
          <label>Presenter code · Valid for 30 minutes
            <input id="host-key" type="password" readonly autocomplete="off">
          </label>
          <button class="secondary" id="copy-code">Copy code</button>
          <button class="secondary" id="show-code">Show code</button>
          <p>Share the code privately with the presenter. A new session replaces this code.</p>
        </div>
      </div>
      <form id="pair-gps" hidden>
        <label>Presenter code from the host
          <input type="password" id="presenter-code" autocomplete="off" spellcheck="false" required maxlength="22" minlength="22" pattern="[A-Za-z0-9_\\-]{22}">
        </label>
        <button>Connect to courier</button>
      </form>
      <div id="gps-options" hidden>
        <label><input id="guided-check" type="checkbox" checked> Guided demo · Advance with Next or the right arrow</label>
      </div>
    </div>
    <div id="gps-show" hidden>
      <div class="section-head">
        <h1>One event. Two requests.</h1>
        <button class="secondary" id="disconnect">Disconnect</button>
      </div>
      <div class="gps-receipts">
        <div><span>GPS event</span><strong id="gps-id">Ready</strong></div>
        <div><span>Kafka transaction</span><strong id="gps-first">Waiting</strong></div>
        <div><span>Identical retry</span><strong id="gps-second">Waiting</strong></div>
        <div><span>ClickHouse</span><strong id="gps-result">Waiting</strong></div>
      </div>
      <div class="gps-controls">
        <button id="send-gps" disabled>Send GPS update</button>
        <button id="retry-gps" disabled>Retry same event</button>
        <button class="secondary" id="inspect-gps">Check again</button>
        <button class="secondary" id="show-sql" aria-expanded="false" disabled>Show SQL</button>
      </div>
      <div id="gps-sql" hidden><p id="gps-ids"></p><pre></pre></div>
    </div>
    <p id="gps-status" role="status" aria-live="polite"></p>`;
  main.prepend(panel);
  const position = document.createElement('div');
  position.id = 'gps-position';
  position.innerHTML = `
    <h2 id="gps-courier"></h2>
    <div>Before<strong id="gps-before"></strong><small id="gps-before-utc"></small></div>
    <div>After<strong id="gps-after"></strong><small id="gps-after-utc"></small></div>
    <p>Simulated GPS positions in Madrid. The line joins the two readings.</p>`;
  document.querySelector('.detail').prepend(position);
  $('live-gps').onclick=()=>{if(state?.before)showMap(state)};
  $('host-box').hidden = readOnly;
  $('pair-gps').hidden = !readOnly;
  $('gps-options').hidden = !readOnly;
  tracking.hidden = true;

  let key='', busy=false, state=null, timer, httpCode=0, startMarker;
  const notice = (message,error=false) => {
    $('gps-status').textContent=message;
    $('gps-status').classList.toggle('failed',error);
  };
  function lock(value) {
    busy=value;
    for (const button of panel.querySelectorAll('button')) button.disabled=value;
    $('send-gps').disabled=value || !state?.before || !!state.sent;
    $('retry-gps').disabled=value || !state?.sent || !!state.retry;
    $('show-sql').disabled=value || !state?.sql;
  }
  async function post(action,host=false) {
    const controller = new AbortController();
    const abort = setTimeout(()=>controller.abort(),15000);
    httpCode=0;
    try {
      const response=await fetch(host?'/api/gps-host':'/api/gps-demo',{
        method:'POST',cache:'no-store',signal:controller.signal,
        headers:{'Content-Type':'application/json',...(host?{'X-Atlas-Host':'present'}:{})},
        body:JSON.stringify(host?{action}:{action,key})
      });
      httpCode=response.status;
      if (httpCode>=500) throw new Error('Host unavailable. Check the tunnel and retry this step.');
      const data=await response.json();
      if (!response.ok) throw new Error(data.error||'Could not reach the presenter session.');
      return data;
    } finally {clearTimeout(abort);}
  }
  function showMap(data) {
    const row=data.position;
    lastData={run_id:data.run_id,couriers:[row],orders:[]};
    renderMap(lastData);
    fleetMap.init();
    const points=[data.before,row].map(r=>[r.latitude,r.longitude]);
    fleetMap.map?.invalidateSize({pan:false});
    fleetMap.map?.fitBounds(points,{padding:[40,40],maxZoom:16,animate:false});
    fleetMap.setHistory([data.before,row],fleetMap.key);
    startMarker?.remove();
    if(fleetMap.map && row.event_time!==data.before.event_time) {
      startMarker=window.L.circleMarker(points[0],{radius:7,color:'#fff',weight:2,fillColor:'#244e77',fillOpacity:1})
        .bindTooltip('Before',{permanent:true,direction:'left',offset:[-8,0]})
        .addTo(fleetMap.map);
    }
    $('freshness').textContent='Synthetic data · ClickHouse';
  }
  function draw(data) {
    state=data;
    $('gps-connect').hidden=true;
    $('gps-show').hidden=false;
    $('presenter-code').value='';
    tracking.hidden=!data.before;
    const {before,position:row,event,counts,retry,sent}=data;
    if (!before) {notice('Waiting for the first position in ClickHouse…'); return false;}
    if (!row) {notice('Waiting for a fresh position…');return false;}
    const coords=r=>Number(r.latitude).toFixed(6)+', '+Number(r.longitude).toFixed(6);
    $('gps-courier').textContent='Courier '+row.courier_id.slice(0,8);
    $('gps-before').textContent=coords(before);
    $('gps-before-utc').textContent=gpsTime(before.event_time);
    const changed=gpsTime(before.event_time)!==gpsTime(row.event_time);
    $('gps-after').textContent=changed?coords(row):'Waiting for update';
    $('gps-after-utc').textContent=changed?gpsTime(row.event_time):'';
    if (!tracking.hidden) showMap(data);
    if (!event) {notice('Courier '+row.courier_id.slice(0,8)+' is ready.');return true;}
    $('gps-id').textContent=event.event_id.slice(0,8);
    $('gps-first').textContent=sent.http===202?'202 · Accepted':'200 · Already accepted';
    $('gps-second').textContent=retry ? retry.http+' · '+retry.accepted+' new events' : 'Ready to retry';
    $('gps-result').textContent=counts.physical+' '+(counts.physical===1?'row':'rows')+' · '+counts.distinct_ids+' '+(counts.distinct_ids===1?'ID':'IDs');
    $('gps-ids').textContent='Run '+data.run_id+' · Courier '+row.courier_id+' · Event '+event.event_id;
    $('gps-sql').querySelector('pre').textContent=data.sql;
    if (counts.physical>1 || (retry && (retry.accepted!==0 || retry.duplicates!==1))) {
      notice('Unexpected duplicate or retry receipt. Check the SQL result.',true);
      return true;
    }
    const match=counts.physical===1 && counts.distinct_ids===1 && counts.matches===1 &&
      coords(row)===coords(event) && gpsTime(row.event_time)===gpsTime(event.event_time);
    if (!match) {notice('Kafka acknowledged the update. Waiting for ClickHouse and the map…');return false;}
    notice(retry?'One stored event after retry. The map matches the GPS coordinates and UTC time.':'Position confirmed. Retry the same GPS update to check for duplicates.');
    return true;
  }
  async function run(action,attempt=0) {
    if(busy)return;
    clearTimeout(timer);
    lock(true);
    notice(action==='inspect'?'Checking ClickHouse…':'Waiting for the host…');
    try {
      if (action==='open'||action==='close') {
        const reply=await post(action,true);
        $('host-key').value=reply.key||'';
        $('host-key').type='password';
        $('show-code').textContent='Show code';
        $('gps-share').hidden=$('gps-close').hidden=!reply.key;
        $('gps-open').hidden=!!reply.key;
        notice(reply.key?'Session ready for 30 minutes.':'Session closed.');
        return;
      }
      if (action!=='inspect') {
        const response=await post(action);
        $('gps-id').textContent=response.event_id.slice(0,8);
        $('gps-first').textContent=action==='send'?'HTTP '+response.receipt.http:$('gps-first').textContent;
        if(action==='retry')$('gps-second').textContent='HTTP '+response.receipt.http;
      }
      if(!draw(await post('inspect'))){
        if(attempt<18) timer=setTimeout(()=>run('inspect',attempt+1),550);
        else notice('Still waiting for ClickHouse. Check again to refresh the same event.',true);
      } else if (readOnly && $('guided-check').checked && action==='inspect' && !state.retry?.accepted && !$('gps-status').classList.contains('failed')) {
        guide.start();
      }
    } catch (error) {
      if (httpCode===403) resetPresenter();
      notice(error.name==='AbortError'?'Connection timed out. Retry the same step.':error.message,true);
    } finally {lock(false);}
  }
  $('pair-gps').onsubmit=e=>{
    e.preventDefault();
    if(busy)return;
    key=$('presenter-code').value.trim();
    run('inspect');
  };
  $('copy-code').onclick=async()=>{
    try {await navigator.clipboard.writeText($('host-key').value); notice('Presenter code copied.');}
    catch {notice('Use Show code to copy it manually.');}
  };
  $('show-code').onclick=()=>{
    const hidden=$('host-key').type==='password';
    $('host-key').type=hidden?'text':'password';
    $('show-code').textContent=hidden?'Hide code':'Show code';
  };
  $('gps-open').onclick=()=>run('open');
  $('gps-close').onclick=()=>run('close');
  $('send-gps').onclick=()=>run('send');
  $('retry-gps').onclick=()=>run('retry');
  $('inspect-gps').onclick=()=>run('inspect');
  function resetPresenter() {
    clearTimeout(timer);
    key='';
    state=null;
    $('presenter-code').value='';
    $('gps-connect').hidden=false;
    $('gps-show').hidden=tracking.hidden=$('gps-sql').hidden=true;
    $('show-sql').setAttribute('aria-expanded','false');
    $('show-sql').textContent='Show SQL';
    $('gps-id').textContent='Ready';
    for (const id of ['gps-first','gps-second','gps-result']) $(id).textContent='Waiting';
    $('gps-ids').textContent=$('gps-sql').querySelector('pre').textContent='';
    notice('');
  }
  $('disconnect').onclick=resetPresenter;
  $('show-sql').onclick=()=>{
    const box=$('gps-sql');
    box.hidden=!box.hidden;
    $('show-sql').setAttribute('aria-expanded',String(!box.hidden));
    $('show-sql').textContent=box.hidden?'Show SQL':'Hide SQL';
  };
  const guide=window.atlasGPSGuide({
    getState:()=>state, post, draw, resetPresenter, notice,
    expired:()=>httpCode===403,
  });
})();
