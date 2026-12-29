'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const source=readFileSync(join(__dirname,'../web/review.js'),'utf8');
const bytes=(...numbers)=>{
  const b=Buffer.alloc(numbers.length*4);
  numbers.forEach((n,i)=>b.writeUInt32BE(n,i*4));
  return b;
};
function box(type,...parts){
  const data=Buffer.concat(parts);
  return Buffer.concat([bytes(data.length+8),Buffer.from(type),data]);
}
function movie({scale=1000, duration=12500, tracks=[1,1], fragmented=false}={}){
  return box('moov',box('mvhd',bytes(0,0,0,scale,duration)),
    ...tracks.map(rate=>box('trak',box('edts',box('elst',bytes(0,1,duration,23,rate*65536))))),
    ...(fragmented?[box('mvex')]:[]));
}
const asBuffer=b=>Uint8Array.from(b).buffer;
const app=vm.createContext({Blob});
vm.runInContext(source,app);
const seconds=vm.runInContext('reviewSeconds',app);

test('source times, speed, pause and pitch are consistent for all clock scales',()=>{
  for(const reviewScale of [1,2,8]){
    let sets=0, rate=0;
    const v={reviewScale,currentTime:4.25,paused:true,preservesPitch:false,
      set playbackRate(r){sets++;rate=r;},get playbackRate(){return rate;}};
    for(const speed of [.5,1,1.5,2,2.5,3,4,8,16]){
      app.setVideoRate(v,speed);
      app.setVideoRate(v,speed);
      assert.equal(rate*reviewScale,speed);
      assert.equal(seconds(v),4.25*reviewScale);
      assert.equal(v.paused,true);
      assert.equal(v.preservesPitch,true);
    }
    for(const speed of [NaN,null,9,32,0,'1',-1])app.setVideoRate(v,speed);
    assert.equal(sets,9);
  }
});

test('Activity reads the displayed picture at 16× and skips from it without changing the wall',()=>{
  const events={},frames=new Map(),cancelled=[];
  let index=0;
  const video={reviewScale:8,playbackRate:2,readyState:4,duration:30,currentTime:6,
    paused:false,seeking:false,ended:false,closest:()=>null,
    addEventListener(k,f){events[k]=f;},
    requestVideoFrameCallback(cb){frames.set(++index,cb);return index;},
    cancelVideoFrameCallback(id){cancelled.push(id);}};
  const clock={hidden:true};
  const env=vm.createContext({AbortController,modal:{},$:()=>video,timeOf:ms=>ms,performance:{now:()=>75}});
  vm.runInContext(source,env);
  const position=vm.runInContext('reviewSeconds',env);
  env.eventReview(video,'clip',{start_ms:10000,dur_ms:240000},{value:'16'},clock,()=>true,()=>assert.fail());
  events.playing();
  events.timeupdate();
  assert.equal(index,1);
  frames.get(1)(0,{mediaTime:5.7});
  assert.equal(clock.textContent,55600);
  assert.equal(clock.hidden,false);
  events.timeupdate();
  assert.equal(clock.textContent,55600);
  assert.equal(position(video),45.6);
  assert.equal(position({...video}),48);
  env.skipInClip(10);
  assert.equal(video.currentTime,55.6/8);
  video.seeking=true;
  events.seeking();
  assert.equal(position(video),55.6);
  video.seeking=false;
  events.seeked();
  assert.deepEqual(cancelled,[2]);
  frames.get(2)(1,{mediaTime:5.75});
  assert.equal(position(video),55.6);
  frames.get(3)(2,{mediaTime:7.25});
  assert.equal(position(video),58);
  video.paused=true;
  events.pause();
  assert.equal(position(video),55.6);
  video.paused=false;
  events.playing();
  video.cancelReview();
  frames.get(5)(3,{mediaTime:12});
  assert.equal(position(video),55.6);
  assert.deepEqual(cancelled,[2,4,5]);
  assert.equal(index,5);
});

test('Activity ignores pre-seek reports even when the browser dispatches them after play',()=>{
  let tick,now=100;
  const ctx=vm.createContext({AbortController,timeOf:ms=>ms,performance:{now:()=>now}});
  vm.runInContext(source,ctx);
  const events={},clock={},position=vm.runInContext('reviewSeconds',ctx);
  const video={reviewScale:8,readyState:3,currentTime:.375,paused:false,
    addEventListener(k,f){events[k]=f;},
    requestVideoFrameCallback(cb){tick=cb;return 7;},cancelVideoFrameCallback(){}};
  ctx.eventReview(video,'clip',{start_ms:1000,dur_ms:45000},{value:'16'},clock,()=>true,()=>assert.fail());
  events.seeking();
  now=150;
  events.play();
  events.playing();
  tick(159,{expectedDisplayTime:121,mediaTime:2.34});
  assert.equal(position(video),3);
  assert.equal(clock.textContent,4000);
  tick(176,{expectedDisplayTime:158,mediaTime:.4});
  assert.equal(position(video),3.2);
  tick(191,{expectedDisplayTime:122,mediaTime:2.36});
  assert.equal(position(video),3.2);
  assert.equal(clock.textContent,4000);
  video.cancelReview();
});

test('Activity falls back to the clip clock without a presentation callback',()=>{
  const events={},clock={hidden:true};
  const v={addEventListener(k,f){events[k]=f;},readyState:2,currentTime:2.5,reviewScale:2};
  const env=vm.createContext({AbortController,timeOf:ms=>ms});
  vm.runInContext(source,env);
  env.eventReview(v,'clip',{start_ms:1000,dur_ms:20000},{value:'4'},clock,()=>true,()=>assert.fail());
  events.timeupdate();
  assert.equal(clock.textContent,6000);
  v.currentTime=4;
  events.timeupdate();
  assert.equal(clock.textContent,9000);
  v.cancelReview();
});

test('an event remembers the selected sound across both silent rates',()=>{
  const env=vm.createContext({AbortController,navigator:{userAgent:'AppleWebKit Chrome/1'}});
  vm.runInContext(source,env);
  for(const muted of [true,false]){
    const events={};
    const v={muted,playbackRate:1,addEventListener(k,f){events[k]=f;}};
    const menu={value:'1'};
    env.eventReview(v,'clip',{dur_ms:8000},menu,null,()=>true,()=>assert.fail());
    for(const speed of [8,16,8,4,1]){
      menu.value=String(speed);
      menu.onchange();
      assert.equal(v.muted,speed>4||muted);
      assert.equal(v.playbackRate,speed);
      if(speed>4){v.muted=false;events.volumechange();assert.ok(v.muted);}
    }
    v.cancelReview();
    menu.value='16';
    menu.onchange();
    assert.equal(v.playbackRate,1);
  }
});
test('changing the wall speed never mixes cameras or carries a mute into live',()=>{
  const live=readFileSync(join(__dirname,'../web/live.js'),'utf8');
  const ui={seek:20000,speed:1,sound:'second'};
  const players=['first','second','new'].map(id=>({c:{id},base:0,media:{},video:{muted:true}}));
  const context=vm.createContext({ui,players,$:()=>null,$$:()=>[],icon:x=>x,t:s=>s});
  vm.runInContext(source,context);
  vm.runInContext(live.slice(live.indexOf('function changeReviewRate('),live.indexOf('function playRecording(')),context);
  vm.runInContext(live.slice(live.indexOf('function setPlayerSound('),live.indexOf('function audioBlocked(')),context);
  for(const speed of [1,8,16,1,4,8,2]){
    context.changeReviewRate(speed);
    assert.equal(ui.sound,'second');
    assert.deepEqual(players.map(p=>p.video.muted),[true,speed>4,true]);
  }
  // Choose a camera in the middle of a temporary phase correction.
  // The correction must end before the audio device becomes audible.
  const next=players[0];
  next.trimming=true;
  next.video.playbackRate=2.2;
  let muted=true;
  Object.defineProperty(next.video,'muted',{get:()=>muted,set:value=>{
    if(!value)assert.equal(next.video.playbackRate,2);
    muted=value;
  }});
  context.setPlayerSound(players[1],false);
  ui.sound='first';
  context.setPlayerSound(next,true);
  assert.equal(next.trimming,false);
  assert.equal(next.video.muted,false);
  context.setPlayerSound(next,false);
  ui.seek=null;ui.speed=16;
  context.setPlayerSound(players[1],true);
  assert.equal(players[1].video.muted,false);
});

// Model a WebKit decoder which starts at its default rate even though the
// DOM already reports the speed picked during a paused seek.
function recorder(kit=true,scale=2){
  const live=readFileSync(join(__dirname,'../web/live.js'),'utf8');
  const ui={speed:2,seek:1234,playing:true,sound:7};
  const context=vm.createContext({ui,navigator:{userAgent:kit?'AppleWebKit':'AppleWebKit Chrome/1'},
    audioBlocked:p=>{p.blocked=true;p.video.muted=true;}});
  vm.runInContext(source,context);
  vm.runInContext(live.slice(live.indexOf('function playRecording('),live.indexOf('function syncPlayback(')),context);
  const rates=[];
  let rate=ui.speed/scale,resolve,reject;
  const video={paused:true,defaultPlaybackRate:1/scale,reviewScale:scale,muted:false,
    get playbackRate(){return rate;},
    set playbackRate(r){rates.push(r);rate=r;this.actual=r;},
    play(){
      this.paused=false;
      this.actual=kit?this.defaultPlaybackRate:rate;
      return new Promise((yes,no)=>{resolve=yes;reject=no;});
    }};
  const p={video,c:{id:7}};
  context.playRecording(p);
  return {ui,p,video,rates,resolve,reject};
}
test('a preloaded recording starts at the latest review speed before play resolves',async()=>{
  const live=readFileSync(join(__dirname,'../web/live.js'),'utf8');
  for(const factor of [1,2]){
    const ui={speed:2,playing:true,seek:12000};
    const current={defaultPlaybackRate:1,playbackRate:2};
    let actual,complete;
    const next={paused:true,reviewScale:factor,defaultPlaybackRate:2/factor,playbackRate:2/factor,
      play(){
        this.paused=false;
        actual=this.defaultPlaybackRate*factor;
        return new Promise(done=>{complete=done;});
      }};
    const p={base:0,video:current,next};
    const context=vm.createContext({ui,players:[p],navigator:{userAgent:'AppleWebKit'},$:()=>null,$$:()=>[]});
    vm.runInContext(source,context);
    vm.runInContext(live.slice(live.indexOf('function changeReviewRate('),live.indexOf('function syncPlayback(')),context);
    for(const rate of [3,4,.5,1.5,2.5]){
      context.changeReviewRate(rate);
      assert.equal(current.defaultPlaybackRate,1);
      assert.equal(current.playbackRate,rate);
      assert.equal(next.playbackRate*factor,rate);
      assert.equal(next.defaultPlaybackRate*factor,rate);
      assert.equal(next.paused,true);
    }
    p.next=null;
    p.video=next;
    context.playRecording(p);
    assert.equal(actual,2.5);
    assert.equal(next.playbackRate*factor,2.5);
    complete();await Promise.resolve();
    assert.equal(next.playbackRate*factor,2.5);
  }
});
test('a returning wall cues on a fresh barrier and ignores stalled or missing players',()=>{
  const live=readFileSync(join(__dirname,'../web/live.js'),'utf8');
  const ui={speed:1,playing:true,seek:20000};
  const started=[];
  const players=[];
  let time=1000;
  const context=vm.createContext({ui,players,performance:{now:()=>time},clearTimeout(){},
    playRecording(p){started.push(p.id);p.video.paused=false;}});
  vm.runInContext(source,context);
  vm.runInContext(live.slice(live.indexOf('function alignRecording('),live.indexOf('function restartRecording(')),context);
  const make=(id,offset=0)=>({id,ready:true,played:true,base:10000,end:90000,lastFrame:980,
    video:{currentTime:10+offset,playbackRate:1,paused:true,readyState:4},alignFrames:5,alignAt:500});
  players.push(make('a'),make('b'),make('c'),make('d'));
  players[3].video.seeking=true;
  assert.equal(context.startReviewGroup(players[0]),true);
  assert.deepEqual(started,[]);
  time+=300;
  players[3].video.seeking=false;
  assert.equal(context.startReviewGroup(players[3]),true);
  assert.deepEqual(started,['a','b','c','d']);
  ui.playing=false;
  for(const p of players){p.video.paused=true;context.alignRecording(p,10,time);}
  ui.playing=true;
  players[0].ready=false;
  players[1].error=true;
  assert.ok(context.startReviewGroup(players[2]));
  time+=700;
  context.startReviewGroup(players[2]);
  assert.deepEqual(started.slice(4),['c','d']);
  assert.equal(context.startReviewGroup(players[0]),false);
  players.push(make('new',6),make('late',-8));
  players[2].video.currentTime=11;players[3].video.currentTime=11.05;
  for(const p of players){p.video.paused=false;p.lastFrame=time;}
  assert.equal(context.reviewCursor(players,time),21050);
  players[4].lastFrame=time-900;
  assert.equal(context.reviewCursor(players,time),21000);
  for(const p of players)p.video.paused=true;
  assert.equal(context.reviewCursor(players,time),ui.seek);
});
test('a quiet player rejoins without a second seek or changing the selected voice',()=>{
  const live=readFileSync(join(__dirname,'../web/live.js'),'utf8');
  const ui={speed:2,playing:true,seek:11000},players=[];
  const context=vm.createContext({players,ui,performance:{now:()=>1050},clearTimeout(){}});
  vm.runInContext(source,context);
  vm.runInContext(live.slice(live.indexOf('function alignRecording('),live.indexOf('function restartRecording(')),context);
  const tile=()=>({base:0,end:60000,ready:true,alignAt:700,alignFrames:8,joinedWall:true,
    lastFrame:1030,paintRate:2,paintCount:8,paintLag:0,preloaded:true,
    video:{currentTime:10.88,readyState:4,duration:60,paused:false,muted:true,playbackRate:2}});
  const a=tile(),b=tile();
  b.video.muted=false;
  players.push(a,b);
  context.syncPlayback(a);
  context.syncPlayback(b);
  assert.equal(a.video.currentTime,10.88);
  assert.equal(a.video.playbackRate,2.2);
  assert.equal(b.video.playbackRate,2);
  assert.equal(b.video.currentTime,10.88);
  a.video.currentTime=11.08;
  context.syncPlayback(a);
  assert.ok(a.video.playbackRate<2&&a.video.playbackRate>1.8);
  a.video.currentTime=11.004;
  context.syncPlayback(a);
  assert.equal(a.video.playbackRate,2);
  // A small adjustment at 2.5× must not follow the sound device or
  // survive convergence. Keep the selected review rate unchanged.
  ui.speed=2.5;
  a.paintRate=b.paintRate=2.5;
  a.video.currentTime=b.video.currentTime=10.96;
  context.syncPlayback(a);
  context.syncPlayback(b);
  assert.equal(a.video.playbackRate,2.5625);
  assert.equal(a.trimming,true);
  assert.equal(b.video.playbackRate,2.5);
  assert.equal(b.trimming,false);
  a.video.currentTime=10.996;
  context.syncPlayback(a);
  assert.equal(a.video.playbackRate,2.5);
  assert.equal(a.trimming,false);
  assert.equal(ui.speed,2.5);
  ui.speed=a.paintRate=b.paintRate=2;
  a.video.currentTime=10.88;
  a.smoothWindow=true;
  assert.equal(context.alignRecording(a,11,1050),1);
  a.smoothWindow=false;
  a.nativeWebKit=true;
  assert.equal(context.alignRecording(a,11,1050),1);
  ui.speed=1;
  players.push(tile(),tile(),tile());
  const c=tile();
  c.nativeWebKit=true;
  c.paintRate=c.video.playbackRate=1;
  assert.equal(context.alignRecording(c,11,1050),1);
});
test('dense playback follows fresh sound, ignores an outlier and lets only silent tiles catch up',()=>{
  const live=readFileSync(join(__dirname,'../web/live.js'),'utf8');
  const ui={speed:1,playing:true,seek:11000,sound:'0'};
  const players=Array.from({length:9},(_,i)=>({
    c:{id:String(i)},base:0,end:60000,ready:true,alignAt:700,alignFrames:8,joinedWall:true,
    lastFrame:1030,paintRate:1,paintCount:8,paintLag:0,
    video:{currentTime:11,readyState:4,duration:60,paused:false,muted:i!==0,playbackRate:1}
  }));
  const context=vm.createContext({players,ui,performance:{now:()=>1050},clearTimeout(){}});
  vm.runInContext(source,context);
  vm.runInContext(live.slice(live.indexOf('function alignRecording('),live.indexOf('function restartRecording(')),context);
  const [voice,late,early]=players;
  const cursor=()=>context.reviewCursor(players,1050);
  voice.video.currentTime=11.055;
  assert.equal(cursor(),11055);
  voice.lastFrame=850;
  assert.equal(cursor(),11000);
  voice.lastFrame=1030;
  voice.video.currentTime=11.5;
  assert.equal(cursor(),11000);
  voice.video.currentTime=11.055;
  voice.video.seeking=true;
  assert.equal(cursor(),11000);
  voice.video.seeking=false;
  late.video.currentTime=10.85;
  early.video.currentTime=11.08;
  context.syncPlayback(voice);
  context.syncPlayback(late);
  context.syncPlayback(early);
  assert.equal(voice.video.playbackRate,1);
  assert.equal(voice.video.currentTime,11.055);
  assert.equal(late.video.currentTime,10.85);
  assert.ok(late.video.playbackRate>1&&late.video.playbackRate<1.7);
  assert.ok(early.video.playbackRate<1&&early.video.playbackRate>.5);
  late.video.currentTime=11.003;
  context.syncPlayback(late);
  assert.equal(late.video.playbackRate,1);
  ui.seek=11200;
  assert.equal(cursor(),11200);
});
test('the last visible picture stays on screen until the wall reaches the edit',()=>{
  const live=readFileSync(join(__dirname,'../web/live.js'),'utf8');
  const ui={speed:4,playing:true,seek:11874},players=[];
  let mark=1000,scheduled,advance;
  const context=vm.createContext({players,ui,performance:{now:()=>mark},document:{hidden:false},dragging:false,
    clearTimeout(){},setTimeout(fn,ms){scheduled={fn,ms};return 1;},
    restartRecording(p,at){advance=[p,at];}});
  vm.runInContext(source,context);
  vm.runInContext(live.slice(live.indexOf('function alignRecording('),live.indexOf('function restartRecording(')),context);
  const early={ready:true,base:0,end:12000,lastFrame:985,video:{paused:true,ended:true,duration:6,currentTime:6,reviewScale:2}};
  const peer={ready:true,base:10000,end:24000,lastFrame:980,video:{paused:false,readyState:4,currentTime:1.874}};
  players.push(early,peer);
  context.syncPlayback(early);
  assert.equal(advance,undefined);
  assert.equal(scheduled.ms,32);
  assert.equal(ui.seek,11874);
  mark+=32;
  peer.video.currentTime=2.002;
  scheduled.fn();
  assert.deepEqual(advance,[early,12002]);
});
test('a prepared file rejoins at the media boundary and never jumps ahead of a stalled wall',()=>{
  const live=readFileSync(join(__dirname,'../web/live.js'),'utf8');
  const ui={speed:4,playing:true,seek:12000},players=[];
  let calls=[],pending,stamp=4000;
  const context=vm.createContext({ui,players,performance:{now:()=>stamp},document:{hidden:false},dragging:false,
    clearTimeout(){},setTimeout(fn,ms){pending={fn,ms};return 1;},
    playRecording(p){calls.push(p);p.video.paused=false;}});
  vm.runInContext(source,context);
  vm.runInContext(live.slice(live.indexOf('function alignRecording('),live.indexOf('function restartRecording(')),context);
  const item={ready:true,base:12320,end:40000,prepared:true,video:{currentTime:0,duration:4,
    reviewScale:2,playbackRate:2,paused:true,readyState:4,style:{}},alignAt:3900,lastFrame:3950};
  const peer={ready:true,base:10000,end:40000,joinedWall:true,lastFrame:3950,
    video:{currentTime:2,paused:false,readyState:4,playbackRate:4}};
  players.push(item,peer);
  context.syncPlayback(item);
  assert.equal(pending.ms,80);
  assert.equal(item.video.style.visibility,'hidden');
  pending.fn();
  assert.equal(calls.length,0);
  assert.equal(ui.seek,12000);
  context.syncPlayback(item);
  peer.video.currentTime=2.32;
  ui.playing=false;pending.fn();
  assert.equal(calls.length,0);
  assert.equal(ui.seek,12000);
  ui.playing=true;context.syncPlayback(item);
  stamp+=80;pending.fn();
  assert.equal(ui.seek,12320);
  assert.deepEqual(calls,[item]);
  assert.equal(item.video.style.visibility,'');
});
test('switching between scan speeds never seeks backward into the displayed sheet',()=>{
  const live=readFileSync(join(__dirname,'../web/live.js'),'utf8');
  const ui={speed:8,playing:true,seek:12000},players=[];
  const document={createElement(){
    return {setAttribute(){},remove(){},getContext(){return {drawImage(){}};}};
  }};
  let now=0;
  const context=vm.createContext({ui,players,document,performance:{now:()=>now}});
  vm.runInContext(source,context);
  vm.runInContext(live.slice(live.indexOf('function alignRecording('),live.indexOf('function restartRecording(')),context);
  for(let i=0;i<4;i++)players.push({ready:true,base:10000,end:60000,
    video:{currentTime:2,duration:50,paused:true,readyState:4,videoWidth:1280,videoHeight:720,style:{}},
    media:{appendChild(){}}});
  const step=time=>context.advanceScan(players,now=time);
  step(100);
  step(350);
  assert.ok(players.every(p=>p.video.currentTime===4));
  players[1].video.seeking=true;
  ui.speed=16;
  step(380);
  assert.equal(ui.seek,12000);
  players[1].video.seeking=false;
  step(425);
  assert.ok(players.every(p=>p.video.currentTime===4));
  assert.equal(ui.seek,12000);
  step(520);
  assert.equal(ui.seek,14000);
  step(560);
  step(630);
  assert.equal(ui.seek,14880);
  step(890);
  ui.speed=8;
  step(905);
  assert.equal(ui.seek,14880);
  step(980);
  step(1060);
  assert.equal(ui.seek,15480);
  assert.ok(players.every(p=>p.scannedAt===ui.seek));
  // WebKit also samples at 2× with a separate audio clock. Switching
  // to a silent scan should keep this sheet and any nearby next frame.
  ui.speed=2;
  step(1090);
  step(1190);
  step(1210);
  assert.equal(ui.seek,15680);
  step(1240);
  const target=players[0].video.currentTime;
  assert.ok(target>5.68);
  ui.speed=16;
  step(1270);
  assert.ok(players.every(p=>p.video.currentTime===target));
  step(1300);
  assert.equal(ui.seek,15780);
  assert.ok(players.every(p=>p.scannedAt===ui.seek));
});
test('a fast mosaic commits one source instant, hides a late feed and never bridges a hole',()=>{
  const live=readFileSync(join(__dirname,'../web/live.js'),'utf8');
  const ui={speed:16,playing:true,seek:12000},players=[];
  const makeVideo=()=>({currentTime:2,duration:50,paused:true,muted:true,readyState:4,
    videoWidth:2688,videoHeight:1520,style:{}});
  const paints=[];
  const document={createElement(tag){
    assert.equal(tag,'canvas');
    return {setAttribute(){},remove(){},getContext(){return {drawImage(v){paints.push(v.currentTime);}};}};
  }};
  const context=vm.createContext({ui,players,document,performance:{now:()=>0}});
  vm.runInContext(source,context);
  vm.runInContext(live.slice(live.indexOf('function alignRecording('),live.indexOf('function restartRecording(')),context);
  for(let i=0;i<4;i++)players.push({ready:true,base:10000,end:60000,
    video:makeVideo(),media:{appendChild(){}},showSync(value){this.waiting=value;}});
  const first=players[0], last=players.at(-1);
  const step=time=>context.advanceScan(players,time);
  assert.equal(context.sampleGrid(),true);
  step(100);
  assert.deepEqual(paints,[2,2,2,2]);
  last.video.seeking=true;
  step(200);
  step(310);
  assert.equal(paints.length,4);
  assert.equal(ui.seek,12000);
  step(600);
  assert.equal(ui.seek,13600);
  assert.equal(paints.length,7);
  assert.equal(last.scanCanvas,null);
  assert.equal(last.video.style.visibility,'hidden');
  assert.ok(last.waiting);
  last.video.seeking=false;
  step(650);
  step(680);
  assert.ok(players.every(p=>p.scannedAt===ui.seek&&!p.waiting&&p.video.style.visibility!=='hidden'));
  assert.equal(ui.seek,20800);
  assert.equal(context.reviewCursor(players,700),20800);
  // A future file can be prepared. It cannot be shown in a missing interval.
  first.next=makeVideo();
  first.nextSegment={start_ms:61500,end_ms:121500};
  assert.equal(context.collectSample(first,60000),null);
  assert.equal(context.collectSample(first,61499),null);
  assert.equal(context.collectSample(first,63500),first.next);
  // All four stalled. No unrelated time or picture can be displayed.
  for(const p of players)p.video.seeking=true;
  step(705);
  step(1320);
  assert.equal(ui.seek,20800);
  assert.ok(players.every(p=>p.waiting&&p.scanHidden&&!p.scanCanvas));
  for(const p of players)p.video.seeking=false;
  step(1380);
  step(1460);
  assert.ok(players.every(p=>p.scannedAt===ui.seek&&!p.waiting));
  assert.equal(ui.seek,21680);
  ui.playing=false;
  assert.equal(context.sampleGrid(),false);
  for(const p of players)context.clearBatch(p);
  assert.ok(players.every(p=>p.scannedAt===null&&!p.scanCanvas&&!p.scanHidden));
  ui.playing=true;
  players.splice(1);
  assert.equal(context.sampleGrid(),false);
});
test('a delayed WebKit paint does not redirect the whole camera group',()=>{
  const live=readFileSync(join(__dirname,'../web/live.js'),'utf8');
  const ui={speed:16,playing:true,seek:12000},players=[];
  const document={createElement(){
    return {setAttribute(){},remove(){},getContext(){return {drawImage(){}};}};
  }};
  let now=0;
  const context=vm.createContext({ui,players,document,performance:{now:()=>now}});
  vm.runInContext(source,context);
  vm.runInContext(live.slice(live.indexOf('function alignRecording('),live.indexOf('function restartRecording(')),context);
  for(let i=0;i<4;i++)players.push({ready:true,smoothWindow:true,base:10000,end:60000,
    c:{fps:20},lastPicture:2,media:{appendChild(){}},
    video:{currentTime:2,duration:50,paused:true,readyState:4,videoWidth:2688,
      videoHeight:1520,style:{},requestVideoFrameCallback(){}}});
  const step=time=>context.advanceScan(players,now=time);
  const last=players.at(-1);
  const present=(picture,tiles=players)=>tiles.forEach(p=>p.lastPicture=picture);
  step(100);
  step(140);
  present(2.64,players.slice(0,3));
  step(240); // The last seek completed, but its picture arrives one paint later.
  assert.ok(players.every(p=>p.scannedAt===12000));
  last.lastPicture=2.64;
  step(280);
  assert.ok(players.every(p=>p.scannedAt===12640&&p.video.currentTime===2.64));

  step(320);
  present(5.52,players.slice(0,3));
  step(400);
  step(440); // Only the late decoder retries.
  assert.ok(Math.abs(last.video.currentTime-5.521)<.0001);
  last.video.seeking=true;
  step(480);
  assert.ok(players.slice(0,3).every(p=>p.video.currentTime===5.52));
  last.video.seeking=false;
  last.lastPicture=5.52;
  step(520);
  assert.ok(players.every(p=>p.scannedAt===15520));

  // A genuinely stale result after the retry gets one fresh group target.
  step(560);
  present(9.36,players.slice(0,3));
  step(640);
  step(680);
  step(720);
  step(760);
  assert.ok(players.every(p=>p.scannedAt===15520&&p.video.currentTime===11.92));
  present(11.92);
  step(800);
  assert.ok(players.every(p=>p.scannedAt===21920));

  // Two active decodes may finish a few milliseconds apart on a busy
  // system. Do not blank the last tile as soon as the first completes.
  step(840);
  const slow=players.slice(2);
  present(13.84,players.slice(0,2));
  slow.forEach(p=>p.video.seeking=true);
  step(1110);
  slow[0].video.seeking=false;
  slow[0].lastPicture=13.84;
  step(1230);
  assert.ok(players.every(p=>p.scannedAt===21920));
  last.video.seeking=false;
  last.lastPicture=13.84;
  step(1260);
  assert.ok(players.every(p=>p.scannedAt===23840));

  // A single stalled decoder still leaves the wall at the original deadline.
  step(1300);
  present(21.2,players.slice(0,3));
  last.video.seeking=true;
  step(1690);
  assert.equal(ui.seek,31200);
  assert.equal(last.scanCanvas,null);
  last.video.seeking=false;
  step(1730);
  present(28.08);
  step(1770);
  assert.ok(players.every(p=>p.scannedAt===38080));

  // Two unresponsive decoders cannot hold the group indefinitely.
  step(1810);
  present(29.36,players.slice(0,2));
  slow.forEach(p=>p.video.seeking=true);
  step(2060);
  step(2270);
  assert.equal(ui.seek,39360);
  assert.ok(slow.every(p=>!p.scanCanvas&&p.scanHidden));
});

test('a seek completion cannot commit a stale decoded image to a new wall time',()=>{
  const live=readFileSync(join(__dirname,'../web/live.js'),'utf8');
  let now=0;
  const context=vm.createContext({performance:{now:()=>now}});
  vm.runInContext(source,context);
  vm.runInContext(live.slice(live.indexOf('function collectSample('),live.indexOf('function drawSample(')),context);
  const video={currentTime:2,duration:50,paused:true,readyState:4,videoWidth:2688,
    videoHeight:1520,requestVideoFrameCallback(){}};
  const p={ready:true,base:10000,end:60000,c:{fps:20},video,lastPicture:1.712};
  assert.equal(context.collectSample(p,12000),null);
  now=85;
  assert.equal(context.collectSample(p,12000),null);
  assert.equal(video.currentTime,2.001);
  p.lastPicture=1.98;
  assert.equal(context.collectSample(p,12000),video);
  p.lastPicture=1.8;
  p.c.fps=4;
  assert.equal(context.collectSample(p,12000),video);
});

test('a paused wall returns one early decoder to the requested file without looping on a real gap',()=>{
  const live=readFileSync(join(__dirname,'../web/live.js'),'utf8');
  const ui={speed:16,playing:false,seek:139607},requests=[];
  const context=vm.createContext({ui,players:[],clearTimeout(){},restartRecording(p,at){requests.push(at);}});
  vm.runInContext(source,context);
  vm.runInContext(live.slice(live.indexOf('function followBoundary('),live.indexOf('function restartRecording(')),context);
  const video={paused:true,style:{},currentTime:0,reviewScale:8};
  const item={ready:true,base:142064,target:142064,end:164064,video};
  context.syncPlayback(item);
  assert.deepEqual(requests,[139607]);
  const gap={...item,target:ui.seek};
  context.syncPlayback(gap);
  context.syncPlayback(gap);
  assert.equal(gap.waitingForStart,true);
  assert.equal(gap.video.style.visibility,'hidden');
  assert.deepEqual(requests,[139607]);
  assert.equal(ui.seek,139607);
});
test('fast review catches a late camera without seeking the aligned ones',()=>{
  const live=readFileSync(join(__dirname,'../web/live.js'),'utf8');
  const ui={speed:4,playing:true,seek:12000};
  const context=vm.createContext({ui,performance:{now:()=>4000},clearTimeout(){}});
  vm.runInContext(source,context);
  vm.runInContext(live.slice(live.indexOf('function alignRecording('),live.indexOf('function restartRecording(')),context);
  function corrected(lag,scale=2,seeking=false){
    const video={currentTime:(11-lag)/scale,playbackRate:ui.speed/scale,duration:40,
      reviewScale:scale,paused:false,seeking};
    context.syncPlayback({ready:true,base:1000,end:22000,prepared:true,video,lastFrame:3900,alignAt:2500,alignFrames:2});
    return video.currentTime*scale;
  }
  for(const scale of [1,2]){
    assert.equal(corrected(.7,scale),11);
    assert.equal(corrected(.35,scale),10.65);
    assert.equal(corrected(.7,scale,true),10.3);
  }
  ui.speed=1;
  assert.equal(corrected(.4),10.6);
  assert.equal(corrected(.6),11);
});
test('WebKit starts at the file clock and commits the latest paused speed after play',async()=>{
  for(const scale of [1,2]){
    const {ui,video,rates,resolve}=recorder(true,scale);
    assert.deepEqual(rates,[1/scale]);
    ui.speed=3;
    resolve();await Promise.resolve();
    assert.deepEqual(rates,[1/scale,3/scale]);
    assert.equal(video.actual*scale,3);
  }
  const {video,rates,resolve}=recorder(false);
  resolve();await Promise.resolve();
  assert.deepEqual(rates,[]);
  assert.equal(video.actual,1);
});
test('a late play promise never changes a paused, replaced or discarded recording',async()=>{
  for(const stop of [s=>s.ui.playing=false,s=>s.ui.seek=null,s=>s.video.paused=true,
      s=>s.p.video={},s=>s.p.dead=true,s=>s.p.finished=true,s=>s.p.error=true]){
    const s=recorder();
    stop(s);s.resolve();await Promise.resolve();
    assert.deepEqual(s.rates,[.5]);
  }
  const s=recorder();
  s.p.video={muted:false};
  s.reject({name:'NotAllowedError'});await new Promise(done=>setImmediate(done));
  assert.equal(s.p.blocked,undefined);
  assert.equal(s.p.video.muted,false);
});

test('preview changes only the movie time base and edit rates, never source bytes',async()=>{
  const header=box('ftyp',bytes(0,1));
  const media=box('mdat',bytes(1,9,65536),movie());
  const moov=movie();
  const data=Buffer.concat([header,moov,media]);
  const mp4=new Blob([data],{type:'video/mp4'});
  const preview=await app.fastReviewBlob(mp4);
  assert.equal(preview.size,mp4.size);
  assert.deepEqual(Buffer.from(await preview.arrayBuffer()),
    Buffer.concat([header,movie({scale:2000,tracks:[2,2]}),media]));
  assert.deepEqual(Buffer.from(await mp4.arrayBuffer()),data);
  const copies=await app.reviewCopies(mp4);
  assert.deepEqual(Buffer.from(await copies[2].arrayBuffer()),Buffer.from(await preview.arrayBuffer()));
  assert.deepEqual(Buffer.from(await copies[8].arrayBuffer()),
    Buffer.concat([header,movie({scale:8000,tracks:[8,8]}),media]));
  assert.deepEqual(Buffer.from(await mp4.arrayBuffer()),data);
  assert.equal(await app.fastReviewBlob(mp4,16),null);
  assert.equal(await app.fastReviewBlob(preview),null);
  assert.equal(await app.fastReviewBlob(new Blob([data],{type:'image/png'})),null);
  assert.equal(await app.fastReviewBlob({type:'video/mp4',size:48*1024*1024+1}),null);
});

test('local previews only split two known tracks, preserving all offsets and the original audio clock',async()=>{
  function fixture(kinds,factor=1,hidden=null){
    const movie=box('moov',box('mvhd',bytes(0,0,0,1000*factor,12500)),
      ...kinds.map(k=>box(k===hidden?'free':'trak',
        box('edts',box('elst',bytes(0,1,12500,23,factor*65536))),
        box('mdia',box('hdlr',bytes(0,0),Buffer.from(k))))));
    return Buffer.concat([box('ftyp',bytes(2)),movie,
      box('mdat',Buffer.from('moovtrakmdiahdlrsounvide'),bytes(0x736f756e))]);
  }
  for(const kinds of [['vide','soun'],['soun','vide'],['vide'],['vide','text'],['soun','soun']]){
    const bytes=fixture(kinds);
    const original=new Blob([bytes],{type:'video/mp4'});
    const copies=await app.reviewCopies(original);
    const known=kinds.includes('vide')&&kinds.includes('soun');
    assert.deepEqual(Buffer.from(await copies[8].arrayBuffer()),fixture(kinds,8,known?'soun':null));
    assert.equal(copies.audio,null);
    const split=await app.reviewCopies(original,true);
    if(known){
      assert.equal(split.audio.type,'audio/mp4');
      assert.deepEqual(Buffer.from(await split.audio.arrayBuffer()),fixture(kinds,1,'vide'));
      assert.deepEqual(Buffer.from(await split[1].arrayBuffer()),fixture(kinds,1,'soun'));
    }else{
      assert.equal(split.audio,null);
      assert.deepEqual(Buffer.from(await split[2].arrayBuffer()),fixture(kinds,2));
    }
    assert.equal(await app.fastReviewBlob(original,1,true,true),null);
    assert.equal(await app.fastReviewBlob(original,2,true),null);
    assert.equal(copies[8].size,original.size);
    assert.equal(Buffer.from(await copies[2].arrayBuffer()).includes(Buffer.from('free')),false);
    assert.deepEqual(Buffer.from(await original.arrayBuffer()),bytes);
  }
});

test('a held first picture follows stts, trims, and exact presentation boundaries',async()=>{
  const fixture=(entries,ctts=false)=>{
    const times=box('stts',bytes(0,entries.length,...entries.flat()));
    const samples=box('stbl',times,...(ctts?[box('ctts',bytes(0,0))]:[]));
    const video=box('mdia',box('hdlr',bytes(0,0),Buffer.from('vide')),
      box('mdhd',bytes(0,0,0,1000,750)),box('minf',samples));
    const audio=box('mdia',box('hdlr',bytes(0,0),Buffer.from('soun')));
    const edit=box('edts',box('elst',bytes(0,1,725,25,65536)));
    return new Blob([box('moov',box('mvhd',bytes(0,0,0,1000,725)),
      box('trak',edit,video),box('trak',edit,audio)),box('mdat',bytes(1))],{type:'video/mp4'});
  };
  const entries=[[1,250],[10,50]];
  const {frames}=await app.reviewCopies(fixture(entries),true);
  assert.equal(frames.length,12);
  assert.deepEqual([...frames.slice(0,3)],[-.025,.225,.275]);
  for(const [seen,when,ok] of [[0,.210,true],[0,.225,false],[.225,.225,true],[.225,.275,false],
      [.675,.724,true],[.675,.725,false],[0,-.026,false],[.675,NaN,false],[.275,.225,false]]){
    assert.equal(app.coversReviewTime(frames,seen,when),ok);
  }
  for(const bad of [fixture([],false),fixture(entries,true),fixture([[1,0]]),fixture([[0,10]]),
      fixture([[8192,50],[1,50]]),fixture([[1,5001]])]){
    const split=await app.reviewCopies(bad,true);
    assert.ok(split[1]);
    assert.equal(split.frames??null,null);
  }
});

test('the selected recording changes tempo, keeps pitch and never edits the source',async()=>{
  const ctx={createBuffer(channels,length,hz){
    const data=Array.from({length:channels},()=>new Float32Array(length));
    return {length,numberOfChannels:channels,duration:length/hz,sampleRate:hz,getChannelData:c=>data[c]};
  }};
  const clock=vm.createContext({performance,setTimeout});
  vm.runInContext(source,clock);
  for(const hz of [8000,16000,44100,48000]){
    const pcm=ctx.createBuffer(2,hz*2,hz);
    const frequencies=[440,660];
    for(let c=0;c<2;c++)for(let i=0;i<pcm.length;i++)
      pcm.getChannelData(c)[i]=.25*Math.sin(i*2*Math.PI*frequencies[c]/hz);
    const original=pcm.getChannelData(0).slice();
    for(const rate of [.5,1,1.5,2,2.5,3,4]){
      const buffer=await clock.tempoBuffer(ctx,pcm,rate,()=>true);
      assert.ok(buffer);
      assert.ok(Math.abs(buffer.duration-2/rate)<=1/hz);
      for(let c=0;c<2;c++){
        const a=buffer.getChannelData(c);
        let count=0,peak=0,energy=0;
        for(let n=1;n<a.length;n++){
          if(a[n-1]<=0&&a[n]>0)count++;
          peak=Math.max(peak,Math.abs(a[n]));
          energy+=a[n]**2;
        }
        const pitch=count/buffer.duration;
        assert.ok(Math.abs(pitch-frequencies[c])<12,[hz,c,rate,pitch]);
        assert.ok(peak<=.251&&energy/a.length>.02,[hz,c,rate,peak,energy/a.length]);
      }
    }
    assert.deepEqual(pcm.getChannelData(0),original);
    assert.equal(await clock.tempoBuffer(ctx,pcm,2,()=>false),null);
    for(const rate of [0,NaN,8,16])assert.equal(await clock.tempoBuffer(ctx,pcm,rate,()=>true),null);
  }
  for(const [channels,seconds] of [[1,26],[6,1],[1,.005]])
    assert.equal(await clock.tempoBuffer(ctx,ctx.createBuffer(channels,seconds*8000,8000),2,()=>true),null);
});

test('a prepared sound cut belongs to one camera only and is released on mute or replacement',async()=>{
  const live=readFileSync(join(__dirname,'../web/live.js'),'utf8');
  const ui={seek:10500,speed:1,sound:'one',playing:true};
  const events=new Set(),active=new Set();
  let contexts=0,stops=0,position,decodes=0;
  const packet=new Blob(['local audio']);
  const makeVideo=()=>({reviewCopies:{audio:packet},playbackObject:{},paused:false,muted:true});
  const players=['one','two'].map(id=>({c:{id},ready:true,smoothWindow:true,
    base:10000,end:20000,media:{},video:makeVideo(),next:makeVideo()}));
  const document={hidden:false,addEventListener:(_,f)=>events.add(f),removeEventListener:(_,f)=>events.delete(f)};
  const millisecond=()=>new Promise(done=>setTimeout(done,0));
  class Output {
    constructor(){this.currentTime=1;this.state='running';contexts++;}
    close(){this.state='closed';contexts--;return Promise.resolve();}
    async decodeAudioData(){
      decodes++;return {duration:10,sampleRate:16000,numberOfChannels:1};
    }
    createBufferSource(){return {connect(){},disconnect(){},start(t,o){position=o;active.add(this);},
      stop(){stops++;active.delete(this);}};}
    createGain(){return {connect(){},disconnect(){},gain:{setValueAtTime(){},linearRampToValueAtTime(){}}};}
  }
  const app=vm.createContext({ui,players,document,performance,setTimeout,AudioContext:Output,
    $:()=>null,$$:()=>[],icon:x=>x,t:s=>s,sampleGrid:()=>false});
  vm.runInContext(source,app);
  vm.runInContext(live.slice(live.indexOf('function setPlayerSound('),live.indexOf('function audioBlocked(')),app);
  const [first,second]=players;
  app.setPlayerSound(first,true);
  await millisecond();
  first.reviewSpeaker.sync();
  assert.equal(decodes,2);
  assert.equal(position,.5);
  assert.equal(contexts,1);
  assert.equal(active.size,1);
  assert.ok(first.video.muted&&second.video.muted);
  first.reviewSpeaker.ctx.currentTime+=.25;
  assert.equal(first.reviewSpeaker.seconds(),.75);
  document.hidden=true;for(const f of events)f();
  assert.equal(active.size,0);
  document.hidden=false;
  ui.seek+=350;
  first.reviewSpeaker.sync();
  assert.equal(position,.85);
  const orphan=first.reviewSpeaker;
  ui.sound='two';
  app.setPlayerSound(first,false);
  app.setPlayerSound(second,true);
  await millisecond();
  second.reviewSpeaker.sync();
  orphan.sync();
  assert.equal(active.size,1);
  assert.equal(first.reviewSpeaker,null);
  assert.equal(first.next.cuedSound,undefined);
  assert.equal(events.size,1);
  second.video.playbackObject={};
  second.reviewSpeaker.sync();
  assert.equal(active.size,0);
  assert.equal(stops,3);
  // A late decode cannot start playback after a mute or a rapid scan.
  app.setPlayerSound(second,true);
  const pending=second.reviewSpeaker;
  ui.speed=16;
  app.setPlayerSound(second,true);
  await millisecond();pending.sync();
  assert.equal(active.size,0);
  assert.equal(events.size,0);
  assert.equal(contexts,0);
  assert.equal(second.next.cuedSound,undefined);
  // The next buffer can cover one tick only if both movies actually
  // touch. Muting must immediately cancel an already scheduled handoff.
  ui.speed=1;ui.sound='one';ui.seek=19840;
  first.next.reviewBase=20000;
  first.nextSegment={start_ms:10000,end_ms:40000};
  app.setPlayerSound(first,true);
  await millisecond();
  first.reviewSpeaker.sync();
  assert.equal(active.size,2);
  assert.equal(position,0);
  app.setPlayerSound(first,false);
  assert.equal(active.size,0);
  assert.equal(contexts,0);
  for(const [start,base] of [[20001,20001],[20001,20000],[10000,20005]]){
    first.next.reviewBase=base;
    first.nextSegment.start_ms=start;
    app.setPlayerSound(first,true);
    await millisecond();
    first.reviewSpeaker.sync();
    assert.equal(active.size,1);
    app.setPlayerSound(first,false);
    assert.equal(active.size,0);
    assert.equal(contexts,0);
  }
  // A play promise does not authorize sound before the first picture.
  ui.seek=12500;
  Object.assign(first,{paintCount:0,lastFrame:performance.now(),lastPicture:0});
  first.video.requestVideoFrameCallback=()=>{};
  app.setPlayerSound(first,true);
  await millisecond();
  first.reviewSpeaker.sync();
  assert.equal(active.size,0);
  Object.assign(first,{paintCount:1,lastFrame:performance.now(),lastPicture:2.466});
  first.reviewSpeaker.sync();
  assert.equal(active.size,1);
  assert.ok(position>=2.466&&position<2.49);
  app.sampleGrid=()=>true;
  first.scanCanvas={};
  first.scannedAt=ui.seek;
  first.committedAt=performance.now();
  app.scanBatch={rate:2,painted:true,last:ui.seek};
  first.reviewSpeaker.sync();
  assert.equal(active.size,0);
  app.scanBatch.rate=ui.speed;
  app.scanBatch.painted=false;
  first.reviewSpeaker.sync();
  assert.equal(active.size,0);
  app.scanBatch.painted=true;
  first.reviewSpeaker.sync();
  assert.equal(active.size,1);
  const previous=first.reviewSpeaker.node;
  first.reviewSpeaker.ctx.currentTime+=.24;
  ui.seek+=30;
  app.scanBatch.last=first.scannedAt=ui.seek;
  first.committedAt=performance.now();
  first.reviewSpeaker.sync();
  assert.notEqual(first.reviewSpeaker.node,previous);
  assert.equal(active.size,1);
  assert.ok(position>=2.530&&position<2.550);
  app.setPlayerSound(first,false);
  assert.equal(active.size,0);
  assert.equal(contexts,0);
  // Keep sound centered between two paint times during a sampled scan.
  // An interruption must not turn into an unbounded correction.
  ui.speed=2;
  app.scanBatch.rate=2;
  for(const [period,seconds] of [[80,.040],[1000,.048]]){
    const ctx=new Output();
    app.scanBatch.period=period;
    app.performance={now:()=>1000};
    first.committedAt=1000;
    const speaker=app.soundFromFrames(first,{source:first.video.playbackObject,ctx,
      rate:2,buffer:{duration:5},stop:()=>ctx.close()});
    first.reviewSpeaker=speaker;
    speaker.sync();
    assert.equal(active.size,1);
    assert.ok(Math.abs(position-(2.53/2-seconds))<1e-6);
    speaker.stop();
    assert.equal(active.size,0);
    assert.equal(contexts,0);
  }
});

test('malformed, fragmented and unsupported files fall back without partial edits',()=>{
  const valid=movie();
  const invalid=[movie({scale:0}),movie({scale:3000000}),movie({duration:0}),movie({duration:910001}),
    movie({tracks:[]}),movie({tracks:[1,2]}),movie({tracks:[1,1,1]}),movie({fragmented:true}),
    box('mdat',valid),Buffer.concat([valid,valid]),box('moov',box('mvhd')),bytes(0,0),bytes(0xffffffff,0)];
  for(let i=0;i<valid.length;i++)invalid.push(valid.subarray(0,i));
  for(const bytes of invalid){
    const b=asBuffer(bytes);
    assert.equal(app.fastReviewHeader(b),null);
    assert.deepEqual(Buffer.from(b),bytes);
  }
});
