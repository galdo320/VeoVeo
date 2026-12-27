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

test('source times, speed, pause and pitch are consistent for both clock scales',()=>{
  for(const reviewScale of [1,2]){
    let sets=0, rate=0;
    const v={reviewScale,currentTime:4.25,paused:true,preservesPitch:false,
      set playbackRate(r){sets++;rate=r;},get playbackRate(){return rate;}};
    for(const speed of [.5,1,1.5,2,2.5,3,4]){
      app.setVideoRate(v,speed);
      app.setVideoRate(v,speed);
      assert.equal(rate*reviewScale,speed);
      assert.equal(seconds(v),4.25*reviewScale);
      assert.equal(v.paused,true);
      assert.equal(v.preservesPitch,true);
    }
    for(const speed of [NaN,null,8,0,'1',-1])app.setVideoRate(v,speed);
    assert.equal(sets,7);
  }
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
test('fast review catches a late camera without seeking the aligned ones',()=>{
  const live=readFileSync(join(__dirname,'../web/live.js'),'utf8');
  const ui={speed:4,playing:true,seek:12000};
  const context=vm.createContext({ui});
  vm.runInContext(source,context);
  vm.runInContext(live.slice(live.indexOf('function syncPlayback('),live.indexOf('function restartRecording(')),context);
  function corrected(lag,scale=2,seeking=false){
    const video={currentTime:(11-lag)/scale,playbackRate:ui.speed/scale,duration:40,
      reviewScale:scale,paused:false,seeking};
    context.syncPlayback({ready:true,base:1000,end:22000,prepared:true,video});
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
  assert.equal(await app.fastReviewBlob(preview),null);
  assert.equal(await app.fastReviewBlob(new Blob([data],{type:'image/png'})),null);
  assert.equal(await app.fastReviewBlob({type:'video/mp4',size:48*1024*1024+1}),null);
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
