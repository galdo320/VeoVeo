'use strict';

const test=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const {webcrypto}=require('node:crypto');
const vm=require('node:vm');

const scripts=['core','views','live','realtime'].map(name=>new vm.Script(
  readFileSync(join(__dirname,'../web',name+'.js'),'utf8'),{filename:name+'.js'}));
function viewer(cameras,prefs=new Map()){
  const ctx=vm.createContext({
    document:{querySelector:()=>({addEventListener(){}})},window:{},location:{protocol:'http:'},
    crypto:webcrypto,URLSearchParams,navigator:{},paths:{},matchMedia:()=>({addEventListener(){}}),
    localStorage:{getItem:key=>prefs.get(key),setItem:(key,value)=>prefs.set(key,value)},cameras
  });
  scripts.forEach(script=>script.runInContext(ctx));
  vm.runInContext('state={cameras,health:{system:{cpu:90}}};',ctx);
  return ctx;
}
const channel=(id,width,height)=>({id,width,height,video_codec:'h264',fps:20});
const camera=id=>({
  id,name:'Entrance',live:{main:true,sub:true},width:2688,height:1520,
  streams:{
    main:channel('main',2688,1520),sub:channel('sub',640,360),
    profiles:[channel('p2',1280,720),channel('p1',1920,1080)]
  }
});

test('single, focus and grid follow the recording stream without writing a preference',()=>{
  const group=Array.from({length:9},(_,i)=>camera('cam'+i));
  const prefs=new Map();
  for(const count of [1,4,9]){
    const ctx=viewer(group.slice(0,count),prefs);
    ctx.navigator.connection={saveData:true};
    for(const mode of ['grid','focus','single']){
      vm.runInContext("ui.mode='"+mode+"'",ctx);
      for(const c of ctx.cameras){
        assert.equal(ctx.chooseLive(c,false),'main');
        assert.equal(ctx.chooseLive(c,true),'main');
        assert.match(ctx.qualityControl(c),/value="main" selected>1520p · Main · Recording/);
      }
    }
  }
  assert.equal(prefs.size,0);
});

test('the menu lists native streams only, in descending order and with unambiguous labels',()=>{
  const c=camera('door'),ctx=viewer([c]);
  const menu=ctx.qualityControl(c);
  assert.equal((menu.match(/<option /g)||[]).length,6);
  assert.match(menu,/1520p · Main · Recording.*1080p.*720p.*360p · Secondary/s);
  assert.doesNotMatch(menu,/4K|8K/);
  c.streams.profiles.push({...channel('p3',1920,1080),name:'<east>',video_codec:'hevc'});
  assert.match(ctx.qualityControl(c),/1080p · &lt;east&gt; · HEVC/);
  assert.equal(ctx.liveProfiles(c).length,5);
  vm.runInContext("lang='es'",ctx);
  assert.match(ctx.qualityControl(c),/Calidad en vivo.*1520p · Principal · Grabación.*360p · Secundario/s);
});

test('Maximum uses actual pixel count even when recording is 1520p and taller streams exist',()=>{
  const c=camera('door'),prefs=new Map(),ctx=viewer([c],prefs);
  c.streams.profiles.push(channel('p7',3840,2160),channel('p11',7680,4320),channel('p10',1280,4800));
  const before=JSON.stringify(c);
  assert.equal(ctx.chooseLive(c,false),'main');
  prefs.set('veoveo.quality.door','max');
  assert.equal(ctx.chooseLive(c,false),'p11');
  assert.match(ctx.qualityControl(c),/Maximum · 8K \(4320p\).*4K \(2160p\).*1520p/s);
  prefs.set('veoveo.quality.door','p7');
  assert.equal(ctx.chooseLive(c,true),'p7');
  assert.equal(JSON.stringify(c),before);
});

test('secondary and on-demand channels identify video-only playback before switching',()=>{
  const c=camera('audio'),ctx=viewer([c]);
  c.audio=true;
  const menu=ctx.qualityControl(c);
  assert.match(menu,/360p · Secondary · Video only/);
  assert.match(menu,/1080p · Profile 2 · Video only/);
  assert.doesNotMatch(menu,/Recording · Video only|Maximum · 1520p · Video only/);
  c.streams.profiles.push(channel('p3',3840,2160));
  assert.match(ctx.qualityControl(c),/Maximum · 4K \(2160p\) · Video only/);
});

test('explicit preferences are per camera and survive reload, playback and a missing profile',()=>{
  const c=camera('one'),other=camera('two'),group=[c,other];
  const prefs=new Map([['veoveo.quality.one','p1'],['veoveo.quality.two','auto']]);
  const ctx=viewer(group,prefs);
  assert.equal(ctx.chooseLive(c,false),'p1');
  assert.equal(ctx.chooseLive(other,false),'sub');
  vm.runInContext('ui.seek=1',ctx);
  assert.doesNotMatch(ctx.qualityControl(c),/<select/);
  vm.runInContext('ui.seek=null',ctx);
  assert.match(ctx.qualityControl(c),/value="p1" selected>1080p/);
  const profile=c.streams.profiles.pop();
  assert.equal(ctx.chooseLive(c,false),'main');
  c.streams.profiles.push(profile);
  assert.equal(viewer(group,prefs).chooseLive(c,true),'p1');
});

// Run the live tile's actual retry and remount logic without media or a network.
function liveTile(hidden){
  const c={...camera('gate'),audio:true,audio_codec:'aac',recording:true};
  const ctx=viewer([c]),offers=[];
  // Advance the real start queue separately from watchdog and media timers.
  let now=1000;
  const pending=new Map();
  function advance(ms=0){
    const until=now+ms;
    while(pending.size){
      const [fn,at]=[...pending].sort((a,b)=>a[1]-b[1])[0];
      if(at>until)break;
      pending.delete(fn);
      now=at;
      fn();
    }
    now=until;
  }
  Object.assign(ctx,{
    performance:{now:()=>now},RTCPeerConnection:class {},
    clearInterval(){},setInterval(){},clearTimeout:id=>pending.delete(id),
    setTimeout(fn,delay){pending.set(fn,now+delay);return fn;},
    openPeer(p,play,fail){p.ice={source:'tap'};offers.push({p,fail});}
  });
  const element=()=>({append(){},addEventListener(){},removeAttribute(){},load(){}});
  Object.assign(ctx.document,{hidden,createElement:element});
  const tile={dataset:{},querySelector:s=>s==='.viewQuality'?{}:null};
  const media={...element(),isConnected:true,parentNode:tile,querySelector:()=>null,replaceChildren(){}};
  vm.runInContext("ui.sound='gate';state.webrtc=true",ctx);
  ctx.mountVideo(media,c,'main');
  advance();
  return {ctx,offers,advance,get player(){return vm.runInContext('players[0]',ctx);}};
}

test('a hidden tile waits for visibility and restores a suspended peer with audio only once',()=>{
  const view=liveTile(true);
  const {ctx,offers}=view;
  view.player.resumeLive();
  assert.equal(offers.length,0);
  ctx.document.hidden=false;
  view.player.resumeLive();
  view.advance();
  assert.equal(offers.length,1);
  ctx.document.hidden=true;
  offers[0].fail('WebRTC session ended');
  view.player.resumeLive();
  assert.equal(offers.length,1);
  assert.equal(vm.runInContext('rtcBackoff.size+rtcFailures.size',ctx),0);
  ctx.document.hidden=false;
  view.player.resumeLive();
  view.player.resumeLive();
  view.advance(1500);
  assert.equal(offers.length,2);
  assert.equal(view.player.video.muted,false);
  assert.equal(view.player.quality,'main');
  assert.equal(view.player.recovery.recorderOnce,undefined);
});

test('a lease lost during sleep rejoins WebRTC before any HLS fallback',()=>{
  const view=liveTile(false);
  const old=view.player;
  old.leaseExpired=()=>true;
  view.player.resumeLive();
  assert.equal(old.dead,true);
  view.advance(1500);
  assert.equal(view.offers.length,2);
  assert.equal(view.player.delivery,'rtc');
  assert.equal(view.player.video.muted,false);
});

test('a real failure of the shared feed requests the recorder exactly once',async()=>{
  const view=liveTile(false);
  view.offers[0].fail('Video stalled');
  await new Promise(resolve=>setImmediate(resolve));
  view.advance(1500);
  assert.equal(view.offers.length,2);
  assert.equal(view.player.recovery.recorderOnce,true);
  assert.equal(view.player.video.muted,false);
  assert.equal(view.ctx.retryFromRecorder(view.player),false);
});

test('the first four offers start within a quarter second even if no camera answers',()=>{
  const {ctx,advance,player}=liveTile(false);
  const starts=[],slots=Array.from({length:6},()=>({}));
  slots.forEach((item,i)=>ctx.queueRTC(item,()=>{
    starts.push([i,ctx.performance.now()]);
  }));
  slots[1].video={removeAttribute(){},load(){}};
  ctx.disposePlayer(slots[1]);
  advance(250);
  assert.deepEqual(starts,[[0,1080],[2,1160],[3,1240]]);
  advance(3749);
  assert.equal(starts.length,3);
  advance(1);
  assert.deepEqual(starts[3],[4,5000]);
  // A late first frame after the slot expired cannot free a second slot.
  player.releaseStart();
  advance(79);
  assert.equal(starts.length,4);
  advance(1);
  assert.deepEqual(starts[4],[5,5080]);
  advance(4000);
  assert.equal(vm.runInContext('rtcStarting+rtcQueue.size',ctx),0);
});

test('freeing a startup slot admits only one waiting camera before the timeout',()=>{
  const {ctx,advance,player}=liveTile(false);
  const starts=[];
  for(let i=0;i<5;i++)ctx.queueRTC({},()=>starts.push(i));
  advance(400);
  player.releaseStart();
  player.releaseStart();
  advance(500);
  assert.deepEqual(starts,[0,1,2,3]);
  assert.equal(vm.runInContext('rtcStarting',ctx),4);
  assert.equal(vm.runInContext('rtcQueue.size',ctx),1);
});

test('network return probes automatic HLS immediately and leaves manual HLS and healthy peers alone',()=>{
  const {ctx,player}=liveTile(false);
  let probes=0;
  ctx.probeRTC=()=>{probes++;};
  player.ready=true;
  player.resumeLive(true);
  assert.equal(probes,0);
  player.delivery='main';
  ctx.deferRTC(player);
  player.resumeLive();
  assert.equal(probes,0);
  player.resumeLive(true);
  assert.equal(probes,1);
  assert.equal(player.recovery.rtcTries,0);
  vm.runInContext("pref('transport','hls')",ctx);
  player.resumeLive(true);
  assert.equal(probes,1);
});

test('only automatically managed main feeds retry with bounded intervals',()=>{
  const {ctx,player}=liveTile(false);
  for(const delay of [1200,2400,6000,18000,60000,60000]){
    ctx.deferRTC(player);
    assert.equal(ctx.wantsRTC(player),false);
    assert.equal(vm.runInContext('rtcBackoff.get("gate")-performance.now()',ctx),delay);
  }
  vm.runInContext('rtcBackoff.clear()',ctx);
  assert.equal(ctx.wantsRTC(player),true);
  assert.equal(ctx.wantsRTC({...player,base:1}),false);
  assert.equal(ctx.wantsRTC({...player,quality:'sub'}),false);
  vm.runInContext("pref('transport','hls')",ctx);
  assert.equal(ctx.wantsRTC(player),false);
});
