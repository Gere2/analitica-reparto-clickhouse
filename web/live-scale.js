'use strict';
(()=>{
const $=id=>document.getElementById(id);
const show=(id,v)=>$(id).textContent=v;
const num=value=>value.toLocaleString('en-US');
const done=s=>['verified','stopped','failed','idle'].includes(s);
const framed=window.parent!==window;
let latest=null,owns=false,poll=null,seq=0,waiting=false,leaving=false;
const trails=new Map();
let target=50000;
function setTarget(amount){
  target=amount;
  show('target','/ '+num(amount));
  $('track').setAttribute('aria-valuemax',amount);
  show('batches','0 / '+(amount/5000));
  show('description',num(amount/25)+' simulated orders, 25 events each.');
  document.querySelectorAll('[name=size]').forEach(x=>x.checked=Number(x.value)===amount);
}
document.querySelectorAll('[name=size]').forEach(x=>x.onchange=()=>setTarget(Number(x.value)));
setTarget(new URLSearchParams(location.search).get('mode')==='extended'?200000:50000);
function renderPositions(rows){
 if(!rows.length)return;
 const root=$('markers'),w=root.clientWidth,h=root.clientHeight;
 const fragment=document.createDocumentFragment();
 root.querySelectorAll('.tail').forEach(el=>el.remove());
 rows.forEach(({id,lat,lon},i)=>{
  let state=trails.get(id);
  const x=(Number(lon)+3.7179279327392583)/.022616386413574*100;
  const merc=a=>Math.log(Math.tan(Math.PI/4+a*Math.PI/360));
  const top=merc(40.41540751742568);
  const y=100*(top-merc(lat))/(top-merc(40.404346392451686));
  if(!state){
    const dot=document.createElement('span');
    dot.className=i===0?'dot lead':'dot';
    dot.title='Courier '+id.slice(0,8);
    root.appendChild(dot);
    state={dot,points:[]};trails.set(id,state);
  }
  const prev=state.points.at(-1);
  if(!prev||x!==prev[0]||y!==prev[1])state.points.push([x,y]);
  if(state.points.length>(i===0?7:3))state.points.shift();
  state.dot.style.left=x+'%';state.dot.style.top=y+'%';
  for(let j=1;j<state.points.length;j++){
    const [xa,ya]=state.points[j-1], [xb,yb]=state.points[j];
    const dx=(xb-xa)*w/100,dy=(yb-ya)*h/100;
    const tail=document.createElement('span');
    tail.className=i===0?'tail lead':'tail';
    Object.assign(tail.style,{left:xa+'%',top:ya+'%',width:Math.hypot(dx,dy)+'px',
       transform:'rotate('+Math.atan2(dy,dx)+'rad)',opacity:i===0?'.93':String(.18+.15*j)});
    fragment.appendChild(tail);
  }
 });
 root.prepend(fragment);
 $('tip').hidden=false;
 show('tip','Courier '+rows[0].id.slice(0,8)+'  ·  ClickHouse GPS');
}
function draw(d){
 if(latest?.run!==d.run){trails.clear();$('markers').replaceChildren();$('tip').hidden=true}
 if(d.target!==target)setTarget(d.target);
 latest=d;
 const finished=done(d.phase),verified=d.phase==='verified';
 const phase={starting:'Connecting',running:'Live',checking:'Checking IDs',verified:'Verified',stopped:'Stopped',failed:'Interrupted'}[d.phase];
 document.body.dataset.phase=d.phase;
 show('status',phase);
 show('run','Hybrid test  /  '+d.run.slice(0,8));
 show('sampling',d.drivers.length?d.drivers.length+' simulated couriers shown':'Waiting for GPS');
 show('visible',num(d.n));
 show('ack',num(d.ack));
 show('batches',d.batches+' / '+(d.target/5000));
 ['gps','clicks','orders'].forEach(id=>show(id,num(d[id])));
 $('fill').style.width=Math.min(100,100*d.n/d.target)+'%';
 $('track').setAttribute('aria-valuenow',d.n);
 $('pre').hidden=true;
 $('progress').hidden=false;
 $('stop').hidden=finished||!owns;
 $('stop').disabled=false;
 $('restart').hidden=!finished;
 show('elapsed',d.elapsed.toFixed(1)+' s');
 show('check',verified?'0 duplicates':d.phase==='checking'?'Checking IDs…':finished?phase:'Receiving batches');
 show('note',verified?num(d.ids)+' unique IDs  ·  '+num(d.delivered)+' delivered orders':d.error||
   (finished?'Partial run. Return to the 200M results.':d.gps?'Map positions come from ClickHouse. Simulated delivery time is compressed.':'Reading the first GPS batch from ClickHouse…'));
 renderPositions(d.drivers);
}
function unavailable(message){
 document.body.dataset.phase='offline';
 show('status','Disconnected');show('check','No live data');
 $('pre').hidden=true;$('progress').hidden=false;
 $('restart').hidden=false;
 show('note',message||'Cannot reach Atlas. Last reading retained. Choose 200M results to continue.');
}
async function request(payload){
 const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),8000);
 try{
  const res=await fetch('/api/live-scale',{cache:'no-store',signal:controller.signal,...(payload?{
    method:'POST',headers:{'Content-Type':'application/json','X-Atlas-Host':'present'},body:JSON.stringify(payload)
  }:{})});
  const data=await res.json();
  if(!res.ok){
    if(res.status===409&&payload?.action==='start'&&data.error.includes('already active')){owns=false;return request()}
    throw Error(data.error||'Unable to start');
  }
  return data;
 }finally{clearTimeout(timer)}
}
async function update(action){
 const n=++seq;
 clearTimeout(poll);
 if(action==='start'){
   if(waiting)return;
   $('restart').hidden=true;
   waiting=true;owns=true;
   $('launch').disabled=$('restart').disabled=true;
   show('status','Connecting');
   document.querySelectorAll('[name=size]').forEach(x=>x.disabled=true);
 }
 try{
  const d=await request(action?{action,...(action==='stop'?{run:latest.run}:{target})}:null);
  if(n!==seq||leaving||d.phase==='idle')return;
  if(!action&&latest&&latest.run!==d.run){unavailable('Another session started a different run.');return}
  draw(d);
  if(!done(d.phase))poll=setTimeout(()=>update(),285);
 }catch(e){
   if(n===seq&&!leaving){
    unavailable(e.message.includes('space')?e.message:'');
    if(!action&&latest&&!done(latest.phase))poll=setTimeout(()=>update(),1100);
   }
 }finally{
  if(action==='start'){document.querySelectorAll('[name=size]').forEach(x=>x.disabled=false);waiting=false;$('launch').disabled=$('restart').disabled=false}
 }
}
function release(){
 if(leaving)return;
 leaving=true;clearTimeout(poll);++seq;
 if(owns&&latest?.run&&!done(latest.phase)){
  fetch('/api/live-scale',{method:'POST',keepalive:true,headers:{'Content-Type':'application/json','X-Atlas-Host':'present'},
    body:JSON.stringify({action:'stop',run:latest.run})}).catch(()=>{});
 }
}
function back(){
 release();
 if(framed)window.parent.postMessage('atlas-scale-done','*');
 else location.assign('/plan-b.html#slide=9');
}
$('back').onclick=back;
$('launch').onclick=$('restart').onclick=()=>{if(!waiting)update('start')};
$('stop').onclick=()=>{if(latest?.run&&!done(latest.phase))update('stop')};
window.addEventListener('pagehide',release);
window.addEventListener('pageshow',e=>{if(e.persisted)location.reload()});
window.addEventListener('message',e=>{if(framed&&e.source===parent&&e.data==='atlas-scale-exit')release()});
window.addEventListener('resize',()=>{if(latest)renderPositions(latest.drivers)});
document.addEventListener('keydown',e=>{
 if(e.repeat||e.altKey||e.ctrlKey||e.metaKey)return;
 if(e.key==='Escape'){e.preventDefault();back()}
 if(['ArrowRight','PageDown'].includes(e.key)){
  e.preventDefault();
  if(waiting)return;
  if(!latest&&!$('pre').hidden)update('start');else back();
 }
});
// Only the same-origin local deck may start its own embedded run. A local file
// opens the ready screen and requires the presenter to press Start explicitly.
if(framed)parent.postMessage('atlas-scale-ready','*');
try{
 if(framed&&parent===top&&parent.location.origin===location.origin&&parent.location.pathname==='/plan-b.html'
    &&parent.document.querySelector('#scale-host[open] iframe')?.contentWindow===window)update('start');
}catch{}
})();
