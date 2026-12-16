'use strict';
// This file is only served by the isolated loopback demo. No access code leaves the page.
(() => {
  if (!['http://127.0.0.1:18416','http://127.0.0.1:18418'].includes(location.origin) || !presentingGPS) return;
  const form=document.getElementById('pair-gps');
  const label=form.querySelector('label');
  const field=document.getElementById('presenter-code');
  const btn=form.querySelector('button');
  const status=document.getElementById('gps-status');
  const options=document.getElementById('gps-options');
  label.hidden=true;
  options.hidden=true;
  btn.type='button';
  btn.textContent='Start live GPS on this Mac';
  const notice=t=>{status.textContent=t;};
  async function prepare(){
    if(btn.disabled)return;
    btn.disabled=true;
    notice('Preparing one courier in Kafka and ClickHouse…');
    try{
      const response=await fetch('/api/gps-host',{method:'POST',headers:{'Content-Type':'application/json','X-Atlas-Host':'present'},body:JSON.stringify({action:'open'}),signal:AbortSignal.timeout(15000)});
      if(response.status!==201)throw Error('Host unavailable');
      const data=await response.json();
      if(!/^[a-zA-Z0-9_-]{22}$/.test(data.key))throw Error('Missing local session');
      field.value=data.key;
      btn.disabled=false;
      form.requestSubmit();
    }catch(error){
      btn.disabled=false;
      notice('Could not start the local session. Check the Mac services and try again.');
    }
  }
  btn.addEventListener('click',prepare);
  document.getElementById('live-gps').textContent='Live GPS · Mac';
  // A new courier is created only on the presenter's explicit action from the local deck.
  if(window.parent===window.top && window.parent!==window.self){
    try{
      if(window.parent.location.origin===location.origin && window.parent.location.pathname==='/plan-b.html' && window.parent.document.querySelector('#atlas-live-host[open]'))prepare();
    }catch{/* External frames cannot control this host. */}
  }
})();
