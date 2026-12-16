const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const vm=require('node:vm');

function setup(){
  const elements=new Map(), actions=[], samples=[];
  let time=0, shown, last, loseReply=false;
  function node(id){
    if(!elements.has(id))elements.set(id,{
      dataset:{},classList:{add(){},remove(){}},querySelector:node,
      setAttribute(){},removeAttribute(){},append(){},focus(){},
    });
    return elements.get(id);
  }
  const body=node('body');
  const context=vm.createContext({
    window:{scrollTo(){}},performance:{now:()=>time},matchMedia:()=>({matches:true}),
    document:{body,getElementById:node,createElement:node,querySelector:node,addEventListener(){}},
    requestAnimationFrame(){},gpsTime:stamp=>stamp,
  });
  context.window.parent=context.window;
  vm.runInContext(readFileSync(join(__dirname,'../web/gps-guide.js'),'utf8'),context);
  const before={courier_id:'courier'},position={...before,latitude:40,longitude:-3,event_time:'now'};
  last=shown={run_id:'demo',before,position:before};
  const guide=context.window.atlasGPSGuide({
    getState:()=>shown,draw:data=>{shown=data;},tab(){},sample:n=>samples.push(n),
    last:15,expired:()=>false,notice(){},resetPresenter(){},
    post:async action=>{
      actions.push(action);
      if(action==='inspect')return last;
      if(action==='send'){
        last={...last,position,sent:{http:202},counts:{physical:1,distinct_ids:1,matches:1},
              event:{...position,event_id:'stable'}};
        if(loseReply)throw new Error('Lost receipt');
      }
      if(action==='retry')last={...last,retry:{http:200,duplicates:1,accepted:0}};
      return {event_id:'stable'};
    }
  });
  return {
    guide,actions,samples,node,
    lose(){loseReply=true;},step:()=>Number(body.dataset.gpsStep),
    next(){time+=1000;return node('guide-next').onclick();},
    back(){time+=1000;node('guide-back').onclick();},
  };
}
test('one send, one retry, live SQL stays visible at the end',async()=>{
  const f=setup();f.guide.start();
  await Promise.all([f.next(),f.next()]);
  assert.equal(f.step(),2);
  await f.next();
  f.back();await f.next();await f.next();await f.next();
  assert.equal(f.step(),5);
  assert.equal(f.node('gps-sql').hidden,false);
  assert.deepEqual(f.samples,[]);
  await f.next();await f.next();await f.next();await f.next();
  assert.deepEqual(f.actions,['send','inspect','retry','inspect']);
  assert.deepEqual(f.samples,[]);
  assert.equal(f.step(),5);
});
test('a lost receipt holds the slide and recovers by inspecting the same session',async()=>{
  const f=setup();f.guide.start();f.lose();
  await f.next();
  assert.equal(f.step(),1);
  assert.equal(f.node('guide-next').textContent,'Try again');
  await f.next();assert.equal(f.step(),2);
  assert.equal(f.actions.filter(a=>a==='send').length,1);
});
test('no recorded data or practice controls in the public GPS route',()=>{
  for(const name of ['gps-guide','gps-demo']){
    const script=readFileSync(join(__dirname,'../web/'+name+'.js'),'utf8');
    assert.doesNotMatch(script,/528d2566|rehearse|gps-practice|play-recording|run-20|Recorded Mac|gps-sample/i);
  }
});
