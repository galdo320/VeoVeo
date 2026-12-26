'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');

const app=vm.createContext({});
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

test('pause uses the matching video time, replay provides context, and stale buttons cannot seek',()=>{
  let data, tick;
  const ctx={drawImage(){},getImageData:()=>({data})};
  const c=vm.createContext({document:{createElement:()=>({getContext:()=>ctx})},timeOf:String,t:x=>x});
  vm.runInContext(readFileSync(join(__dirname,'../web/event-video.js'),'utf8'),c);
  const freeze={hidden:true}, replay={hidden:true,dataset:{},parentNode:{querySelector:()=>freeze}};
  const photo={naturalWidth:320,complete:true,closest:()=>({querySelector:()=>({setAttribute(){}})})};
  const video={isConnected:true,readyState:4,requestVideoFrameCallback(fn){tick=fn;},
    closest:()=>({classList:{remove(){}}}),addEventListener(){},removeEventListener(){},
    play(){this.paused=false;return Promise.resolve();},pause(){this.paused=true;}};
  c.compareEvent(video,photo,{region:roi},{focus_ms:5000,start_ms:3000},replay,{});
  for(let i=0;i<28;i++){
    data=i===0?subject:i===1?frame(32,36,8,8,248):blank;
    tick(0,{mediaTime:1.5+i*.12});
  }
  assert.equal(freeze.hidden,false);
  freeze.onclick();
  assert.equal(video.currentTime,1.5);
  assert.equal(video.paused,true);
  replay.onclick();
  assert.ok(Math.abs(video.currentTime-.7)<.001);
  assert.equal(video.paused,false);
  video.stopComparison();
  for(const button of [freeze,replay]){
    assert.equal(button.hidden,true);
    assert.equal(button.onclick,null);
  }
});
