'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');

const app=vm.createContext({});
vm.runInContext(readFileSync(join(__dirname,'../web/review.js'),'utf8'),app);
vm.runInContext(readFileSync(join(__dirname,'../web/event-video.js'),'utf8'),app);

function frame(x=0,y=0,w=0,h=0,v=255){
  const pixels=new Uint8Array(128*72*4);
  for(let j=y;j<y+h;j++)for(let i=x;i<x+w;i++){
    const start=(128*j+i)*4;
    pixels.fill(v,start,start+3);
  }
  return pixels;
}
const roi=[.25,.5,.0625,8/72];
const subject=frame(32,36,8,8);
const blank=frame();

test('activity pictures retry busy slots and recent footage only for a bounded time',()=>{
  assert.equal(app.photoDelay(100,0,100),1000);
  assert.equal(app.photoDelay(100,1,200000),3000);
  assert.equal(app.photoDelay(100,2,200000),null);
  assert.equal(app.photoDelay(100,5,78000),30000);
  assert.equal(app.photoDelay(100,6,78000),null);
  assert.equal(app.photoDelay(100,2,99),null);
  assert.equal(app.photoDelay(100,NaN,100),null);
});

test('a late retry never replaces a new camera, a loaded picture or a detached card',()=>{
  const jobs=[];
  const ctx=vm.createContext({now:()=>1000,setTimeout:fn=>jobs.push(fn)});
  vm.runInContext(readFileSync(join(__dirname,'../web/event-video.js'),'utf8'),ctx);
  const target='/api/thumb/5.jpg?v=100&cam=wall&start=100';
  const img={dataset:{},src:target,isConnected:true,naturalWidth:0,getAttribute(k){return this[k];}};
  let active=true;
  const wait=()=>assert.ok(ctx.retryEventPhoto(img,100,()=>active));
  wait();
  jobs.shift()();
  assert.equal(img.src,target+'&retry=1');
  wait();
  img.src=target.replace('wall','door');
  jobs.shift()();
  assert.equal(img.src,target.replace('wall','door'));
  img.src=target;
  wait();
  img.naturalWidth=320;
  jobs.shift()();
  assert.equal(img.src,target);
  img.naturalWidth=0;
  wait();
  img.isConnected=false;
  jobs.shift()();
  assert.equal(img.src,target);
  img.isConnected=true;
  wait();
  active=false;
  jobs.shift()();
  assert.equal(img.src,target);
  img.src='/api/snapshot/door.jpg';
  assert.equal(ctx.retryEventPhoto(img,100,()=>true),false);
  assert.equal(jobs.length,0);
});

test('wait only for recent footage and stop even when the grid keeps advancing',()=>{
  const recent=app.canAwaitRecording;
  assert.equal(recent(100000,0,100200,60),true);
  assert.equal(recent(100000,3000,174999,60),true);
  assert.equal(recent(100000,3000,175000,60),false);
  assert.equal(recent(200000,75000,200500,60),false);
  assert.equal(recent(200010,3000,200000,60),false);
  assert.equal(recent(200000,120000,200000,600),false);
  assert.equal(recent(200000,4000,230000,12),false);
});

test('moving clock alone cannot match an event',()=>{
  assert.equal(app.evidenceScore(blank,frame(0,0,128,8),null),0);
  assert.equal(app.similarMoment(Array.from({length:50},(_,i)=>({at:i*.12,score:4+i%2}))),null);
});

test('a small missing object matters even when most of the scene agrees',()=>{
  const mismatch=app.evidenceScore(subject,blank,roi);
  assert.ok(mismatch>130);
  assert.equal(app.evidenceScore(subject,subject,roi),0);
  assert.equal(app.evidenceScore(subject,blank,[NaN,0,1,1]),app.evidenceScore(subject,blank,null));
});

test('select the best displayed picture, even before or well after the alert',()=>{
  for(const pos of [2.5,12.5]){
    const points=Array.from({length:150},(_,i)=>{
      const at=i/10;
      const pixels=at===pos?subject:Math.abs(at-pos)<.19?frame(32,36,8,8,240):blank;
      return {at,score:app.evidenceScore(subject,pixels,roi)};
    });
    assert.equal(app.similarMoment(points),pos);
    const old=points.map(p=>({...p,score:p.score+30}));
    assert.equal(app.similarMoment(old),null);
  }
});

test('do not present a match based on one corrupt frame or a short sample',()=>{
  const samples=Array.from({length:90},(_,i)=>({at:i/10,score:i===41?0:72}));
  assert.equal(app.similarMoment(samples),null);
  assert.equal(app.similarMoment([{at:1,score:2}]),null);
});

test('a fast crossing has to improve on its surroundings in more than one frame',()=>{
  const samples=Array.from({length:90},(_,i)=>({at:i/20,score:i===30?12:i===31?31:53}));
  assert.equal(app.similarMoment(samples,true),1.5);
  samples[31].score=48;
  assert.equal(app.similarMoment(samples,true),null);
});

test('explicit search waits for video, restores speed on pause, stop and close, and releases controls',()=>{
  const ctx={drawImage(){},getImageData:()=>({data:blank})};
  const c=vm.createContext({document:{createElement:()=>({getContext:()=>ctx})},t:x=>x});
  vm.runInContext(readFileSync(join(__dirname,'../web/review.js'),'utf8'),c);
  vm.runInContext(readFileSync(join(__dirname,'../web/event-video.js'),'utf8'),c);
  const find={hidden:true}, note={}, listeners=new Map();
  const replay={hidden:true,dataset:{},parentNode:{querySelector:q=>q==='#findPhoto'?find:null}};
  const photo={naturalWidth:320,complete:true,closest:()=>({querySelector:()=>({setAttribute(){}})})};
  let cancelled;
  const video={isConnected:true,readyState:0,currentTime:50,playbackRate:1.25,
    requestVideoFrameCallback(){return 7;},cancelVideoFrameCallback(id){cancelled=id;},
    closest:()=>({classList:{remove(){}}}),addEventListener(k,f){listeners.set(k,f);},
    removeEventListener(k,f){if(listeners.get(k)===f)listeners.delete(k);},
    play(){return Promise.resolve();},pause(){listeners.get('pause')?.();}};
  c.compareEvent(video,photo,{context:true},{focus_ms:34000,start_ms:3000},replay,note);
  assert.equal(find.disabled,true);
  find.onclick();
  assert.equal(video.currentTime,50);
  video.readyState=3;
  listeners.get('loadedmetadata')();
  assert.equal(find.disabled,false);
  for(const stop of [()=>find.onclick(),()=>video.pause(),()=>video.cancelPhotoSearch(),()=>video.stopComparison()]){
    find.onclick();
    assert.equal(video.currentTime,7);
    assert.equal(video.playbackRate,1.75);
    assert.equal(find.textContent,'Stop search');
    stop();
    assert.equal(video.playbackRate,1.25);
  }
  assert.equal(find.onclick,null);
  assert.equal(video.cancelPhotoSearch,null);
  assert.equal(find.hidden,true);
  assert.equal(cancelled,7);
  assert.equal(listeners.size,0);
});

test('an unmarked motion photo needs a unique moment, not the empty road',()=>{
  const road=Array.from({length:120},(_,i)=>({at:i/10,score:i>=32&&i<50?60:7+i%2}));
  assert.equal(app.similarMoment(road,true),null);
  const passing=road.map(p=>({...p,score:Math.abs(p.at-7)<.2?7:60}));
  assert.ok(Math.abs(app.similarMoment(passing,true)-7)<.21);
  assert.equal(app.similarMoment(passing.map(p=>p.at<.4?{...p,score:8}:p),true),null);
});

for(const reviewScale of [1,2])test('pause, replay and match use source time at scale '+reviewScale,()=>{
  let data, tick;
  const ctx={drawImage(){},getImageData:()=>({data})};
  const c=vm.createContext({document:{createElement:()=>({getContext:()=>ctx})},timeOf:String,t:x=>x});
  vm.runInContext(readFileSync(join(__dirname,'../web/review.js'),'utf8'),c);
  vm.runInContext(readFileSync(join(__dirname,'../web/event-video.js'),'utf8'),c);
  const freeze={hidden:true}, replay={hidden:true,dataset:{},parentNode:{querySelector:q=>q==='#freezeMoment'?freeze:null}};
  const photo={naturalWidth:320,complete:true,closest:()=>({querySelector:()=>({setAttribute(){}})})};
  const video={isConnected:true,readyState:4,reviewScale,requestVideoFrameCallback(fn){tick=fn;},
    closest:()=>({classList:{remove(){}}}),addEventListener(){},removeEventListener(){},
    play(){this.paused=false;return Promise.resolve();},pause(){this.paused=true;}};
  c.video=video;
  vm.runInContext('eventStart.set(video,100)',c);
  c.compareEvent(video,photo,{region:roi},{focus_ms:5000,start_ms:3000},replay,{});
  // A queued frame after a seek is outside the search interval and
  // would otherwise end the search before the matching picture arrives.
  tick(110,{mediaTime:27/reviewScale,expectedDisplayTime:90});
  for(let i=0;i<28;i++){
    data=i===0?subject:i===1?frame(32,36,8,8,248):blank;
    tick(0,{mediaTime:(1.5+i*.12)/reviewScale});
  }
  assert.equal(freeze.hidden,false);
  freeze.onclick();
  assert.equal(replay.dataset.moment,'4500');
  assert.equal(video.currentTime,1.5/reviewScale);
  assert.equal(video.paused,true);
  replay.onclick();
  assert.ok(Math.abs(video.currentTime-.7/reviewScale)<.001);
  assert.equal(video.paused,false);
  video.stopComparison();
  for(const button of [freeze,replay]){
    assert.equal(button.hidden,true);
    assert.equal(button.onclick,null);
  }
});
