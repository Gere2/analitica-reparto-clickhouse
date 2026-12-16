'use strict';
// Two views within step 5. Fleet writes are bounded, lookup is always read-only.
window.atlasGPSProof=function({getState,post,controls}){
  const panel=document.createElement('section');
  panel.id='gps-proof';
  panel.hidden=true;
  panel.innerHTML=`
    <div id="fleet-stats">
      <div><span>GPS rows in ClickHouse</span><strong id="fleet-n">…</strong></div>
      <div><span>Couriers</span><strong id="fleet-size">…</strong></div>
      <div><span>Fleet batches in Kafka</span><strong id="fleet-ack">…</strong></div>
      <span id="fleet-status" role="status">Connecting</span>
    </div>
    <div id="fleet-city">
      <img src="/assets/madrid-local.png" alt="">
      <canvas role="img" aria-label="Synthetic couriers in Madrid. Each trail follows recent positions stored in ClickHouse."></canvas>
      <span class="city-title">Madrid <small>GPS history</small></span>
      <small class="city-credit">© OpenStreetMap contributors</small>
    </div>
    <div id="fleet-caption"><span id="fleet-key">Waiting for positions from ClickHouse…</span><span id="fleet-clock"></span></div>
    <aside id="fleet-info">
      <div id="target-header"><span>Our GPS event</span><strong id="target-id"></strong></div>
      <div id="target-receipts"></div>
      <div id="fleet-sample"><h3>Latest GPS IDs by courier</h3><div id="fleet-list"></div></div>
      <div id="proof-data" hidden>
        <dl><div><dt>Physical rows</dt><dd id="proof-rows"></dd></div>
            <div><dt>Distinct IDs</dt><dd id="proof-ids"></dd></div></dl>
        <div id="gps-stored"></div>
        <div class="recheck"><span id="proof-time"></span><button type="button" class="secondary" id="proof-refresh">Check again</button></div>
      </div>
      <div id="proof-warning" role="alert" hidden></div>
    </aside>
    <div class="proof-code" hidden>
      <button type="button" id="proof-open">Full query</button>
      <pre><b>SELECT</b> count(), uniqExact(event_id)
<b>FROM</b> delivery_atlas.courier_positions
<b>WHERE</b> simulation_run_id = '<span id="proof-run"></span>'
  <b>AND</b> event_id = <mark id="proof-event"></mark></pre>
    </div>
    <dialog id="proof-query" aria-label="Full verification SQL">
      <div><h2>ClickHouse verification</h2><button type="button" id="proof-close">Close</button></div>
      <pre></pre><p></p>
    </dialog>`;
  $('gps-sql').before(panel);
  const city=window.atlasCity($('fleet-city')), query=$('proof-query'), code=panel.querySelector('.proof-code');
  const num=n=>n.toLocaleString('en-US');
  const put=(id,t)=>{$(id).textContent=t};
  const guide=(title,text)=>{put('guide-title',title);put('guide-copy',text)};
  $('proof-open').onclick=()=>query.showModal();
  $('proof-close').onclick=()=>query.close();
  let view=null, generation=0, revision=0, timer, complete=false, busy=false, found=false, stopped=false, waiting=false;
  const active=()=>!panel.hidden && !document.hidden &&
    (window===window.parent || (window.frameElement ? !window.frameElement.inert : document.hasFocus()));
  function status(text,phase){
    put('fleet-status',text);$('fleet-status').dataset.phase=phase;
  }
  function warning(text){
    put('proof-warning',text);$('proof-warning').hidden=!text;
  }
  function overview(){
    revision++;found=false;busy=false;waiting=false;
    panel.dataset.mode='overview';delete panel.dataset.verified;
    code.hidden=$('proof-data').hidden=true;$('fleet-sample').hidden=false;
    city.overview();warning('');
    put('fleet-key','Dots show couriers. Trails show their last ten GPS readings.');
    guide('Can we find our GPS update?','Watch the GPS count grow, then search this run with the full event ID from the phone.');
    controls();
  }
  function display(d){
    if(d.run_id!==getState().run_id || !Array.isArray(d.drivers))throw Error('Session changed');
    const changed=!view || view.rows!==d.rows;
    view=d;
    complete=d.batches===d.limit && d.rows>=d.batch_size*d.limit+2;
    put('fleet-ack',d.batches+' / '+d.limit);
    if(changed){
      put('fleet-n',num(d.rows));put('fleet-size',num(d.drivers.length));
      city.load(d);
      const cells=document.createDocumentFragment();
      for(const row of d.drivers.filter(row=>row.id!==getState().before.courier_id).slice(0,6)){
        const line=document.createElement('div');
        const id=document.createElement('strong'); id.textContent=row.eid.slice(0,8);id.title=row.eid;
        line.append('Courier '+row.id.slice(0,6),id);cells.append(line);
      }
      $('fleet-list').replaceChildren(cells);
      put('fleet-clock',num(d.batch_size)+' GPS updates per batch');
    }
    status(complete?'Complete':d.batches===d.limit?'Checking':'Live',complete?'done':'running');
    if(waiting && d.rows>=d.batch_size+2)find();
  }
  async function poll(){
    clearTimeout(timer);
    if(complete || panel.hidden)return;
    const token=generation;
    if(!active()){timer=setTimeout(poll,750);return}
    try{
      const data=await post(view && view.batches>=view.limit?'fleet_view':'fleet_tick');
      if(token!==generation)return;
      stopped=false;
      display(data);
      if(!complete)timer=setTimeout(poll,515);
    }catch{
      if(token!==generation)return;
      stopped=true;waiting=false;status('Paused','error');
      if(!found)guide('Fleet paused','The map shows the last confirmed count. Retry the fleet or check the original GPS event.');
    }
    controls();
  }
  async function find(){
    if(busy||panel.hidden)return;
    if((!view || view.rows<view.batch_size+2) && !stopped){
      waiting=true;
      guide('Waiting for the first batch','The search will start when ClickHouse shows the first 5,000 fleet updates.');
      controls();return;
    }
    waiting=false;busy=true;controls();
    const token=++revision, expected=getState();
    try{
      const data=await post('inspect');
      if(token!==revision)return;
      const {counts,stored_rows:rows,before,position,event,retry}=data;
      if(data.run_id!==expected.run_id || event?.event_id!==expected.event.event_id ||
          !counts || !data.checked_at || !Array.isArray(rows) || rows.length!==Math.min(2,counts.physical))
        throw Error('Invalid result');
      const {physical,distinct_ids:ids,matches}=counts;
      const r=rows[0];
      const mapped=view?.drivers.find(driver=>driver.eid===event.event_id && driver.id===before.courier_id);
      const exact=physical===1 && ids===1 && matches===1 && r.event_id===event.event_id &&
        r.courier_id===before.courier_id && gpsTime(r.event_time)===gpsTime(event.event_time) &&
        r.latitude===event.latitude && r.longitude===event.longitude &&
        position?.courier_id===r.courier_id && gpsTime(position.event_time)===gpsTime(r.event_time) &&
        position.latitude===r.latitude && position.longitude===r.longitude &&
        (!view || (mapped && mapped.points[0][0]===r.latitude && mapped.points[0][1]===r.longitude)) &&
        retry?.http===200 && retry.accepted===0 && retry.duplicates===1;
      found=true;panel.dataset.mode='result';panel.dataset.verified=String(!!exact);
      $('fleet-sample').hidden=true;code.hidden=$('proof-data').hidden=false;
      put('proof-run',data.run_id);put('proof-event',"'"+event.event_id+"'");
      put('proof-rows',physical);put('proof-ids',ids);
      put('proof-time',gpsTime(data.checked_at).slice(11,19)+' UTC');
      query.querySelector('pre').textContent=data.sql;
      query.querySelector('p').textContent=$('gps-ids').textContent;
      $('gps-stored').replaceChildren();
      for(const row of rows){
        const div=document.createElement('div');
        const title=document.createElement('b');
        title.textContent='Courier '+row.courier_id.slice(0,8)+' · '+gpsTime(row.event_time).slice(11,23)+' UTC';
        title.title=row.event_id;
        div.append(title,row.latitude.toFixed(6)+', '+row.longitude.toFixed(6));
        $('gps-stored').append(div);
      }
      if(exact){
        city.locate(r,before);warning('');
        put('fleet-key','Blue marks the start. Gold marks the GPS event we retried.');
        guide('Two requests, one row','The full ID matches the gold point. A duplicate would give us two rows with one distinct ID.');
      }else{
        city.overview();put('fleet-key','The lookup could not confirm one matching position.');
        warning(physical>1?'Multiple rows for this event ID.':'The GPS row or map does not match.');
        guide('Check the GPS history','Review the physical rows and coordinates before continuing.');
      }
    }catch{
      if(token!==revision)return;
      overview();warning('ClickHouse could not verify this event. Try the search again.');
    }finally{
      if(token===revision){busy=false;controls()}
    }
  }
  $('proof-refresh').onclick=find;
  return {
    enter(){
      generation++; view=null;complete=stopped=false;panel.hidden=false;
      const data=getState();put('target-id',data.event.event_id.slice(0,8));$('target-id').title=data.event.event_id;
      put('target-receipts','HTTP '+data.sent.http+' · Retry '+data.retry.http+' · '+data.retry.accepted+' new events');
      for(const id of ['fleet-n','fleet-ack','fleet-size'])put(id,'…');
      put('fleet-clock','');$('fleet-list').replaceChildren();status('Connecting','starting');
      overview();poll();
    },
    leave(){
      if(panel.hidden)return;
      generation++;revision++;clearTimeout(timer);city.clear();
      if(query.open)query.close();panel.hidden=true;found=false;
      requestAnimationFrame(()=>{
        const data=getState();
        if(document.body.dataset.gpsStep!=='4'||!data?.position||!fleetMap.map)return;
        fleetMap.map.invalidateSize({pan:false});
        fleetMap.map.fitBounds([data.before,data.position].map(p=>[p.latitude,p.longitude]),{padding:[36,36],maxZoom:16,animate:false});
      });
    },
    found:()=>found,overview,find,
    button:()=>busy?'Searching…':waiting?'Waiting…':'Find our event →'
  };
};
