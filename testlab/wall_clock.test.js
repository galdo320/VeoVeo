'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const vm=require('node:vm');
function wall(){
  const ctx=vm.createContext({hour:3600000,day:86400000,crypto:require('node:crypto').webcrypto,pref:()=>null,matchMedia:()=>({matches:true,addEventListener(){}})});
  for(const file of ['realtime','live'])
    vm.runInContext(readFileSync(join(__dirname,'../web/'+file+'.js'),'utf8'),ctx);
  return ctx;
}
function tile(){
  return {base:null,ready:true,frameAt:1000,wallDelay:150,delivery:'rtc',ice:{source:'tap'},
    media:{isConnected:true},history:[],notice:false,
    setPlayout(ms){this.history.push(ms);}, showSync(shown,stopped=false){this.notice=shown;this.stopped=stopped;}};
}
test('a newly attached wall uses one target and removes it on return to a single camera',()=>{
  const ui=wall(), list=[tile()];
  ui.alignLiveWall(list,1000);
  for(let i=1;i<9;i++){
    list.push(tile());
    ui.alignLiveWall(list,1000);
    assert.ok(list.every(p=>p.liveTarget===160));
  }
  for(const [i,p] of list.entries()){
    if(i%3===1)p.dead=true;
    if(i%3===2)p.media.isConnected=false;
    if(i&&i%3===0)p.base=15000;
  }
  ui.alignLiveWall(list,1200);
  assert.deepEqual(list[0].history,[0,160,0]);
  assert.deepEqual(list[1].history,[160]);
});
test('late relay, freeze and long receiver queue leave healthy peers alone',()=>{
  const ui=wall(), other=tile(), relay=tile(), slow=tile(), frozen=tile();
  const all=[other,relay,slow,frozen];
  relay.ice.source='recorder';
  slow.wallDelay=340;
  ui.alignLiveWall(all,1000);
  assert.deepEqual(all.map(p=>p.notice),[false,true,false,false]);
  assert.deepEqual(all.map(p=>p.liveTarget),[160,0,160,160]);
  other.frameAt=relay.frameAt=slow.frameAt=1599;
  ui.alignLiveWall(all,1600);
  assert.deepEqual(all.map(p=>p.notice),[false,true,true,true]);
  relay.ice.source='tap';
  frozen.frameAt=1699;
  slow.wallDelay=156;
  ui.alignLiveWall(all,1700);
  assert.ok(all.every(p=>!p.notice));
  assert.deepEqual(other.history,[160]);
  assert.deepEqual(relay.history,[0,160]);
});
test('rejected or unsupported receiver hints do not break playback',()=>{
  const ui=wall();
  const p={jitterBufferTarget:0,playoutDelayHint:0};
  ui.setRTCPlayout(p,160);
  assert.equal(p.jitterBufferTarget,160);
  assert.equal(p.playoutDelayHint,0);
  const legacy={set jitterBufferTarget(_){throw Error();},playoutDelayHint:0};
  ui.setRTCPlayout(legacy,160);
  assert.equal(legacy.playoutDelayHint,.16);
  ui.setRTCPlayout(legacy,0);
  assert.equal(legacy.playoutDelayHint,0);
  ui.setRTCPlayout(Object.freeze({}),160);
});
test('the wall reports a stopped image separately from a moving backup',()=>{
  const ui=wall(), good=tile(),fast=tile(),slow=tile();
  fast.liveIntervals=[51,47,54,49,52];fast.c={fps:20};
  slow.c={fps:1};
  const group=[good,fast,slow];
  const advance=stamp=>{good.frameAt=stamp;ui.alignLiveWall(group,stamp)};
  advance(1310);
  assert.equal(fast.notice,false);
  advance(1360);
  assert.equal(fast.stopped,true);
  fast.frameAt=1490;
  fast.wallDelay=470;
  advance(1500);
  assert.equal(fast.stopped,false);
  fast.wallDelay=150;
  fast.frameAt=1000;
  advance(1680);
  assert.equal(slow.notice,false);
  fast.livePictureAt=1660;
  advance(1750);
  assert.equal(fast.notice,true);
  assert.equal(fast.stopped,false);
  fast.frameAt=1780;
  advance(1800);
  assert.equal(fast.notice,false);
  fast.resumedAt=2600;
  advance(2680);
  assert.equal(fast.notice,false);
  assert.equal(slow.notice,false);
  advance(4200);
  assert.equal(slow.stopped,true);
  assert.equal(good.notice,false);
  ui.alignLiveWall([fast],4250);
  assert.equal(fast.stopped,true);
  fast.frameAt=4251;
  ui.alignLiveWall([fast],4255);
  assert.equal(fast.notice,false);
});
const wallBase=Date.UTC(2025,5,1);
function playlist(age,local=8,native=false){
  const p=tile();
  p.delivery='picture';
  p.video={currentTime:local,playbackRate:1,readyState:4,
           buffered:{length:1,start:()=>0,end:()=>local+1},
           getStartDate:()=>new Date(wallBase-age-local*1000)};
  if(!native)p.hls={playingDate:new Date(wallBase-age),config:{maxLiveSyncPlaybackRate:1.06}};
  return p;
}
test('independent HLS windows aim at the same scene, even after one writer restarts',()=>{
  const ui=wall(),a=playlist(1700,5),b=playlist(1700,95,true),c=playlist(1700,41),d=playlist(2200,1);
  ui.now=()=>wallBase;
  const all=[a,b,c,d];
  ui.alignLiveWall(all,1000);
  assert.deepEqual(all.map(p=>p.video.currentTime),[5,95,41,1.5]);
  assert.equal(d.notice,true);
  assert.equal(d.hls.config.maxLiveSyncPlaybackRate,1);
  ui.alignLiveWall(all,1200);
  assert.equal(d.video.currentTime,1.5,'do not repeat a seek before the next picture');
  d.hls.playingDate=new Date(wallBase-1700);
  ui.alignLiveWall(all,1400);
  assert.equal(d.notice,false);
  assert.equal(d.video.playbackRate,1);
  ui.alignLiveWall([d],1500);
  assert.equal(d.hls.config.maxLiveSyncPlaybackRate,1.06);
});
test('a faster playlist or one with no usable time is also identified',()=>{
  const ui=wall(),a=playlist(2000),b=playlist(2020),c=playlist(1100),d=playlist(8100);
  ui.now=()=>wallBase;
  d.hls.playingDate=new Date(NaN);
  const group=[a,b,c,d];
  ui.alignLiveWall(group,1000);
  assert.deepEqual(group.map(p=>p.notice),[false,false,true,true]);
  assert.equal(c.unverifiedTime,false);
  assert.equal(d.unverifiedTime,true);
  assert.equal(d.video.currentTime,8);
  c.hls.playingDate=new Date(wallBase-2010);
  d.hls.playingDate=new Date(wallBase-2020);
  ui.alignLiveWall(group,1200);
  assert.ok(group.every(p=>!p.notice&&!p.unverifiedTime));
});
test('ignore the former program date while a restarted stream rewinds its media clock',()=>{
  const ui=wall(),a=playlist(1600),b=playlist(1600),c=playlist(1600),x=playlist(1700,20);
  ui.now=()=>wallBase;
  const tiles=[a,b,c,x];
  ui.alignLiveWall(tiles,1000);
  x.video.currentTime=.064;
  x.hls.playingDate=new Date(wallBase-21900);
  ui.alignLiveWall(tiles,1200);
  assert.equal(x.notice,true);
  assert.equal(x.unverifiedTime,true);
  assert.equal(x.video.currentTime,.064);
  assert.equal(x.video.playbackRate,1);
  assert.ok(tiles.slice(0,3).every(p=>p.video.currentTime===8&&!p.notice));
  x.video.currentTime=.340;
  x.hls.playingDate=new Date(wallBase-21624);
  ui.alignLiveWall(tiles,1400);
  assert.equal(x.video.currentTime,.340);
  for(const p of tiles)p.frameAt=1800;
  x.hls.playingDate=new Date(wallBase-1590);
  ui.alignLiveWall(tiles,1800);
  assert.equal(x.notice,false);
  assert.equal(x.video.currentTime,.340);
});
test('a long playlist delay closes in steps inside one continuous interval',()=>{
  const ui=wall(),a=playlist(1000),b=playlist(1000),c=playlist(3000,8),d=playlist(3000,8);
  ui.now=()=>wallBase;
  d.video.buffered={length:2,start:i=>i?9:4,end:i=>i?11:8.24};
  const all=[a,b,playlist(1000),c,d];
  ui.alignLiveWall(all,1000);
  assert.equal(c.video.currentTime,8.72);
  assert.equal(c.video.playbackRate,1);
  assert.equal(d.video.currentTime,8,'a second range cannot bridge a hole');
  c.hls.playingDate=new Date(wallBase-2280);
  c.video.buffered={length:1,start:()=>8,end:()=>11};
  c.frameAt=2500;a.frameAt=b.frameAt=2500;
  ui.alignLiveWall([a,b,c],2500);
  assert.equal(c.video.currentTime,10);
});

test('ignore an invalid date, a stale image and a gap in the buffer',()=>{
  const ui=wall(),a=playlist(2000),b=playlist(2000),c=playlist(2300),d=playlist(2100),e=playlist(2900);
  ui.now=()=>wallBase;
  c.video.buffered={length:2,start:i=>i?8.6:4,end:i=>i?10:8.2};
  d.hls.playingDate=new Date(NaN);
  e.frameAt=399;
  const all=[a,b,c,d,e];
  ui.alignLiveWall(all,1000);
  assert.deepEqual(all.map(p=>p.video.currentTime),[8,8,8,8,8]);
  assert.deepEqual(all.map(p=>p.video.playbackRate),[1,1,1.05,1,1]);
  ui.alignLiveWall([c],1100);
  assert.equal(c.video.playbackRate,1);
});

