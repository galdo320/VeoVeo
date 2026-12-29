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

test('a rejoining tap may bridge the first frame only at its own main stream size',async()=>{
  for(const scenario of ['match','wrong-size','ordinary','ended']){
    let shown=0;
    const media={append(){},insertBefore(){shown++;}};
    const video={parentNode:media,videoHeight:0,videoWidth:0,paused:false,isConnected:true,
      requestVideoFrameCallback(){},getBoundingClientRect:()=>({width:100,height:80,left:0,top:0,bottom:80,right:100})};
    const p={video,media,tapOnly:scenario!=='ordinary',recovery:{lostAt:1},c:{width:2688,height:1520}};
    let image,signal;
    const doc={hidden:false,addEventListener(){},removeEventListener(){},createElement:()=>({remove(){}})};
    const ctx=vm.createContext({document:doc,innerWidth:1200,innerHeight:800,setTimeout,clearTimeout,
      performance:{now:()=>250},AbortController,Blob,t:x=>x,URL:{createObjectURL:()=> 'blob:picture',revokeObjectURL(){}},
      Image:class{constructor(){image=this;this.naturalWidth=scenario==='wrong-size'?1280:2688;this.naturalHeight=1520;}
        remove(){this.removed=true;}},
      async fetch(url,init){
        signal=init.signal;
        let first=true;
        return {ok:true,headers:{get:()=> 'application/octet-stream'},body:{getReader:()=>({
          async read(){
            if(first){first=false;return {value:new Uint8Array(pack)};}
            return new Promise(resolve=>signal.addEventListener('abort',()=>resolve({done:true})));
          }
        })}};
      }});
    vm.runInContext(script,ctx);
    ctx.recoverPicture(p,'cameras/gate/webrtc','renewed');
    await new Promise(resolve=>setImmediate(resolve));
    assert.equal(p.livePictureAt,undefined);
    const delayed=image.onload;
    if(scenario==='ended')p.primaryDuringRecovery(99);
    delayed();
    assert.equal(shown,scenario==='match'?1:0);
    assert.equal(p.livePictureAt??null,scenario==='match'?250:null);
    if(scenario==='match')p.primaryDuringRecovery(100);
    assert.equal(p.livePictureAt??null,null);
    assert.equal(image.removed,true);
    assert.equal(signal.aborted,true);
    assert.equal(p.stopPicture,null);
  }
});

test('a busy live decoder gets one bounded second chance on the original lease',async()=>{
  for(const cancel of ['','queued','resumed','stop','frame','paused','hidden','detached','offscreen','pip','failed','ended','recorded']){
    const timers=new Map(),calls=[];
    let now=267;
    const media={},rect={width:300,height:180,left:0,top:0,bottom:180,right:300};
    const video={paused:false,parentNode:media,isConnected:true,requestVideoFrameCallback(){},
      addEventListener(){},removeEventListener(){},getBoundingClientRect:()=>rect};
    let checks=0;
    const p={video,media,frameAt:42,checkStall:()=>checks++};
    const document={hidden:false,addEventListener(){},removeEventListener(){}};
    const ctx=vm.createContext({document,innerWidth:900,innerHeight:600,AbortController,performance:{now:()=>now},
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
      const present=stamp=>{now=stamp;p.primaryDuringRecovery(stamp);p.frameAt=stamp;};
      if(cancel==='queued'||cancel==='resumed'){
        present(325);
        present(358);
      }
      if(cancel==='paused')video.paused=true;
      if(cancel==='hidden')document.hidden=true;
      if(cancel==='detached')video.isConnected=false;
      if(cancel==='offscreen')rect.left=1100;
      if(cancel==='pip')document.pictureInPictureElement=video;
      timers.delete(240);
      now=507;
      retry();
      await new Promise(resolve=>setImmediate(resolve));
      if(cancel==='queued'||cancel==='resumed'){
        const check=timers.get(76);
        assert.ok(check);
        assert.equal(calls.length,1);
        if(cancel==='resumed')present(539);
        timers.delete(76);
        now=583;
        check();
        await new Promise(resolve=>setImmediate(resolve));
        if(cancel==='resumed'){
          const next=timers.get(181);
          assert.ok(next);
          present(594);present(644);present(699);
          timers.delete(181);
          now=764;
          next();
          await new Promise(resolve=>setImmediate(resolve));
        }
      }
    }
    const retryAllowed=!cancel||cancel==='queued';
    assert.equal(checks,cancel==='ended'?1:0);
    assert.equal(calls.length,retryAllowed?2:1,cancel);
    if(retryAllowed){
      assert.equal(calls[0][0],calls[1][0]);
      assert.deepEqual(calls[0][1],calls[1][1]);
      assert.equal(calls[1][1].signal,calls[0][1].signal);
    }
    assert.equal(timers.size,0);
    assert.equal(p.stopPicture,null);
  }
});

test('a late burst during a busy reply can end in a real stall',async()=>{
  for(const mode of ['stall','keepsMoving','handoff','left']){
    let now=267,id=0;
    const timers=new Map(),media={},calls=[];
    const video={paused:false,parentNode:media,isConnected:true,requestVideoFrameCallback(){},
      getBoundingClientRect:()=>({width:300,height:180,left:0,top:0,bottom:180,right:300})};
    const p={video,media,frameAt:42};
    if(mode==='handoff'){p.previewAt=42;delete p.frameAt;}
    const document={hidden:false,addEventListener(){},removeEventListener(){}};
    const ctx=vm.createContext({document,innerWidth:900,innerHeight:600,AbortController,performance:{now:()=>now},
      setTimeout(fn,ms){timers.set(++id,[now+ms,fn]);return id;},clearTimeout(k){timers.delete(k);},
      async fetch(url,init){
        calls.push([now,url,init]);
        return {ok:false,status:503};
      }});
    const flush=()=>new Promise(resolve=>setImmediate(resolve));
    async function until(at){
      while(timers.size){
        const [key,[due,fn]]=[...timers].sort((a,b)=>a[1][0]-b[1][0])[0];
        if(due>at)break;
        timers.delete(key);now=due;fn();await flush();
      }
      now=at;
    }
    vm.runInContext(script,ctx);
    ctx.recoverPicture(p,'cameras/gate/webrtc','lease');
    await flush();
    // A busy decoder responds before the primary presents its last
    // delayed frames. The second picture arrives inside the quiet check.
    for(const t of [462,613]){
      await until(t);
      p.primaryDuringRecovery(t);
      p.frameAt=t;
    }
    if(mode==='keepsMoving'){
      for(const t of [657,707]){
        await until(t);
        p.primaryDuringRecovery?.(t);
        p.frameAt=t;
      }
    }
    if(mode==='left')video.isConnected=false;
    await until(837);
    assert.equal(calls.length,1);
    await until(2000);
    if(['stall','handoff'].includes(mode)){
      assert.equal(calls.length,2,mode);
      assert.equal(calls[1][0],838);
      assert.strictEqual(calls[0][2].signal,calls[1][2].signal);
    }else assert.equal(calls.length,1,mode);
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

test('a resumed live decoder must deliver independent pictures or sustain progress',async()=>{
  for(const mode of ['keyframe','no counter','interrupted','expired','resume','fresh','eof','cancel','hidden','offscreen','reordered']){
    let now=325,send,end,active,note,polls=0,removed=0;
    const timers=new Map(),created=[];
    const rect={width:300,height:180,left:0,top:0,bottom:180,right:300};
    const media={append(el){note=el;},insertBefore(img){active=img;}};
    const video={paused:false,parentNode:media,isConnected:true,requestVideoFrameCallback(){},
      videoWidth:2688,videoHeight:1520,getBoundingClientRect:()=>rect};
    const stats=mode==='no counter'?{}:{keyFramesDecoded:10};
    const p={video,media,frameAt:100,ice:{video:stats},sampleRTC(){polls++;}};
    const document={hidden:false,createElement:()=>({remove(){note=null;}}),addEventListener(){},removeEventListener(){}};
    const ctx=vm.createContext({document,innerWidth:800,innerHeight:600,AbortController,Blob,t:x=>x,
      performance:{now:()=>now},setTimeout(fn,ms){timers.set(ms,fn);return ms;},clearTimeout:ms=>timers.delete(ms),
      URL:{createObjectURL:()=> 'blob:test',revokeObjectURL(){removed++;}},
      Image:class{constructor(){created.push(this);this.naturalWidth=2688;this.naturalHeight=1520;}
        remove(){if(active===this)active=null;}},
      async fetch(url,init){
        return {ok:true,headers:{get:()=> 'application/octet-stream'},body:{getReader:()=>({
          read:()=>new Promise(resolve=>{
            send=()=>resolve({value:new Uint8Array(pack)});
            end=init.signal.onabort=()=>resolve({done:true});
          })
        })}};
      }});
    vm.runInContext(script,ctx);
    const tick=()=>new Promise(resolve=>setImmediate(resolve));
    async function picture(at){
      now=at;
      send();await tick();
      created.at(-1).onload();
      assert.equal(active,created.at(-1));
      assert.equal(p.livePictureAt,at);
    }
    function present(stamp){now=stamp;p.primaryDuringRecovery(stamp);p.frameAt=stamp;}
    ctx.recoverPicture(p,'cameras/gate/webrtc','lease');
    await tick();
    for(const stamp of [400,820,1240,1660])await picture(stamp);
    present(1800);
    assert.ok(active);
    assert.equal(p.livePictureAt,1660);
    await picture(1850);
    present(1950);
    assert.ok(active);
    if(mode==='no counter'){
      for(let at=2050;at<2950;at+=100){
        present(at);
        if(at<2630)await picture(at+5);
        else{send();await tick();assert.equal(p.livePictureAt,2555);}
      }
      present(2950);
    }else if(['expired','resume','fresh','eof','cancel'].includes(mode)){
      if(mode==='eof'){end();await tick();}
      assert.equal(note.className,'pictureNotice');
      now=2400;
      timers.get(550)();
      assert.equal(active,null);
      assert.equal(p.livePictureAt,null);
      assert.equal(created.length,removed);
      assert.equal(note.className,'picturePending');
      assert.deepEqual([...timers.keys()],[1650]);
      if(mode==='expired')timers.get(1650)();
      else if(mode==='cancel')p.stopPicture();
      else{
        if(mode==='fresh'){
          await picture(2500);
          assert.equal(note.className,'pictureNotice');
          assert.deepEqual([...timers.keys()],[550]);
        }
        stats.keyFramesDecoded=11;
        present(2600);
        assert.ok(p.stopPicture);
        present(2700);
        assert.ok(p.stopPicture);
        present(2820);
      }
    }
    else if(mode==='hidden'){document.hidden=true;present(2000);}
    else if(mode==='offscreen'){rect.left=900;present(2000);}
    else if(mode==='reordered')present(1930);
    else{
      stats.keyFramesDecoded=11;
      present(2000);
      present(2100);
      assert.ok(active);
      if(mode==='interrupted'){
        await picture(2320);
        present(2350);
        assert.ok(active);
        present(2500);
        assert.ok(active);
        present(2650);
      }else{
        send();await tick();
        assert.equal(p.livePictureAt,1850);
        present(2150);
        assert.ok(active);
        present(2200);
      }
    }
    assert.equal(active,null,mode);
    assert.equal(note,null,mode);
    assert.equal(p.stopPicture,null,mode);
    assert.equal(p.livePictureAt,null);
    assert.equal(created.length,removed);
    assert.ok(polls>0&&polls<=14);
    assert.equal(timers.size,0);
  }
});

test('a queued burst preserves live or recorded assistance only within its original deadline',async()=>{
  for(const recording of [false,true])for(const scenario of ['stalls','burst','steady','late','offscreen','hidden','paused','detached','pip','abandoned']){
    const created=[],inserted=[],calls=[],revoked=[],listeners=new Map(),timers=new Map();
    let now=325,send;
    const media={append(){},insertBefore:img=>inserted.push(img)};
    const rect={width:300,height:180,left:0,top:0,bottom:180,right:300};
    const video={paused:false,parentNode:media,isConnected:true,requestVideoFrameCallback(){},
      videoWidth:2688,videoHeight:1520,getBoundingClientRect:()=>rect,
      addEventListener:(name,fn)=>listeners.set(name,fn),removeEventListener:name=>listeners.delete(name)};
    const p={video,media,frameAt:100,lastFrame:100,segmentStart:0,base:0,end:9000};
    const deadline=recording?1200:1650;
    const document={hidden:false,createElement:()=>({remove(){}}),
      addEventListener:(name,fn)=>listeners.set(name,fn),removeEventListener:name=>listeners.delete(name)};
    const ctx=vm.createContext({document,innerWidth:800,innerHeight:600,AbortController,Blob,t:x=>x,
      performance:{now:()=>now},setTimeout(fn,ms){timers.set(ms,fn);return ms;},clearTimeout:ms=>timers.delete(ms),
      URL:{createObjectURL:()=> 'blob:test',revokeObjectURL:url=>revoked.push(url)},
      Image:class{constructor(){created.push(this);this.naturalWidth=2688;this.naturalHeight=1520;}
        remove(){this.removed=true;}},
      async fetch(url,init){
        calls.push(init);
        return {ok:true,headers:{get:()=> 'application/octet-stream'},body:{getReader:()=>({
          read(){return new Promise(resolve=>{
            send=()=>resolve({value:new Uint8Array(recording?[0,0,0,5,0,0,now>>8,now&255,...image]:pack)});
            init.signal.addEventListener('abort',()=>resolve({done:true}),{once:true});
          });}
        })}};
      }});
    vm.runInContext(script,ctx);
    const offer=async()=>{send();await new Promise(resolve=>setImmediate(resolve));};
    const primary=stamp=>{now=stamp;p.primaryDuringRecovery(stamp);p[recording?'lastFrame':'frameAt']=stamp;};
    if(recording)ctx.recoverPicture(p,'playback.mp4',null,{speed:1,clock:()=>now});
    else ctx.recoverPicture(p,'cameras/gate/webrtc','lease');
    await new Promise(resolve=>setImmediate(resolve));
    await offer();
    const stale=created[0].onload;
    primary(385);
    assert.ok(created[0].removed);
    stale();
    assert.equal(inserted.length,0);
    if(['stalls','burst','steady','abandoned'].includes(scenario)){
      primary(417);
      await offer();
      assert.equal(created.length,1);
      assert.equal(calls[0].signal.aborted,false);
      assert.deepEqual([...timers.keys()],[deadline]);
    }
    if(scenario==='stalls'||scenario==='burst'){
      if(scenario==='burst'){
        for(const stamp of [467,517,568]){
          primary(stamp);
          await offer();
          assert.equal(inserted.length,0);
          assert.equal(calls[0].signal.aborted,false);
        }
      }
      now+=232;
      await offer();
      assert.equal(created.length,2);
      created[1].onload();
      assert.deepEqual(inserted,[created[1]]);
      primary(now+12);
      assert.ok(created[1].removed);
      if(recording&&now<=750){
        // Another isolated presentation may arrive after the preview.
        // The original reader must yield, then resume at the current time.
        assert.equal(calls[0].signal.aborted,false);
        now+=240;
        await offer();
        created[2].onload();
        assert.deepEqual(inserted,[created[1],created[2]]);
        primary(now+20);
        assert.ok(created[2].removed);
      }
    }else if(scenario==='abandoned'){
      timers.get(deadline)();
    }else{
      if(scenario==='offscreen')rect.left=900;
      if(scenario==='hidden')document.hidden=true;
      if(scenario==='paused')video.paused=true;
      if(scenario==='detached')video.isConnected=false;
      if(scenario==='pip')document.pictureInPictureElement=video;
      if(scenario==='steady'){
        for(let stamp=468;stamp<750;stamp+=50){
          primary(stamp);
          await offer();
          assert.equal(created.length,1);
        }
        primary(768);
      }else primary(scenario==='late'?850:468);
      assert.equal(inserted.length,0);
    }
    assert.equal(calls.length,1);
    assert.equal(calls[0].signal.aborted,true,scenario);
    assert.equal(revoked.length,created.length);
    assert.equal(timers.size+listeners.size,0);
    assert.equal(p.stopPicture,null);
    assert.equal(p.primaryDuringRecovery,null);
  }
});
