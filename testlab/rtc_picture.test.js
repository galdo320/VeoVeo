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

test('a busy live decoder gets one bounded second chance on the original lease',async()=>{
  for(const cancel of ['','stop','frame','paused','hidden','detached','offscreen','pip','failed','ended','recorded']){
    const timers=new Map(),calls=[];
    const media={},rect={width:300,height:180,left:0,top:0,bottom:180,right:300};
    const video={paused:false,parentNode:media,isConnected:true,requestVideoFrameCallback(){},
      addEventListener(){},removeEventListener(){},getBoundingClientRect:()=>rect};
    const p={video,media,frameAt:42};
    const document={hidden:false,addEventListener(){},removeEventListener(){}};
    const ctx=vm.createContext({document,innerWidth:900,innerHeight:600,AbortController,
      setTimeout(fn,ms){timers.set(ms,fn);return ms;},clearTimeout(ms){timers.delete(ms);},
      async fetch(url,init){
        calls.push([url,init]);
        return {ok:false,status:cancel==='failed'?500:cancel==='ended'?404:503};
      }});
    vm.runInContext(script,ctx);
    if(cancel==='recorded')ctx.recoverPicture(p,'recordings/12',null,{speed:1,clock:()=>0});
    else ctx.recoverPicture(p,'cameras/gate/webrtc','lease');
    await new Promise(resolve=>setImmediate(resolve));
    assert.equal(calls.length,1);
    if(!['failed','ended','recorded'].includes(cancel)){
      assert.equal(timers.has(1650),true);
      const retry=timers.get(240);
      assert.ok(retry);
      if(cancel==='stop')p.stopPicture();
      if(cancel==='frame')p.frameAt++;
      if(cancel==='paused')video.paused=true;
      if(cancel==='hidden')document.hidden=true;
      if(cancel==='detached')video.isConnected=false;
      if(cancel==='offscreen')rect.left=1100;
      if(cancel==='pip')document.pictureInPictureElement=video;
      timers.delete(240);
      retry();
      await new Promise(resolve=>setImmediate(resolve));
    }
    assert.equal(calls.length,cancel?1:2,cancel);
    if(!cancel){
      assert.equal(calls[0][0],calls[1][0]);
      assert.deepEqual(calls[0][1],calls[1][1]);
      assert.equal(calls[1][1].signal,calls[0][1].signal);
    }
    assert.equal(timers.size,0);
    assert.equal(p.stopPicture,null);
  }
});

test('only a live recovery gets extra startup time and a seek cancels recording recovery',()=>{
  const events=new Map(),requests=[],timers=new Map();
  const video={paused:false,isConnected:true,requestVideoFrameCallback(){},
    getBoundingClientRect:()=>({width:90,height:90,bottom:90,right:90,left:0,top:0}),
    addEventListener:(k,f)=>events.set(k,f),removeEventListener:k=>events.delete(k)};
  const ctx=vm.createContext({innerHeight:600,innerWidth:800,AbortController,
    document:{hidden:false,addEventListener(){},removeEventListener(){}},
    setTimeout(f,t){timers.set(t,f);return t;},clearTimeout:t=>timers.delete(t),
    fetch(url,request){
      requests.push(request);
      return new Promise(resolve=>request.signal.addEventListener('abort',()=>resolve({ok:false})));
    }});
  vm.runInContext(script,ctx);
  const p={video,frameAt:100};
  ctx.recoverPicture(p,'cameras/gate/webrtc','viewer');
  ctx.recoverPicture(p,'cameras/gate/webrtc','viewer');
  assert.deepEqual([...timers.keys()],[1650]);
  assert.equal(requests.length,1);
  timers.get(1650)();
  assert.ok(requests[0].signal.aborted);
  ctx.recoverPicture(p,'recordings/12',null,{speed:1,clock:()=>0});
  assert.deepEqual([...timers.keys()],[1200]);
  assert.equal(requests[1].headers['X-VeoVeo-Playback'],'1');
  events.get('seeking')();
  assert.ok(requests[1].signal.aborted);
  assert.equal(timers.size,0);
  assert.equal(events.size,0);
  assert.equal(p.stopPicture,null);
});
