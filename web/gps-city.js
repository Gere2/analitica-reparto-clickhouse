'use strict';
// Positions come exclusively from the GPS history query. Each path is the last
// ten recorded samples, drawn in order on the same local Madrid map as step 4.
window.atlasCity=function(root){
  const c=root.querySelector('canvas'), g=c.getContext('2d');
  const map=root.querySelector('img');
  const reduced=matchMedia('(prefers-reduced-motion: reduce)');
  const merc=a=>Math.log(Math.tan(Math.PI/4+a*Math.PI/360));
  const top=merc(40.41540751742568),bottom=merc(40.404346392451686);
  const project=([lat,lon])=>[(lon+3.7179279327392583)/.022616386413574,(top-merc(lat))/(top-bottom)];
  let drivers=[], focus=null, zoomStart=0, batchStart=0, frame;
  function paint(now){
    const w=c.clientWidth,h=c.clientHeight;
    if(!w||!h)return;
    const dpr=Math.min(2,devicePixelRatio||1);
    if(c.width!==Math.round(w*dpr)||c.height!==Math.round(h*dpr)){
      c.width=Math.round(w*dpr);c.height=Math.round(h*dpr);
    }
    g.setTransform(dpr,0,0,dpr,0,0);g.clearRect(0,0,w,h);
    const t=reduced.matches?1:Math.min(1,Math.max(0,(now-zoomStart)/800));
    const u=focus?t*t*(3-2*t):0;
    const progress=reduced.matches?1:Math.min(1,Math.max(0,(now-batchStart)/1350));
    const W=Math.max(w,h*1056/680),H=W*680/1056;
    const z=1+u*Math.max(.1,Math.min(1.05,h/(H*.271)*.59-1));
    const center=focus?[(focus.a[0]+focus.b[0])/2,(focus.a[1]+focus.b[1])/2]:[.5,.5];
    const x=(w-W*z)/2+u*(.5-center[0])*W*z;
    const y=(h-H*z)/2+u*(.5-center[1])*H*z;
    map.style.width=W+'px';map.style.height=H+'px';
    map.style.transform='translate('+x+'px,'+y+'px) scale('+z+')';
    const px=([a,b])=>[x+a*W*z,y+b*H*z];
    function dot(a,b,r,fill,border,edge=1){
      g.beginPath();g.arc(a,b,r,0,Math.PI*2);g.fillStyle=fill;g.fill();
      if(border){g.strokeStyle=border;g.lineWidth=edge;g.stroke()}
    }
    g.globalAlpha=1-u*.61;
    for(const points of drivers){
      const index=Math.min(points.length-1,Math.floor(progress*points.length));
      const [a,b]=px(points[index]);
      if(a<-50||b<-50||a>w+50||b>h+50)continue;
      g.beginPath();
      for(let j=0;j<=index;j++){const [sx,sy]=px(points[j]);g.lineTo(sx,sy)}
      g.lineWidth=2.4;g.strokeStyle='#097060a6';g.stroke();
      dot(a,b,w>650?3.7:2.7,'#046153','#f8fff8',1.25);
    }
    g.globalAlpha=1;
    if(focus){
      const [a,b]=px(focus.a),[s,d]=px(focus.b);
      g.beginPath();g.moveTo(a,b);g.lineTo(s,d);g.strokeStyle='#fff';g.lineWidth=8;g.stroke();
      g.strokeStyle='#244e77';g.lineWidth=4;g.stroke();
      dot(a,b,7,'#244e77','white',2.5);
      dot(s,d,21,'#ffd34470','#8c5a15',1.6);dot(s,d,11,'#ffcb48','#182c24',3);
      const label=focus.id.slice(0,8);
      g.font='bold 17px ui-monospace,Menlo,monospace';g.textAlign='center';g.textBaseline='middle';
      const textW=g.measureText(label).width+24, labelX=s+textW+22<w?s+22:s-22-textW;
      g.fillStyle='#15382b';g.beginPath();g.roundRect(labelX,d-17,textW,34,6);g.fill();
      g.fillStyle='#ffe28d';g.fillText(label,labelX+textW/2,d);
    }
    if(progress<1 || (focus && t<1))frame=requestAnimationFrame(paint);
  }
  function draw(){cancelAnimationFrame(frame);frame=requestAnimationFrame(paint)}
  new ResizeObserver(draw).observe(c);
  return {
    load(data){
      drivers=data.drivers.map(row=>row.points.map(project).reverse());
      batchStart=performance.now();draw();
    },
    locate(row,before){
      if(focus?.id===row.event_id)return;
      focus={a:project([before.latitude,before.longitude]),b:project([row.latitude,row.longitude]),id:row.event_id};
      zoomStart=performance.now();draw();
    },
    overview(){focus=null;draw()},
    clear(){drivers=[];focus=null;cancelAnimationFrame(frame);g.clearRect(0,0,c.width,c.height)}
  };
};
