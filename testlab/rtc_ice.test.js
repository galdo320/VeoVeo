'use strict';
// Receive-only diagnostics. No camera, browser or network required.
const test = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const vm = require('node:vm');
const scripts = ['realtime.js','monitor.js'].map(name =>
  new vm.Script(readFileSync(join(__dirname,'../web',name),'utf8'),{filename:name}));
const flush = () => new Promise(resolve => setImmediate(resolve));
const answer = 'v=0\r\na=candidate:private-sdp 1 udp 1 192.0.2.9 8189 typ host\r\n';

test('WebKit RTC presentation counter advances even with a zero media clock',()=>{
  const ctx=vm.createContext({});
  scripts[0].runInContext(ctx);
  const p={delivery:'rtc'};
  const sample=(presentedFrames,mediaTime=0)=>ctx.frameAdvanced(p,{mediaTime,presentedFrames});
  assert.equal(sample(1),true);
  assert.equal(sample(2),true);
  assert.equal(sample(2),false);
  assert.equal(sample(2,1),true);
  assert.equal(sample(undefined,1),false);
  assert.equal(sample(undefined,2),true);
  p.delivery='picture';
  assert.equal(sample(4,2),false);
  assert.equal(sample(4,3),true);
});

test('a direct source can fail over once before or after the first frame',()=>{
  const ctx=vm.createContext({});
  scripts[0].runInContext(ctx);
  const p={ready:false,recovery:{},ice:{source:'camera',state:'connected'},
    videoPackets:50,decodedFrames:0,c:{live:{picture:true}}};
  assert.equal(ctx.retryFromRecorder(p),true);
  for(const patch of [{ready:true,decodedFrames:2032},{decodedFrames:1},{videoPackets:0},
      {ready:true,ice:{source:'camera',state:'disconnected'}},{ready:true,ice:{source:'tap'}},
      {ice:{state:'failed',source:'camera'}},{ice:{code:'publisher_unavailable'}},
      {ice:{code:'media_unavailable'}},{ice:{code:'source_unavailable'}}])
    assert.equal(ctx.retryFromRecorder({...p,...patch}),true);
  for(const patch of [{c:{live:{}}},{ice:{}},{ice:{code:'signaling_failed'}},
      {ice:{state:'connected',source:'recorder'}},{ready:true,ice:{source:'recorder'}},
      {recovery:{recorderOnce:true}},{ready:true,recovery:{recorderOnce:true}}]){
    assert.equal(ctx.retryFromRecorder({...p,...patch}),false);
  }
});

async function session({ok=true,result={},report,local=true,tailIP}={}){
  const timers=new Map(), c={id:'gate',enabled:true,recording:true,motion:{},video_codec:'h264'};
  const players=[], liveFailures=new Map();
  class Peer {
    iceGatheringState='complete';
    iceConnectionState='checking';
    constructor(){ctx.peer=this;}
    addTransceiver(){}
    async createOffer(){return {sdp:'private-offer'};}
    async setLocalDescription(offer){
      this.localDescription=offer;
      if(local)this.onicecandidate({candidate:{candidate:'private-local'}});
      this.onicecandidate({candidate:null});
    }
    async setRemoteDescription(description){this.remoteDescription=description;}
    async getStats(){if(!report)throw Error('unavailable');return report;}
    close(){this.iceConnectionState='closed';this.oniceconnectionstatechange();}
  }
  const ctx=vm.createContext({
    AbortController,RTCPeerConnection:Peer,MediaStream:class {getTracks(){return [];}},
    setTimeout:(fn,ms)=>{timers.set(ms,fn);return ms;},clearTimeout:ms=>timers.delete(ms),
    setInterval(){},clearInterval(){},performance:{now:()=>9000},now:()=>9000,
    fetch:async()=>({ok,json:async()=>({viewer:'private-viewer',answer,...result}),
      headers:tailIP===undefined?undefined:{get:name=>name==='X-VeoVeo-Tailnet-IPv4'?tailIP:null}}),
    t:en=>en,esc:String,cam:()=>c,players,liveFailures,recentFeed:new Map(),
    demo:false,pref:()=>null,state:{webrtc:true,settings:{},storage:{available:true}},
    document:{hidden:false},$:()=>({}),liveProfiles:()=>[],describeStream:()=>'',dot:()=>'',
    icon:()=>'',timeOf:()=>'',qualityName:()=>'',locale:()=>'en',
  });
  for(const script of scripts)script.runInContext(ctx);
  const failures=vm.runInContext('rtcFailures',ctx);
  const start=async()=>{
    const p={c,base:null,quality:'main',delivery:'rtc',engine:'WebRTC',video:{}};
    players[0]=p;
    ctx.openPeer(p,()=>{},reason=>{
      // Mirror live.js fallback order. The next HLS player has no peer.
      const failure={engine:'WebRTC',reason,stamp:8999};
      failures.set(c.id,failure);
      liveFailures.set(c.id,failure);
      p.closePeer();
      players[0]={...p,ice:undefined,delivery:'picture',engine:'Native HLS',ready:true,frameAt:8900};
    });
    await flush();
    return p;
  };
  const panel=()=>{const el={};ctx.drawDiagnostics(el);return el.innerHTML;};
  const tick=async ms=>{timers.get(ms)();await flush();};
  return {ctx,start,p:await start(),panel,tick,failure:()=>failures.get(c.id)};
}

test('Tailscale rewrites only host UDP 8189 for RTP, preserving media, ICE and DTLS',()=>{
  const ctx=vm.createContext({});
  scripts[0].runInContext(ctx);
  const ip='100.64.17.2';
  const media=['v=0','m=video 9 UDP/TLS/RTP/SAVPF 96','a=ice-ufrag:example','a=ice-pwd:example',
    'a=fingerprint:sha-256 AA:BB','a=rtpmap:96 H264/90000'];
  const candidates=[
    'a=candidate:1 1 UDP 100 192.0.2.9 8189 typ host generation 0',
    'a=candidate:2 1 tcp 99 192.0.2.9 8189 typ host tcptype passive',
    'a=candidate:3 2 udp 98 192.0.2.9 8189 typ host',
    'a=candidate:4 1 udp 97 192.0.2.9 8889 typ host',
    'a=candidate:5 1 udp 96 192.0.2.9 8189 typ srflx raddr 192.0.2.8 rport 8189',
  ];
  const audio=['a=end-of-candidates','m=audio 9 UDP/TLS/RTP/SAVPF 111','a=rtpmap:111 opus/48000/2'];
  const last='a=candidate:6 1 udp 95 2001:db8::1 8189 typ host';
  const sdp=[...media,...candidates,...audio,last,''].join('\n');
  assert.equal(ctx.tailnetAnswer(sdp,null),sdp);
  assert.equal(ctx.tailnetAnswer(sdp,undefined),sdp);
  assert.equal(ctx.tailnetAnswer(sdp,ip),
    [...media,candidates[0].replace('192.0.2.9',ip),...audio,last.replace('2001:db8::1',ip),''].join('\r\n'));
  assert.throws(()=>ctx.tailnetAnswer([...media,...candidates.slice(1)].join('\r\n'),ip),/No WebRTC endpoint/);
});

test('Tailscale rejects malformed and non-tailnet IPv4 destinations before applying SDP',async()=>{
  const ctx=vm.createContext({});
  scripts[0].runInContext(ctx);
  for(const ip of ['100.64.0.1','100.127.255.254'])
    assert.equal(ctx.tailnetAnswer(answer,ip),answer.replace('192.0.2.9',ip));
  for(const ip of ['', '192.0.2.9','100.63.255.255','100.128.0.0','100.64.01.2','100.74.0.256',
      '100.64.0','100.70.1.1:8189','100.64.1.2\r\na=sendrecv','::1'])
    assert.throws(()=>ctx.tailnetAnswer(answer,ip),/Invalid Tailscale endpoint/);
  const s=await session({tailIP:'192.0.2.200'});
  assert.equal(s.ctx.peer.remoteDescription,undefined);
  assert.ok(s.failure());
  assert.doesNotMatch(s.panel()+JSON.stringify(s.failure()),/192\.0\.2|candidate:|private-/);
});

test('current and failed Tailscale sessions report the network without disclosing addresses',async()=>{
  const ip='100.64.17.2';
  const report=new Map([['pair',{type:'candidate-pair',requestsSent:4,responsesReceived:0}]]);
  const s=await session({tailIP:ip,report});
  assert.equal(s.ctx.peer.remoteDescription.sdp,answer.replace('192.0.2.9',ip));
  assert.equal(s.p.ice.tailnet,true);
  assert.match(s.panel(),/WebRTC · Current.*Private network.*Tailscale/);
  await s.tick(3000);
  await s.tick(8500);
  assert.equal(s.failure().ice.tailnet,true);
  assert.match(s.panel(),/Tailscale.*UDP 8189.*VeoVeo.*WebRTC · Last failure.*Private network.*Tailscale/s);
  assert.doesNotMatch(s.panel()+JSON.stringify(s.failure().ice),/100\.64\.17|192\.0\.2|private-|candidate:|recorder’s LAN/);
  assert.match(s.ctx.rtcAdvice({tailnet:true,state:'connected'}),/Tailscale.*one camera/);
  s.ctx.t=(_,es)=>es;
  assert.match(s.panel(),/Tailscale.*UDP 8189.*VeoVeo.*WebRTC · Último fallo.*Red privada.*Tailscale/s);
  assert.match(s.ctx.rtcAdvice({tailnet:true,state:'completed'}),/Tailscale.*una sola cámara/);
  const lan=await session({tailIP:null});
  assert.equal(lan.ctx.peer.remoteDescription.sdp,answer);
  assert.equal(lan.p.ice.tailnet,false);
  assert.doesNotMatch(lan.panel(),/Tailscale/);
  lan.p.closePeer();
});

test('ICE counts survive HLS, without retaining addresses, candidate IDs or SDP',async()=>{
  const report=new Map([
    ['local',{type:'local-candidate',address:'192.0.2.12'}],
    ['remote',{type:'remote-candidate',address:'192.0.2.9'}],
    ['pair',{type:'candidate-pair',requestsSent:4,responsesReceived:0,localCandidateId:'private-id'}],
    ['other',{type:'candidate-pair',requestsSent:3,responsesReceived:0}],
  ]);
  const s=await session({report,result:{source:'recorder'}});
  await s.tick(3000);
  assert.match(s.panel(),/WebRTC · Current.*Recorder relay.*1 \/ 1.*2 · No.*7 \/ 0/);
  await s.tick(8500);
  const old=s.failure().ice;
  assert.equal(old.state,'checking');
  assert.match(s.panel(),/No ICE replies.*Native HLS.*WebRTC · Last failure.*Recorder relay.*7 \/ 0/s);
  assert.doesNotMatch(JSON.stringify(old)+s.panel(),/192\.0\.2|private-|candidate:/);
  s.ctx.t=(_,es)=>es;
  assert.match(s.panel(),/No hubo respuesta ICE.*Retransmisión del grabador/s);
  const next=await s.start();
  next.closePeer();
  assert.equal(s.failure().ice,old);
});

test('selected ICE pair from transport, late stats and a direct camera',async()=>{
  const report=new Map([
    ['pair',{type:'candidate-pair',requestsSent:4,responsesReceived:3}],
    ['transport',{type:'transport',selectedCandidatePairId:'private-id'}],
  ]);
  const s=await session({report,result:{source:'camera'}});
  s.ctx.peer.iceConnectionState='connected';
  s.ctx.peer.oniceconnectionstatechange();
  await s.tick(8000);
  assert.match(s.panel(),/Direct camera.*connected · complete.*1 · Yes.*4 \/ 3/);
  assert.doesNotMatch(s.panel(),/private-id/);
  s.p.closePeer();
  assert.equal(s.failure(),undefined);
});

test('unavailable stats and older responses do not invent paths or packet counts',async()=>{
  const s=await session({local:false});
  await s.tick(3000);
  await s.tick(8500);
  assert.match(s.panel(),/No local candidate reported.*0 \/ 1.*ICE requests \/ replies.*— \/ —/s);
  assert.doesNotMatch(s.panel(),/Recorder relay|Direct camera|No ICE replies/);
  const empty=await session({result:{answer:'v=0',source:'private-other'}});
  await empty.tick(8500);
  assert.match(empty.panel(),/offered no network path/);
  assert.doesNotMatch(empty.panel(),/private-other|Direct camera|Recorder relay/);
});

test('only fixed bridge codes are shown on offer failure',async()=>{
  for(const code of ['publisher_unavailable','media_unavailable','signaling_failed','private-error','__proto__']){
    const s=await session({ok:false,result:{code,error:'private-detail',source:'camera'}});
    assert.doesNotMatch(s.panel(),/private-|Direct camera|__proto__/);
    if(code.startsWith('private')||code==='__proto__'){
      assert.equal(s.failure().reason,'Bridge unavailable');
      assert.equal(s.failure().ice.code,undefined);
    }else{
      assert.equal(s.failure().ice.code,code);
      assert.match(s.panel(),new RegExp(code));
      assert.match(s.failure().reason,/WebRTC/);
    }
  }
});

test('shared feed metrics survive failover without exposing raw stats or RTX traffic',async()=>{
  const video={type:'inbound-rtp',kind:'video',codecId:'h264',packetsReceived:107,packetsLost:3,
    nackCount:8,pliCount:2,keyFramesDecoded:0,framesDecoded:0,framesReceived:20,framesDropped:1,
    freezeCount:0,jitter:.023,framesPerSecond:0,trackIdentifier:'private-track',ssrc:456789};
  const report=new Map([['video',video],['h264',{mimeType:'video/H264'}],
    ['rtx',{mimeType:'video/rtx'}],['resend',{...video,codecId:'rtx',packetsReceived:4}]]);
  const s=await session({report,result:{source:'tap'}});
  s.ctx.peer.iceConnectionState='connected';
  await s.tick(8000);
  assert.match(s.panel(),/WebRTC · Current.*Shared live feed.*107 \/ 3.*20 \/ 0 \/ 1.*0 \/ 0.*8 \/ 2.*0 \/ 23 ms/);
  await s.tick(8500);
  assert.match(s.failure().reason,/Video arrived but did not decode/);
  video.packetsReceived=222;
  assert.match(s.panel(),/WebRTC · Last failure.*Shared live feed.*107 \/ 3/);
  assert.doesNotMatch(JSON.stringify(s.failure().ice)+s.panel(),/private-|trackIdentifier|456789|candidate:/);
});

test('video stats preserve zero, skip missing counters and derive fps from coherent samples',()=>{
  const ctx=vm.createContext({});
  scripts[0].runInContext(ctx);
  const first=ctx.rtcVideoStats({packetsReceived:0,packetsLost:NaN,nackCount:'private-text',
    framesDecoded:12,framesDropped:-5,jitter:Infinity});
  assert.deepEqual({...first},{packetsReceived:0,framesDecoded:12});
  assert.equal(ctx.rtcVideoStats({framesDecoded:152},first,7000).fps,20);
  assert.equal(ctx.rtcVideoStats({framesDecoded:12},first,7000).fps,0);
  assert.equal(ctx.rtcVideoStats({framesDecoded:0},first,7000).fps,undefined);
  assert.equal(ctx.rtcVideoStats({framesDecoded:15},first,20).fps,undefined);
});
