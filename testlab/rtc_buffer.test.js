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

test('avoid splitting an aligned wall after a brief common buffer increase',()=>{
  const {player,context:c,probes}=setup();
  const tile=ms=>({delivery:'rtc',ice:{source:'tap'},ready:true,media:{isConnected:true},
    base:null,slowWindows:3,recovery:{},recentBufferMs:ms,bufferWindow:{stamp:8100},frameAt:8180});
  Object.assign(player,tile(579));
  const peers=[player,tile(605),tile(594),tile(501)];
  c.tryFresherRTC(player,8200,()=>{},peers);
  assert.equal(probes.length,0);
  assert.equal(player.recovery.bufferRetryAt,undefined);
  for(const [i,ms] of [533,559,580,506].entries())Object.assign(peers[i],tile(ms));
  c.tryFresherRTC(player,8400,()=>{},peers);
  assert.equal(probes.length,0);
  // A faster peer, a long queue or a persistent common delay still gets a probe.
  for(const q of peers){q.frameAt=15100;q.bufferWindow.stamp=15000;}
  c.tryFresherRTC(player,15150,()=>{},peers);
  assert.deepEqual(probes,[[player,true]]);
});
test('one laggard, a stalled feed or a hidden peer never delays repair',()=>{
  for(const change of [
    p=>p.recentBufferMs=120, p=>p.recentBufferMs=680, p=>p.slowWindows=0,
    p=>p.frameAt=7800, p=>p.resumedAt=8190, p=>p.media.isConnected=false,
    p=>p.bufferWindow.stamp=1000, p=>p.dead=true, p=>p.base=400, p=>p.audioProblem=true,
    p=>p.wallDelay=135, p=>p.wallDelay=681, p=>p.ice.source='recorder',p=>p.recentBufferMs=NaN]){
    const {player,context:c,probes}=setup();
    Object.assign(player,{delivery:'rtc',base:null,media:{isConnected:true},wallDelay:552,
       slowWindows:3,recentBufferMs:548,bufferWindow:{stamp:8100},frameAt:8180});
    const peer={...player,ice:{source:'tap'},media:{isConnected:true},bufferWindow:{stamp:8100}};
    change(peer);
    c.tryFresherRTC(player,8200,()=>{},[player,peer]);
    assert.deepEqual(probes,[[player,true]],String(change));
  }
});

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
  const periods=[90,720,730,490,510,535,540];
  for(let i=0;i<periods.length;i++){
    seconds+=40*periods[i]/1000;
    const stamp=2000*(i+1);
    sample(stamp,40*(i+1),seconds);
    c.tryFresherRTC(player,stamp+50,()=>{});
    assert.equal(probes.length,i===periods.length-1?1:0);
  }
  assert.deepEqual(probes,[[player,true]]);
});
