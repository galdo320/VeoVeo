'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');

function setup() {
  const probes=[];
  const context=vm.createContext({document:{hidden:false},ui:{seek:null}});
  vm.runInContext(readFileSync(join(__dirname,'../web/realtime.js'),'utf8'),context);
  context.wantsRTC=()=>true;
  context.probeRTC=(p,adopt,policy)=>probes.push([p,policy]);
  const player={ice:{source:'tap'},recovery:{},ready:true};
  const sample=(stamp,frames,seconds,id='stream')=>context.sampleRTCBuffer(player,
    {id,jitterBufferEmittedCount:frames,jitterBufferDelay:seconds},stamp);
  return {context,player,sample,probes};
}

test('only recently emitted frames drive the delay estimate',()=>{
  const {sample,player}=setup();
  sample(2000,100,400);
  for(let n=1;n<=3;n++)sample(2000+n*2000,100+40*n,400+4*n);
  assert.ok(player.jitterMs>1200);
  assert.equal(player.recentBufferMs,100);
  assert.equal(player.slowWindows,0);
});

test('three independent slow periods, one probe per wall and a cooldown',()=>{
  const {sample,player,context:c,probes}=setup();
  for(let n=1;n<=4;n++){
    sample(2000*n,40*n,108*n);
    sample(2000*n+200,40*n+4,108*n+10.8);
    if(n<4)c.tryFresherRTC(player,2000*n+250,()=>{});
  }
  assert.equal(probes.length,0);
  assert.equal(player.recentBufferMs,2700);
  assert.equal(player.slowWindows,3);
  c.document.hidden=true;
  c.tryFresherRTC(player,8300,()=>{});
  c.document.hidden=false;
  c.ui.seek=1;
  c.tryFresherRTC(player,8300,()=>{});
  c.ui.seek=null;
  c.tryFresherRTC({...player,ice:{source:'recorder'}},8300,()=>{});
  c.tryFresherRTC({...player,recovery:{bufferRetryAt:9900}},8300,()=>{});
  c.tryFresherRTC(player,16000,()=>{});
  assert.equal(probes.length,0);
  c.tryFresherRTC(player,8300,()=>{});
  c.tryFresherRTC({...player,recovery:{}},8400,()=>{});
  assert.deepEqual(probes,[[player,true]]);
  assert.equal(player.recovery.bufferRetryAt,98300);
});

test('counter changes, invalid measurements and wake-up cannot trigger recovery',()=>{
  for(const reset of [
      (p,s)=>s(10000,1,1), (p,s)=>s(10000,200,100,'new'), (p,s)=>s(10000,160,432),
      (p,s)=>s(14000,200,540), (p,s)=>s(10000,200,NaN),
      (p,s)=>{p.resumedAt=8600;s(10000,200,540);}
  ]){
    const {sample,player}=setup();
    for(let n=1;n<=4;n++)sample(n*2000,n*40,n*108);
    assert.equal(player.slowWindows,3);
    reset(player,sample);
    assert.equal(player.slowWindows,0);
    assert.equal(player.recentBufferMs,null);
  }
});

test('probe before a full second of backlog, never for a short spike',()=>{
  const {sample,player,context:c,probes}=setup();
  let seconds=0;
  const periods=[90,720,730,450,680,690,700];
  for(let i=0;i<periods.length;i++){
    seconds+=40*periods[i]/1000;
    const stamp=2000*(i+1);
    sample(stamp,40*(i+1),seconds);
    c.tryFresherRTC(player,stamp+50,()=>{});
    assert.equal(probes.length,i===periods.length-1?1:0);
  }
  assert.deepEqual(probes,[[player,true]]);
});
