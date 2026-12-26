'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const script=readFileSync(join(__dirname,'../web/realtime.js'),'utf8');
const image=[255,216,42,255,217];
const pack=[0,0,0,5,...image];
const read=(...chunks)=>({async read(){
  return chunks.length?{value:new Uint8Array(chunks.shift())}:{done:true};
}});

test('split length, partial picture and several images per network message',async()=>{
  const ctx=vm.createContext({});
  vm.runInContext(script,ctx);
  for(let i=0;i<=pack.length;i++){
    const seen=[];
    await ctx.readRecovery(read(pack.slice(0,i),[...pack.slice(i),...pack]),f=>seen.push([...f]));
    assert.deepEqual(seen,[image,image]);
  }
  for(const bytes of [[255,255,255,255],[0,0,0,0],[0,0,0,4,0,1,2,3],pack.slice(0,-1)]){
    await ctx.readRecovery(read(bytes),()=>assert.fail('invalid length or incomplete JPEG'));
  }
});

test('recorded pictures must have increasing source times even over split reads',async()=>{
  const ctx=vm.createContext({});
  vm.runInContext(script,ctx);
  const picture=t=>[0,0,0,5,0,0,0,t,...image];
  const all=[...picture(20),...picture(80),...picture(80),...picture(130)];
  for(let i=0;i<=all.length;i++){
    const seen=[];
    await ctx.readRecovery(read(all.slice(0,i),all.slice(i)),async(bytes,at)=>{
      assert.deepEqual([...bytes],image);
      seen.push(at);
    },true);
    assert.deepEqual(seen,[20,80]);
  }
});

test('only a visible moving player can request an assist, with no cross-origin redirect',async()=>{
  const media={append(){},insertBefore(){assert.fail('stale display');}};
  const video={parentNode:media,videoHeight:1520,videoWidth:2688,paused:false,isConnected:true,
    requestVideoFrameCallback(){},getBoundingClientRect:()=>({width:100,height:80,left:0,top:0,bottom:80,right:100})};
  const p={video,media,frameAt:40};
  const calls=[],revoked=[],created=[];
  const doc={hidden:false,addEventListener(){},removeEventListener(){}};
  const ctx=vm.createContext({document:doc,innerWidth:1200,innerHeight:800,setTimeout,clearTimeout,
    AbortController,Blob,URL:{createObjectURL:()=> 'blob:test', revokeObjectURL:v=>revoked.push(v)},
    Image:class{constructor(){created.push(this);} remove(){this.removed=true;}},
    async fetch(url,init){
      calls.push([url,init]);
      let next=true;
      return {ok:true,headers:{get:()=> 'application/octet-stream'},body:{getReader:()=>({
        read(){
          if(next){next=false;return {value:new Uint8Array(pack)};}
          return new Promise(resolve=>init.signal.addEventListener('abort',()=>resolve({done:true})));
        }
      })}};
    }});
  vm.runInContext(script,ctx);
  const attempt=()=>ctx.recoverPicture(p,'cameras/gate/webrtc','lease');
  doc.hidden=true;attempt();doc.hidden=false;
  video.paused=true;attempt();video.paused=false;
  video.isConnected=false;attempt();video.isConnected=true;
  doc.pictureInPictureElement=video;attempt();doc.pictureInPictureElement=null;
  assert.equal(calls.length,0);
  attempt();attempt();
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(created.length,1);
  assert.equal(calls.length,1);
  const [url,init]=calls[0];
  assert.equal(url,'/api/cameras/gate/webrtc');
  assert.equal(init.mode,'same-origin');
  assert.equal(init.redirect,'error');
  assert.equal(init.cache,'no-store');
  assert.deepEqual(JSON.parse(init.body),{action:'recover-picture',viewer:'lease'});
  // A late decoder callback cannot cover a newly resumed primary stream.
  p.frameAt++;
  created[0].onload();
  assert.equal(p.stopPicture,null);
  assert.equal(init.signal.aborted,true);
  assert.equal(created[0].removed,true);
  assert.deepEqual(revoked,['blob:test']);
});
