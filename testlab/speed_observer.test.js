'use strict';
// The browser probe must not hide a real pause when it straddles a native end event.
const test=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const vm=require('node:vm');
const source=readFileSync(join(__dirname,'browser_speed.py'),'utf8');
const code=source.slice(source.indexOf('function checkPlayback('),source.indexOf('function sample(){'));
const check=vm.runInNewContext('('+code+')',{
  ui:{playing:true},rate:4,batch:false,reviewScale:v=>v.scale,reviewSeconds:v=>v.currentTime*v.scale
});
function transition(change=()=>{}){
  const state={wrong:0};
  const old={scale:1,paused:true,ended:true,playbackRate:4,currentTime:12.008};
  const next={scale:2,paused:false,ended:false,playbackRate:2,currentTime:1.55};
  const player={c:{id:'gate'},segmentStart:10000,video:old,next,prepared:true,base:10000,end:22000};
  const resume={video:next,delay:82};
  change(player,resume);
  check(state,player,0);
  player.video=resume.video;
  player.base=19000;
  player.end=31000;
  player.next=null;
  check(state,player,resume.delay);
  return state.wrong;
}
test('accept only a completed transition to the prepared file at the correct speed',()=>{
  assert.equal(transition(),0);
  assert.equal(transition(p=>p.video.paused=false),0);
  const failures={
    pause:p=>p.video.ended=false,
    truncated:p=>p.video.currentTime=11.8,
    incorrectRate:p=>p.video.playbackRate=3,
    unprepared:p=>p.prepared=false,
    missing:p=>p.next=null,
    replacementRate:p=>p.next.playbackRate=1,
    stalled:p=>p.next.currentTime=1.5,
    decodeError:p=>p.next.error={code:3},
    paused:p=>p.next.paused=true,
    ended:p=>p.next.ended=true,
    replaced:(p,r)=>r.video={...p.next},
    same:(p,r)=>r.video=p.video,
    late:(p,r)=>r.delay=175
  };
  for(const [failure,change] of Object.entries(failures))
    assert.ok(transition(change)>0,failure);
});
