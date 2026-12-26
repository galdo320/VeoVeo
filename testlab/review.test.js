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
