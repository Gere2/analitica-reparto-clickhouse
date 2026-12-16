'use strict';
// Use the original dashboard and its GPS receipts. Only Next can initiate a write.
window.atlasGPSGuide=function({getState,post,draw,resetPresenter,notice,expired}) {
  const $=id=>document.getElementById(id);
  const steps=[
    ['6','One courier in Madrid','The courier ID and the starting coordinates identify the delivery we will follow.', '#gps-position'],
    ['6','Kafka accepts the update','Atlas confirms the GPS update after Kafka commits the transaction.', '#gps-first'],
    ['6','The same event arrives twice','Atlas recognises the same ID and payload. The retry adds zero events.', '#gps-second'],
    ['7','The map catches up','The blue point is the starting position. The green marker is the latest position returned by ClickHouse.', '#map'],
    ['7','One row, one ID','The query counts physical rows and distinct event IDs. Both counts are one for this GPS update.', '#gps-result'],
  ];
  const box=document.createElement('aside');
  box.id='gps-guide';
  box.setAttribute('aria-label','Guided presentation');
  box.hidden=true;
  box.innerHTML=`
    <div class="guide-head"><span id="guide-index"></span><button type="button" id="guide-exit">Exit</button></div>
    <div aria-live="polite" aria-atomic="true">
      <h2 id="guide-title"></h2>
      <p id="guide-copy"></p>
      <p id="guide-note" role="status"></p>
    </div>
    <div class="guide-actions">
      <button type="button" class="secondary" id="guide-back">Back</button>
      <button type="button" id="guide-next">Next →</button>
    </div>
    <progress id="guide-progress" max="5" value="1" aria-label="Tour progress"></progress>`;
  document.body.append(box);
  const mode=document.createElement('span');
  mode.id='guide-mode';
  mode.hidden=true;
  document.querySelector('.shell > header').append(mode);
  const next=$('guide-next'), back=$('guide-back'), note=$('guide-note');
  // Only the local presentation loads the expanded history view.
  const proof=window.atlasGPSProof?.({getState,post,controls});
  if(proof)steps[4]=['7','Find our event','Starting the fleet…','#gps-stored'];
  let step=-1, pending=false, failed=false, highlighted, unlockAt=0;
  const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));
  const narrow=()=>window.matchMedia('(max-width: 930px), (max-height: 570px)').matches;
  function controls() {
    back.disabled=pending || step<=0;
    const finding=step===4 && proof && !proof.found();
    next.disabled=pending || (step===steps.length-1 && !finding && window.parent===window);
    $('guide-exit').disabled=pending;
    next.textContent=pending?'Waiting…':failed?'Try again':finding?proof.button():step===steps.length-1?(window.parent===window?'Complete':'Slide 7 →'):'Next →';
    box.setAttribute('aria-busy',String(pending));
  }
  function clearFocus(){
    highlighted?.removeAttribute('data-tour-highlight');
    highlighted=null;
  }
  function highlight(selector) {
    clearFocus();
    const target=document.querySelector(selector);
    highlighted=target.tagName==='STRONG'?target.parentElement:target;
    highlighted.setAttribute('data-tour-highlight','');
    requestAnimationFrame(()=>{
      if(!highlighted)return;
      const rect=highlighted.getBoundingClientRect();
      const top=narrow()?54:16;
      const limit=narrow()?box.getBoundingClientRect().top-12:innerHeight-12;
      if(rect.top<top || rect.bottom>limit) {
        window.scrollBy({top:rect.top-top-Math.max(0,(limit-top-rect.height)/2),behavior:'instant'});
      }
    });
  }
  function show(index){
    step=index;
    const [slide,title,body,selector]=steps[index];
    document.body.dataset.gpsStep=String(index+1);
    $('guide-index').textContent='Step '+(index+1)+' of '+steps.length+'  ·  Slide '+slide;
    $('guide-progress').value=index+1;
    $('guide-title').textContent=title;
    $('guide-copy').textContent=index===1 && getState().sent?.http===200 ?
      'Atlas had already accepted this event. The recovered receipt reports HTTP 200.' : body;
    note.textContent='';
    note.classList.remove('failed');
    mode.textContent='Live GPS · Synthetic courier';
    $('gps-sql').hidden=index!==4 || !!proof;
    $('gps-sql').querySelector('pre').setAttribute('aria-label','ClickHouse verification query');
    window.scrollTo({top:0,behavior:'instant'});
    if(index===4 && proof){
      clearFocus();
      proof.enter();
    }else{
      proof?.leave();
      highlight(selector);
    }
    controls();
  }
  function start(){
    if(step!==-1 || !getState()?.before)return;
    pending=failed=false;
    document.body.classList.add('gps-guided');
    box.hidden=mode.hidden=false;
    const state=getState();
    show(state.retry?2:state.sent?1:0);
    next.focus({preventScroll:true});
    unlockAt=performance.now()+350;
  }
  function close(){
    if(pending)return;
    clearFocus();
    step=-1;
    box.hidden=mode.hidden=true;
    document.body.classList.remove('gps-guided');
    delete document.body.dataset.gpsStep;
    proof?.leave();
    $('gps-sql').hidden=true;

    resetPresenter();
    $('presenter-code').focus({preventScroll:true});
  }
  function checked(data,expectRetry) {
    const {sent,retry,counts,event,position,before}=data;
    if(!sent || !event || !position || !before || !counts)return false;
    if(counts.physical>1 || (retry && (retry.http!==200 || retry.accepted!==0 || retry.duplicates!==1))) {
      throw new Error('Unexpected counts. Check this run before continuing.');
    }
    return (!expectRetry || !!retry) && counts.physical===1 && counts.distinct_ids===1 && counts.matches===1 &&
      position.courier_id===before.courier_id && gpsTime(position.event_time)===gpsTime(event.event_time) &&
      Math.abs(position.latitude-event.latitude)<1e-8 && Math.abs(position.longitude-event.longitude)<1e-8;
  }
  async function gps(index) {
    const retry=index===2;
    const state=getState();
    if(retry?state.retry:state.sent) {
      if(checked(state,retry))return;
    }
    // On a lost reply inspect the existing session before deciding to retry.
    const snapshot=failed?await post('inspect'):state;
    let expected=snapshot.event?.event_id;
    if(!(retry?snapshot.retry:snapshot.sent)){
      const ack=await post(retry?'retry':'send');
      if(expected && ack.event_id!==expected)throw new Error('The active event changed. Check the presenter session.');
      expected=ack.event_id;
    }
    note.textContent='Checking the stored ID, time and position…';
    const deadline=performance.now()+12000;
    do {
      const data=await post('inspect');
      if(data.run_id!==state.run_id || (data.event && data.event.event_id!==expected))
        throw new Error('The session changed. Reconnect with the host.');
      if(checked(data,retry)){
        draw(data);
        return;
      }
      await pause(500);
    } while(performance.now()<deadline);
    throw new Error('Still waiting for the matching ClickHouse row. Check this event again.');
  }
  async function advance(){
    if(step<0 || pending || performance.now()<unlockAt)return;
    if(step===steps.length-1) {
      if(proof && !proof.found()){
        unlockAt=performance.now()+450;
        await proof.find();
        controls();
        return;
      }
      // Only a navigation signal leaves the frame, never the session key or data.
      if(window.parent!==window)window.parent.postMessage('atlas-live-sql-done','*');
      return;
    }
    const target=step+1;
    pending=true;
    controls();
    note.classList.remove('failed');
    try {
      if(target===1 || target===2){
        note.textContent=target===1?'Waiting for Kafka…':'Checking the identical retry…';
        await gps(target);
      }
      failed=false;
      show(target);
    } catch (error) {
      if(expired()){
        pending=false;close();notice('The code expired. Reconnect with a new code.',true);return;
      }
      failed=true;
      note.textContent=error.name==='AbortError'?'Connection timed out. Check this event again.':error.message;
      note.classList.add('failed');
    } finally {
      pending=false;
      unlockAt=performance.now()+400;
      controls();
      if(step>=0 && !next.disabled)next.focus({preventScroll:true});
    }
  }
  function previous(){
    if(step<=0||pending)return;
    if(step===4 && proof?.found()){
      proof.overview(); controls(); unlockAt=performance.now()+350; return;
    }
    // Moving the spotlight never rewinds the database or submits a new event.
    failed=false;
    show(step-1);
    unlockAt=performance.now()+350;
  }
  next.onclick=advance;
  back.onclick=previous;
  $('guide-exit').onclick=close;
  document.addEventListener('keydown',e=>{
    if($('proof-query')?.open)return;
    if(step<0||e.ctrlKey||e.metaKey||e.isComposing||e.target.matches('input,textarea,select,[contenteditable=true]'))return;
    const forward=['ArrowRight','PageDown',' ','Enter'].includes(e.key);
    const reverse=['ArrowLeft','PageUp'].includes(e.key);
    if(!forward&&!reverse)return;
    if([' ','Enter'].includes(e.key)&&e.target.closest('button,a,summary')&&e.target!==next)return;
    e.preventDefault();
    if(e.repeat)return;
    if(forward)advance();else previous();
  });
  return {start};
};
