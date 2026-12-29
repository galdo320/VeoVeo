'use strict';

const test=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const {webcrypto}=require('node:crypto');
const vm=require('node:vm');

const scripts=['core','views','live','realtime','monitor'].map(name=>new vm.Script(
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
test('a presentation racing the timer keeps recovery armed only after four fast frames',()=>{
  const ctx=viewer([]);
  function trace(gaps){
    const p={frameAt:100};
    return gaps.map(gap=>{
      const at=p.frameAt+gap;
      const result=ctx.steadyLiveFrames(p,at);
      p.frameAt=at;
      return result;
    });
  }
  // Two measured callback sequences. The earlier timer can still be
  // pending when the browser presents the last pictures in a burst.
  for(const [wait,last] of [[225,47],[283,33],[449,50]]){
    assert.deepEqual(trace([51,50,49,50,wait,last]),[false,false,false,true,true,true]);
    assert.deepEqual(trace([51,50,49,wait,last]),[false,false,false,false,false]);
  }
  for(const gaps of [[50,50,50,50,450,50],[50,50,50,50,226,32,245,56],
      [166,166,166,166,250,34],[100,100,100,100,0,42],[50,50,50,50,-1,50]]){
    assert.equal(trace(gaps).at(-1),false);
  }
});
test('one late presentation does not disarm recovery on a steady live feed',()=>{
  const ctx=viewer([]);
  const p={frameAt:100};
  function next(ms){
    const stamp=p.frameAt+ms;
    const armed=ctx.steadyLiveFrames(p,stamp);
    p.frameAt=stamp;
    return armed;
  }
  assert.deepEqual([50,50,50,50,134,50,33].map(next),[false,false,false,true,true,true,true]);
  assert.equal(next(160),false);
  assert.equal(next(225),false);
  assert.deepEqual([50,50,50,50].map(next),[false,false,false,true]);
  assert.deepEqual([2000,50,50,50,50].map(next),[false,false,false,false,true]);
  for(const delay of [0,-1,3000,...Array(12).fill(166),...Array(12).fill(250)])
    assert.equal(next(delay),false);
  assert.deepEqual([52,134,51,50,49].map(next),[false,false,false,false,true]);
});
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
function liveTile(hidden,frameCallbacks=true){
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
      now=Math.max(now,at);
      fn();
    }
    now=until;
  }
  Object.assign(ctx,{
    performance:{now:()=>now},RTCPeerConnection:class {},
    clearInterval(){},setInterval:fn=>fn,clearTimeout:id=>pending.delete(id),
    setTimeout(fn,delay){pending.set(fn,now+delay);return fn;},
    openPeer(p,play,fail){p.ice={state:'connected',source:p.recovery.recorderOnce?'recorder':'tap'};offers.push({p,play,fail});}
  });
  const element=()=>({append(){},addEventListener(){},removeAttribute(){},load(){},remove(){},canPlayType:()=>'maybe',
    style:{removeProperty(){}},setAttribute(){},play:()=>Promise.resolve(),
    requestVideoFrameCallback:frameCallbacks?function(fn){this.show=fn;return 1;}:undefined,
    buffered:{length:0},seekable:{length:0}});
  Object.assign(ctx.document,{hidden,createElement:element});
  const tile={dataset:{},classList:{contains:()=>false},
    querySelector:s=>s==='.viewQuality'?{replaceChildren(){}}:s==='.rec'?{}:null};
  const media={...element(),isConnected:true,parentNode:tile,querySelector:()=>null,replaceChildren(){}};
  vm.runInContext("ui.sound='gate';state.webrtc=true;state.settings={allow_fallback:true}",ctx);
  ctx.mountVideo(media,c,'main');
  advance();
  return {ctx,offers,advance,block(ms){now+=ms;},get player(){return vm.runInContext('players[0]',ctx);},
    frame(index){
      const v=this.player.video;
      Object.assign(v,{videoHeight:1520,videoWidth:2688,readyState:4,paused:false,currentTime:0});
      v.show(now,{mediaTime:0,presentedFrames:index});
    }};
}

test('the first current live picture clears a stall without changing another tile or masking a slow source',()=>{
  for(const mode of ['caught up','queue','relay','still','other late','single']){
    const view=liveTile(false),p=view.player,ctx=view.ctx;
    p.recoverPicture=()=>{};
    const notices=[];
    p.showSync=(shown,stopped=false)=>notices.push([shown,stopped]);
    p.wallDelay=150;
    const peer={base:null,delivery:'rtc',ready:true,media:{isConnected:true},ice:{source:'tap'},
      frameAt:1000,wallDelay:150,showSync(){this.rendered=(this.rendered||0)+1;}};
    if(mode!=='single')vm.runInContext('players',ctx).push(peer);
    view.frame(1);
    view.advance(662);
    if(mode!=='other late')peer.frameAt=1662;
    const tick=()=>vm.runInContext('alignLiveWall(players,performance.now())',ctx);
    tick();
    assert.deepEqual(notices,[[true,true]],mode);
    // A repeated callback, even with live sound, is not a new picture.
    view.frame(1);
    assert.equal(notices.length,1);
    if(mode==='queue')p.recentBufferMs=555;
    if(mode==='relay')p.ice.source='recorder';
    if(mode==='still')p.livePictureAt=1630;
    view.advance(25);
    view.frame(2);
    if(mode==='still'){
      assert.equal(notices.length,1);
      p.livePictureAt=null;
      view.advance(50);
      view.frame(3);
    }
    assert.deepEqual(notices.at(-1),[mode==='queue'||mode==='relay',false],mode);
    assert.equal(peer.rendered,mode==='single'?undefined:1);
    assert.equal(view.offers.length,1);
    view.advance(50);
    view.frame(4);
    assert.equal(notices.length,2,'healthy frames must not turn into extra wall polls');
  }
});

test('late timers yield to queued video without losing the next real interruption',()=>{
  for(const order of ['timer','video','frozen','hidden','paused','disposed','resumed','expired']){
    const view=liveTile(false);
    const p=view.player,calls=[];
    p.recoverPicture=()=>calls.push(view.ctx.performance.now());
    for(let i=1;i<=7;i++){
      view.advance(50);
      view.frame(i);
    }
    const before=view.ctx.performance.now();
    // A main-thread task spans the timer. Either the timer or a queued
    // frame can run first when the browser resumes.
    view.block(order==='expired'?900:480);
    if(order==='video')view.frame(8);
    view.advance();
    assert.deepEqual(calls,[],order);
    if(order==='timer')view.frame(8);
    if(order==='resumed')p.resumedAt=before+450;
    if(order==='hidden')view.ctx.document.hidden=true;
    if(order==='paused')p.video.paused=true;
    if(order==='disposed')p.dead=true;
    if(order==='video'||order==='timer'){
      for(let i=9;i<12;i++){
        view.advance(45);
        view.frame(i);
      }
      const last=view.ctx.performance.now();
      view.advance(224);
      assert.deepEqual(calls,[]);
      view.advance(1);
      assert.deepEqual(calls,[last+225],order);
    }else{
      view.advance(49);
      assert.deepEqual(calls,[]);
      view.advance(1);
      assert.deepEqual(calls,order==='frozen'?[before+530]:[],order);
    }
    assert.equal(view.offers.length,1);
  }
});

test('a delayed short timer tolerates only one gap in established fast video',()=>{
  const ctx=viewer([]);
  for(const delay of [450,500,790,849,850,1000]){
    const p={frameAt:500,liveIntervals:[50,50,50,50]};
    assert.equal(ctx.steadyLiveFrames(p,500+delay,true),delay<850);
    p.frameAt=500+delay;
    assert.equal(ctx.steadyLiveFrames(p,p.frameAt+450,true),false);
  }
  const low={frameAt:500,liveIntervals:[170,170,170,170]};
  assert.equal(ctx.steadyLiveFrames(low,980,true),false);
});

// Reproduce a shared 316 ms presentation stall, then a second interruption
// while the first request's rate limit is still in force.
function consecutiveStalls(lastFrame=6179){
  const view=liveTile(false);
  const calls=[],p=view.player;
  p.recoverPicture=()=>calls.push(view.ctx.performance.now());
  let index=0;
  function show(at){
    view.advance(at-view.ctx.performance.now());
    view.frame(++index);
  }
  for(let at=4495;at<=4745;at+=50)show(at);
  show(5061);
  for(let at=5111;at<lastFrame;at+=50)show(at);
  show(lastFrame);
  assert.deepEqual(calls,[4970]);
  return {view,p,calls,show};
}

test('a real live stall at the end of the recovery cooldown gets its own deadline',()=>{
  for(const last of [5279,5800,6179,6215,6500]){
    const {view,p,calls}=consecutiveStalls(last);
    const due=Math.max(4970+1450,last+225);
    view.advance(due-last-1);
    assert.deepEqual(calls,[4970]);
    view.advance(1);
    assert.deepEqual(calls,[4970,due]);
    view.advance(1500);
    assert.equal(calls.length,2);
    assert.equal(view.player,p);
    assert.equal(view.offers.length,1);
  }
});

test('a live recovery deferred by the cooldown still requires a visible stalled player',()=>{
  for(const cause of ['moving','hidden','paused','resumed','disconnected','disposed','queued']){
    const {view,p,calls,show}=consecutiveStalls();
    if(cause==='moving')show(6300);
    if(cause==='hidden')view.ctx.document.hidden=true;
    if(cause==='paused')p.video.paused=true;
    if(cause==='resumed')p.resumedAt=6300;
    if(cause==='disconnected')p.ice.state='disconnected';
    if(cause==='disposed')p.dead=true;
    if(cause==='queued')p.queued=true;
    view.advance(6420-view.ctx.performance.now());
    assert.deepEqual(calls,[4970],cause);
  }
});

test('a recorded stall can outlast a picture cooldown while the audio clock keeps moving',()=>{
  for(const state of ['moving','stalled','paused','seek','rate','done','slow','frozenClock']){
    const view=liveTile(false),calls=[];
    const {ctx}=view;
    const video={currentTime:4,paused:false,requestVideoFrameCallback(fn){this.show=fn;return 1;}};
    const p={video,ready:true,c:{id:'gate'},base:0,segmentStart:0,end:60000,nextPicture:1450};
    ctx.reviewScale=v=>v.reviewScale||1;
    ctx.reviewSeconds=v=>v.currentTime*ctx.reviewScale(v);
    ctx.recoverPicture=(player,path)=>calls.push([ctx.performance.now(),path]);
    vm.runInContext('ui.seek=4000;ui.speed=1;ui.playing=true;',ctx);
    if(state==='slow')vm.runInContext('ui.speed=.5;',ctx);
    ctx.watchRecording(p,()=>assert.fail('unexpected restart'));
    video.show(1000,{mediaTime:4});
    view.advance(449);
    assert.equal(calls.length,0);
    if(state==='moving')video.show(1449,{mediaTime:4.3});
    if(state==='paused')video.paused=true;
    if(state==='seek')video.seeking=true;
    if(state==='rate')vm.runInContext('ui.speed=2;',ctx);
    if(state==='done')p.dead=true;
    if(state!=='frozenClock')video.currentTime+=state==='slow'?.225:.45;
    view.advance(1);
    const at=state==='slow'?4225:4450;
    if(state==='stalled'||state==='slow'){
      assert.equal(calls.length,1,state);
      assert.equal(calls[0][0],1450);
      assert.equal(new URLSearchParams(calls[0][1].split('?')[1]).get('at'),String(at));
    }else assert.equal(calls.length,0,state);
  }
});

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

test('a failed recorder attempt does not pin later WebRTC offers to a stale playlist',async()=>{
  const view=liveTile(false);
  view.offers[0].fail('Video stalled');
  await flushRetry(view);
  assert.equal(view.player.ice.source,'recorder');
  view.offers[1].fail('Recorder unavailable');
  assert.equal(view.player.engine,'Native HLS');
  const hls=view.player;
  view.advance(1199);
  hls.watch();
  view.advance();
  assert.equal(view.offers.length,2);
  view.advance(1);
  hls.watch();
  view.advance();
  // Native HLS can spend 10 s fetching the first segment on Safari.
  // Reopen WebRTC as soon as its own cooldown expires, even then.
  const candidate=view.offers[2];
  assert.equal(candidate.p.ice.source,'tap');
  assert.equal(view.player,hls);
  assert.equal(hls.ready,false);
  assert.equal(candidate.p.video.muted,true);
  hls.watch();
  view.advance();
  assert.equal(view.offers.length,3);
  const video=candidate.p.video;
  let cancelled=0;
  video.cancelVideoFrameCallback=()=>{cancelled++;};
  candidate.play();
  const late=video.show;
  candidate.fail('Unavailable');
  assert.equal(cancelled,1);
  late(view.ctx.performance.now(),{mediaTime:0,presentedFrames:1});
  assert.equal(video.show,late);
  assert.equal(view.player,hls);
  assert.equal(view.ctx.wantsRTC(hls),false);
  assert.equal(view.player.video.muted,false);
});

async function flushRetry(view){
  await new Promise(resolve=>setImmediate(resolve));
  view.advance(80);
}

test('live badges reserve the red dot for active recording and track a writer restart',()=>{
  const c={...camera('gate'),status:'online',recording_enabled:true,recording:true};
  const ctx=viewer([c]);
  assert.match(ctx.liveBadge(c),/^<i class="dot red"><\/i>REC.*1520p/);
  c.recording=false;
  assert.match(ctx.liveBadge(c),/^<i class="dot attention"><\/i>.*Recording interrupted/);
  c.recording=true;
  assert.match(ctx.liveBadge(c),/^<i class="dot red"><\/i>REC/);
  c.recording=c.recording_enabled=false;
  assert.match(ctx.liveBadge(c),/^<i class="dot green"><\/i>LIVE$/);
  c.enabled=false;
  assert.equal(ctx.liveBadge(c),'');
});

test('a new recording session bypasses the WebRTC cooldown once without dropping a working peer',async()=>{
  const view=liveTile(false),ctx=view.ctx;
  const start=ms=>{
    ctx.cameras[0]={...ctx.cameras[0],diagnostics:{started_ms:ms}};
    ctx.refreshFeeds();
    view.advance(80);
  };
  start(100);
  view.offers[0].fail('Video stalled');
  await flushRetry(view);
  view.offers[1].fail('Recorder unavailable');
  const hls=view.player;
  for(let n=0;n<5;n++)ctx.deferRTC(hls);
  start(100);
  assert.equal(view.player,hls);
  start(200);
  assert.equal(view.player.delivery,'rtc');
  assert.equal(view.player.video.muted,false);
  assert.equal(view.player.ice.source,'tap');
  view.frame(1);
  start(300);
  assert.equal(view.offers.length,3);
  assert.equal(view.player,view.offers[2].p);
});

test('one lost keyframe keeps a connected peer through the next IDR, including jitter',()=>{
  for(const state of ['connected','completed']){
    const view=liveTile(false);
    const p=view.player;
    let checks=0;
    p.ice.state=state;
    p.ice.video={freezeCount:1,framesDropped:2};
    p.checkStall=()=>{checks++;p.decoderIdleAt=view.ctx.performance.now();};
    view.frame(1);
    for(const delay of [1000,600,500]){
      view.advance(delay);
      p.watch();
      assert.equal(p.error,undefined);
    }
    view.advance(100);
    view.frame(2);
    view.advance(500);
    p.watch();
    assert.equal(checks,1);
    assert.equal(view.offers.length,1);
    assert.equal(view.player,p);
    assert.equal(p.ice.video.freezeCount,1);
    assert.equal(p.ice.video.framesDropped,2);
    assert.equal(p.quality,'main');
    assert.equal(p.video.muted,false);
    assert.equal(vm.runInContext('rtcFailures.size+rtcBackoff.size',view.ctx),0);
  }
});

// Two stats samples taken after the last picture show RTP arriving without
// decoded frames. Leave the candidate muted until it proves both tracks.
function stalledTap(view){
  const p=view.player;
  let baseline;
  p.checkStall=()=>{baseline=p.decoderIdleAt=view.ctx.performance.now();};
  p.sampleRTC=()=>{p.undecodedSince=baseline;};
  view.frame(1);
  for(const delay of [1000,500,250]){
    view.advance(delay);
    p.watch();
  }
  view.advance();
  const candidate=view.offers[1];
  assert.equal(view.player,p);
  assert.equal(candidate.p.tapOnly,true);
  assert.equal(candidate.p.video.muted,true);
  assert.equal(p.video.muted,false);
  return candidate;
}

test('a late keyframe keeps the original shared viewer and its sound, even after the old timeout',()=>{
  for(const state of ['connected','completed']){
    const view=liveTile(false),p=view.player;
    p.ice.state=state;
    const candidate=stalledTap(view);
    let released=0;
    candidate.p.closePeer=()=>released++;
    candidate.play();
    const late=candidate.p.video.show;
    for(let i=0;i<5;i++){
      view.advance(250);
      p.watch();
      assert.equal(p.error,undefined);
    }
    view.frame(2);
    assert.equal(released,1);
    assert.equal(p.cancelProbe,null);
    late(view.ctx.performance.now(),{mediaTime:0,presentedFrames:1});
    view.advance(500);
    p.watch();
    assert.equal(view.offers.length,2);
    assert.equal(view.player,p);
    assert.equal(p.quality,'main');
    assert.equal(p.video.muted,false);
    assert.equal(vm.runInContext('rtcFailures.size+rtcBackoff.size',view.ctx),0);
  }
});

test('a new decoder can take over the shared feed only after presenting frames with live audio',()=>{
  const view=liveTile(false),original=view.player;
  const candidate=stalledTap(view),video=candidate.p.video;
  const audio={muted:true,readyState:'live'};
  Object.assign(video,{paused:false,readyState:4,videoWidth:2688,videoHeight:1520,currentTime:0,
    srcObject:{getAudioTracks:()=>[audio]}});
  let poll;
  view.ctx.setInterval=(fn,ms)=>{if(ms===200)poll=fn;return fn;};
  candidate.play();
  audio.muted=false;
  for(const t of [1,2,3]){video.currentTime=t;poll();}
  assert.equal(view.player,original);
  audio.muted=true;
  const show=index=>{
    view.advance(100);
    video.show(view.ctx.performance.now(),{mediaTime:0,presentedFrames:index});
  };
  show(1);show(2);
  audio.muted=false;
  show(3);
  assert.equal(view.player,original);
  show(4);
  assert.equal(original.dead,true);
  assert.equal(view.player,candidate.p);
  assert.equal(view.player.ice.source,'tap');
  assert.equal(view.player.video.muted,false);
  show(5);
  assert.equal(view.player.rtcRecoveryMs,2250);
  assert.equal(view.offers.length,2);
});


test('recheck the visible group before a latency probe replaces its original receiver',()=>{
  for(const reason of ['converged','isolated','persistent','stalled','missing sound']){
    const view=liveTile(false),p=view.player;
    view.frame(1);
    const players=vm.runInContext('players',view.ctx);
    const update=(tile,ms)=>{
      const now=view.ctx.performance.now();
      Object.assign(tile,{ready:true,delivery:'rtc',base:null,wallDelay:ms,
        slowWindows:ms>=500?3:0,recentBufferMs:ms,bufferWindow:{stamp:now},frameAt:now});
    };
    for(const ms of [567,638,487]){
      const peer={ice:{source:'tap'},media:{isConnected:true}};
      update(peer,ms);
      players.push(peer);
    }
    update(p,639);
    if(reason==='persistent')p.sharedRiseAt=view.ctx.performance.now()-4500;
    let adopted,closed=0;
    view.ctx.tryFresherRTC(p,view.ctx.performance.now(),next=>{adopted=next;},players);
    view.advance(100);
    const offer=view.offers[1];
    assert.ok(offer.p.tapOnly);
    Object.assign(offer.p.video,{paused:false,readyState:4,videoWidth:2688,videoHeight:1520,
        srcObject:{getAudioTracks:()=>[{muted:false,readyState:'live'}]}});
    offer.p.closePeer=()=>closed++;
    offer.play();
    for(let i=0;i<2;i++){
      view.advance(2000);
      view.frame(2+i);
      const now=view.ctx.performance.now();
      Object.assign(offer.p,{audioAdvancedAt:now,recentBufferMs:144});
      [595,540,615,520].forEach((ms,j)=>update(players[j],ms));
      if(reason==='isolated')update(players[3],184);
      if(reason==='stalled')players[3].frameAt=now-800;
      if(reason==='missing sound')players[3].audioProblem=true;
      offer.p.video.show(now,{mediaTime:0,presentedFrames:i+1});
    }
    if(reason==='converged'){
      assert.equal(closed,1);
      assert.equal(adopted,undefined);
      assert.equal(p.cancelProbe,null);
      assert.equal(p.recovery.bufferSwitches,undefined);
      assert.equal(p.video.muted,false);
      assert.equal(p.recovery.bufferRetryAt,view.ctx.performance.now()+2000);
      assert.equal(vm.runInContext('checkingLatency',view.ctx),null);
    }else{
      assert.equal(closed,0,reason);
      assert.equal(adopted,offer.p,reason);
      assert.equal(p.recovery.bufferSwitches,1);
    }
  }
});

function audioProbe(){
  const view=liveTile(false),p=view.player;
  view.frame(1);
  p.audioProblem='Audio stalled';
  p.watch();
  view.advance(100);
  const candidate=view.offers[1];
  assert.ok(candidate?.p.tapOnly);
  assert.equal(candidate.p.video.muted,true);
  assert.equal(p.video.muted,false);
  Object.assign(candidate.p.video,{paused:false,readyState:4,videoWidth:2688,videoHeight:1520,currentTime:0,
    srcObject:{getAudioTracks:()=>[{muted:false,readyState:'live'}]}});
  candidate.play();
  const show=index=>{
    view.advance(100);
    view.frame(1+index);
    candidate.p.video.show(view.ctx.performance.now(),{mediaTime:0,presentedFrames:index});
  };
  return {view,p,candidate,show};
}

test('repair a stalled audio receiver only with fresh packets, full resolution and moving video',()=>{
  const {view,p,candidate,show}=audioProbe();
  show(1);show(2);
  assert.equal(view.player,p);
  candidate.p.audioAdvancedAt=view.ctx.performance.now();
  candidate.p.video.videoHeight=360;
  show(3);show(4);
  candidate.p.video.videoHeight=1520;
  show(5);
  assert.equal(view.player,p);
  show(6);
  assert.equal(view.player,candidate.p);
  assert.equal(view.player.video.muted,false);
  assert.equal(p.dead,true);
  assert.equal(view.player.audioProblem,undefined);
  assert.equal(view.player.recovery.audioSwitches,1);
  assert.equal(vm.runInContext('rtcFailures.size+rtcBackoff.size',view.ctx),0);
});

test('a failed audio handoff never interrupts a good picture or floods the recorder',()=>{
  for(const reason of ['resume','offline','hidden','deadline','picture']){
    const {view,p,candidate,show}=audioProbe();
    let released=0;
    candidate.p.closePeer=()=>released++;
    show(1);
    if(reason==='resume'){p.audioProblem=null;show(2);}
    if(reason==='offline')candidate.fail('No live publisher');
    if(reason==='hidden'){view.ctx.document.hidden=true;show(2);view.ctx.document.hidden=false;}
    if(reason==='picture'){view.advance(850);p.watch();view.frame(3);}
    if(reason==='deadline'){
      for(let i=0;i<50;i++){view.advance(200);view.frame(3+i);p.watch();}
    }
    assert.equal(released,1,reason);
    assert.equal(view.player,p);
    assert.equal(p.error,undefined);
    assert.equal(p.video.muted,false);
    p.watch();view.advance();
    assert.equal(view.offers.length,2);
    assert.equal(vm.runInContext('rtcFailures.size+rtcBackoff.size',view.ctx),0);
  }
});

test('a fresh probe keeps only its own cadence across a live handoff',()=>{
  for(const mode of ['stall','burst','atHandoff','low','early','duplicate','stale','hidden','relay','playing']){
    const view=liveTile(false),original=view.player;
    const offer=stalledTap(view),p=offer.p,video=p.video;
    const audio={muted:true,readyState:'live'};
    Object.assign(video,{paused:false,readyState:4,videoWidth:2688,videoHeight:1520,currentTime:0,
      srcObject:{getAudioTracks:()=>[audio]}});
    let count=0;
    p.recoverPicture=()=>{count++;};
    if(mode==='relay')p.ice.source='recorder';
    offer.play();
    let index=0;
    const show=gap=>{
      view.advance(gap);
      if(!index||mode!=='duplicate'||!audio.muted)index++;
      video.show(view.ctx.performance.now(),{mediaTime:0,presentedFrames:index});
    };
    // Only a handful of callbacks may separate a faster decoder taking
    // over and a damaged keyframe. The old player had already stalled.
    const gap=mode==='low'?170:50;
    if(mode!=='early')for(let i=0;i<6;i++)show(gap);
    assert.equal(view.player,original);
    assert.equal(p.frameAt,undefined);
    assert.equal(count,0);
    audio.muted=false;
    show(gap);
    show(gap);
    assert.equal(view.player,p);
    assert.equal(video.muted,false);
    assert.equal(p.frameAt,undefined);
    assert.equal(p.ready,false);
    if(mode==='hidden')view.ctx.document.hidden=true;
    if(mode==='stale')view.advance(460);
    if(mode!=='atHandoff')show(gap);
    if(mode==='burst'){show(269);show(51);}
    if(mode==='playing')for(let i=0;i<6;i++)show(gap);
    if(mode==='stale')assert.ok(count<=1);
    else if(mode!=='burst')assert.equal(count,0);
    if(mode==='playing')view.ctx.disposePlayer(p);
    const before=count;
    view.advance(224);
    assert.equal(count,before,mode);
    view.advance(1);
    if(['stall','atHandoff','burst'].includes(mode))assert.equal(count,1,mode);
    else assert.equal(count,mode==='stale'?before:0,mode);
    assert.equal(view.offers.length,2);
  }
});

test('continued packets cannot indefinitely postpone recorder recovery or force video-only quality',async()=>{
  const view=liveTile(false),p=view.player;
  vm.runInContext("pref('quality.gate','auto')",view.ctx);
  const candidate=stalledTap(view);
  let released=0;
  candidate.p.closePeer=()=>released++;
  for(let i=0;i<7;i++){
    view.advance(250);
    p.undecodedSince=view.ctx.performance.now()-250;
    p.watch();
    assert.equal(view.player,p);
    assert.equal(p.error,undefined);
  }
  view.advance(250);
  p.watch();
  await flushRetry(view);
  assert.equal(released,1);
  assert.equal(view.offers.length,3);
  assert.equal(view.player.ice.source,'recorder');
  assert.equal(view.player.quality,'main');
  assert.equal(view.player.video.muted,false);
});

test('two damaged keyframes keep the original tap only with fresh video traffic and a fixed deadline',async()=>{
  for(const recovers of [true,false]){
    const view=liveTile(false),p=view.player;
    const candidate=stalledTap(view);
    let closes=0,checks=0;
    candidate.p.closePeer=()=>closes++;
    p.sampleRTC=()=>{
      checks++;
      p.undecodedSince=view.ctx.performance.now()-1000;
      p.undecodedThrough=view.ctx.performance.now();
    };
    for(let i=0;i<12;i++){
      view.advance(250);
      p.watch();
      assert.equal(p.error,undefined);
      if(recovers&&i===9)view.frame(2);
    }
    assert.equal(checks,1);
    view.advance(250);
    p.watch();
    await flushRetry(view);
    assert.equal(closes,1);
    if(recovers){
      assert.equal(view.player,p);
      assert.equal(view.offers.length,2);
    }else{
      assert.equal(view.player.ice.source,'recorder');
      assert.equal(view.offers.length,3);
    }
    assert.equal(view.player.quality,'main');
    assert.equal(view.player.video.muted,false);
  }
});

test('resuming the page cancels a pending decoder and ignores the old packet interval',async()=>{
  const view=liveTile(false),p=view.player;
  stalledTap(view);
  view.advance(10000);
  p.resumeLive();
  assert.equal(p.cancelProbe,null);
  p.sampleRTC=null;
  view.advance(1000);
  p.watch();
  view.advance(1400);
  p.watch();
  await flushRetry(view);
  assert.equal(view.player.ice.source,'recorder');
  assert.equal(view.offers.length,3);
});

test('a short pause keeps the peer, a sustained decoder stall restores audio and measures the entire gap',async()=>{
  const view=liveTile(false);
  const p=view.player;
  let checks=0;
  p.checkStall=()=>{checks++;p.decoderIdleAt=view.ctx.performance.now();};
  view.frame(1);
  view.advance(1000);
  p.watch();
  assert.equal(checks,1);
  view.frame(2);
  view.advance(1000);
  p.watch();
  assert.equal(checks,2);
  assert.equal(view.offers.length,1);
  view.advance(1400);
  p.watch();
  await new Promise(resolve=>setImmediate(resolve));
  view.advance(400);
  assert.equal(view.offers.length,2);
  assert.equal(view.player.ice.source,'recorder');
  assert.equal(view.player.rtcRecoveryMs,undefined);
  view.frame(1);
  assert.equal(view.player.rtcRecoveryMs,2800);
  assert.equal(view.player.firstMs,400);
  assert.equal(view.player.video.muted,false);
  assert.equal(view.player.quality,'main');
});

test('a disconnected transport need not wait for a keyframe',async()=>{
  const view=liveTile(false);
  const p=view.player;
  view.frame(1);
  p.ice.state='disconnected';
  view.advance(1000);
  p.decoderIdleAt=view.ctx.performance.now();
  view.advance(600);
  p.watch();
  await flushRetry(view);
  assert.equal(view.offers.length,2);
  assert.equal(view.player.ice.source,'recorder');
});

test('without frame callbacks, WebKit may have moving pictures and a fixed clock or the reverse',async()=>{
  const view=liveTile(false,false);
  const p=view.player;
  const metrics={totalVideoFrames:1,droppedVideoFrames:0};
  Object.assign(p.video,{videoHeight:1520,videoWidth:2688,readyState:4,paused:false,currentTime:0,
    getVideoPlaybackQuality:()=>metrics});
  p.watch();
  assert.equal(p.ready,true);
  for(let i=0;i<6;i++){
    view.advance(500);
    metrics.totalVideoFrames+=10;
    p.watch();
  }
  assert.equal(view.player,p);
  assert.equal(p.frameAt,view.ctx.performance.now());
  for(let i=0;i<6;i++){
    view.advance(500);
    p.video.currentTime+=0.5;
    metrics.totalVideoFrames+=10;
    metrics.droppedVideoFrames+=10;
    p.watch();
  }
  await flushRetry(view);
  assert.equal(view.player.ice.source,'recorder');
});

test('a muted upgrade can prove motion on WebKit before stats arrive, only with live audio',()=>{
  const view=liveTile(false);
  const relay=view.player;
  relay.ice.source='recorder';
  view.frame(1);
  view.advance(4000);
  view.frame(2);
  relay.watch();
  view.advance();
  const candidate=view.offers[1],video=candidate.p.video;
  const audio={muted:true,readyState:'live'};
  Object.assign(video,{paused:false,readyState:4,videoWidth:2688,videoHeight:1520,currentTime:0,
    srcObject:{getAudioTracks:()=>[audio]}});
  candidate.play();
  const display=index=>{
    view.advance(50);
    video.show(view.ctx.performance.now(),{mediaTime:0,presentedFrames:index});
  };
  display(1);
  display(2);
  assert.equal(view.player,relay);
  audio.muted=false;
  display(3);
  display(3);
  assert.equal(view.player,relay);
  display(4);
  assert.equal(view.player,candidate.p);
  assert.equal(video.muted,false);
  assert.equal(relay.dead,true);
  assert.equal(view.player.quality,'main');
  display(5);
  assert.equal(view.player.ready,true);
});

test('new decode progress with no displayed frames probes the shared feed with a fixed fallback deadline',async()=>{
  const view=liveTile(false);
  view.frame(1);
  const p=view.player;
  let baseline;
  p.checkStall=()=>{baseline=view.ctx.performance.now();};
  p.sampleRTC=()=>{p.decodingSince=baseline;};
  for(const delay of [850,500,250,1200]){
    view.advance(delay);
    p.watch();
  }
  assert.equal(view.player,p);
  assert.equal(view.offers.length,2);
  assert.equal(view.offers[1].p.tapOnly,true);
  assert.equal(view.offers[1].p.video.muted,true);
  assert.equal(p.video.muted,false);
  view.advance(1000);
  p.watch();
  await flushRetry(view);
  assert.equal(view.player.ice.source,'recorder');
  assert.equal(view.offers.length,3);
});

test('a retired publisher gets one immediate shared rejoin before the recorder fallback',async()=>{
  for(const ready of [true,false]){
    const view=liveTile(false);
    view.frame(1);
    view.player.publisherEnded=true;
    view.offers[0].fail('Ended');
    await flushRetry(view);
    assert.equal(view.player.tapOnly,true);
    assert.equal(view.player.ice.source,'tap');
    if(ready){
      view.frame(2);
      view.player.publisherEnded=true;
    }else view.player.ice={code:'media_unavailable'};
    view.offers[1].fail('Still unavailable');
    await flushRetry(view);
    assert.equal(view.player.ice.source,'recorder');
    assert.ok(!view.player.tapOnly);
    assert.equal(view.player.quality,'main');
    assert.equal(view.offers.length,3);
  }
});

test('a retired tap can rejoin between writer reports without a direct camera offer',async()=>{
  const view=liveTile(false);
  Object.assign(view.player.c,{live:{},recording:false,worker_state:'starting'});
  view.frame(1);
  view.player.publisherEnded=true;
  view.offers[0].fail('Ended');
  await flushRetry(view);
  assert.equal(view.offers.length,2);
  assert.equal(view.player.ice.source,'tap');
  assert.equal(view.player.tapOnly,true);
  assert.equal(view.player.video.muted,false);
});

test('no playlist yet respects the RTC cooldown without waiting for a nonexistent HLS player',async()=>{
  const view=liveTile(false);
  Object.assign(view.player.c,{live:{},recording:false,worker_state:'starting'});
  view.ctx.api=async()=>({main:false});
  view.frame(1);
  view.offers[0].fail('Peer unavailable');
  const waiting=view.player;
  const step=async ms=>{
    view.advance(ms);
    await new Promise(resolve=>setImmediate(resolve));
    view.advance();
  };
  await step(0);
  await step(500);
  await step(500);
  assert.equal(view.offers.length,1);
  assert.equal(waiting.engine,undefined);
  view.ctx.document.hidden=true;
  await step(500);
  assert.equal(view.offers.length,1);
  view.ctx.document.hidden=false;
  await step(500);
  assert.equal(view.offers.length,2);
  assert.equal(waiting.dead,true);
  assert.equal(view.player.delivery,'rtc');
  assert.equal(view.player.video.muted,false);
});

test('the relay retries only the shared feed without dropping working audio or resetting the global backoff',()=>{
  const view=liveTile(false);
  const p=view.player;
  p.ice.source='recorder';
  view.frame(1);
  view.advance(1400);
  view.frame(2);
  p.watch();
  assert.equal(view.offers.length,1);
  view.advance(100);
  p.watch();
  view.advance();
  assert.equal(view.offers.length,2);
  assert.equal(view.offers[1].p.tapOnly,true);
  assert.equal(view.offers[1].p.video.muted,true);
  view.offers[1].fail('Unavailable');
  view.advance(2900);
  view.frame(3);
  p.watch();
  view.advance();
  assert.equal(view.offers.length,2);
  assert.equal(view.ctx.wantsRTC(p),true);
  assert.equal(view.player,p);
  assert.equal(p.video.muted,false);
  view.advance(120);
  p.watch();
  view.advance();
  assert.equal(view.offers.length,3);
  const pending=p.cancelProbe;
  view.offers[1].fail('Late failure');
  assert.equal(p.cancelProbe,pending);
  assert.equal(p.video.muted,false);
});

test('a relay stays until the shared peer proves both motion and live audio, then backs off a flaky return',async()=>{
  const view=liveTile(false);
  const relay=view.player;
  relay.ice.source='recorder';
  view.frame(1);
  view.advance(4000);
  view.frame(2);
  relay.watch();
  view.advance();
  const candidate=view.offers[1];
  const audio={muted:true,readyState:'live'};
  Object.assign(candidate.p.video,{readyState:4,videoWidth:2688,videoHeight:1520,currentTime:0,
    srcObject:{getAudioTracks:()=>[audio]}});
  let sample;
  view.ctx.setInterval=(fn,ms)=>{if(ms===200)sample=fn;return fn;};
  candidate.play();
  candidate.p.decodedFrames=50;
  sample();
  candidate.p.decodedFrames+=5;
  sample();
  assert.equal(view.player,relay);
  audio.muted=false;
  sample();
  sample();
  assert.equal(view.player,relay);
  candidate.p.decodedFrames++;
  sample();
  assert.equal(view.player,candidate.p);
  assert.equal(view.player.video.muted,false);
  assert.equal(relay.dead,true);
  view.frame(1);
  view.advance(1000);
  candidate.p.failPeer('Another stall');
  await new Promise(resolve=>setImmediate(resolve));
  view.advance(100);
  assert.equal(view.player.ice.source,'recorder');
  view.frame(1);
  view.advance(5000);
  view.frame(2);
  view.player.watch();
  view.advance();
  assert.equal(view.offers.length,3);
  view.advance(3000);
  view.frame(3);
  view.player.watch();
  view.advance();
  assert.equal(view.offers.length,4);
  assert.equal(view.offers[3].p.tapOnly,true);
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
