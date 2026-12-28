// Run with node --test testlab/rtc_tracks.test.js. No browser, network or camera required.
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const vm = require('node:vm');

const player = new vm.Script(readFileSync(join(__dirname, '../web/realtime.js'), 'utf8'),
  {filename: 'web/realtime.js'});
const flush = () => new Promise(resolve => setImmediate(resolve));

// Give each peer its own clock. Drain promise continuations between callbacks,
// just as the browser would between signaling, track and timer events.
function clock() {
  let now = 0;
  const pending = new Set();
  function schedule(fn, delay, repeat = false) {
    const task = {fn, at: now + delay, repeat: repeat ? delay : 0};
    pending.add(task);
    return task;
  }
  return {
    timers: {
      performance: {now: () => now},
      setTimeout: schedule,
      setInterval: (fn, delay) => schedule(fn, delay, true),
      clearTimeout: task => pending.delete(task),
      clearInterval: task => pending.delete(task),
    },
    async advance(ms) {
      const end = now + ms;
      for (;;) {
        const next = [...pending].sort((a, b) => a.at - b.at)[0];
        if (!next || next.at > end) break;
        now = next.at;
        if (next.repeat) next.at += next.repeat;
        else pending.delete(next);
        next.fn();
        await flush();
      }
      now = end;
    },
  };
}

async function connect(t, {tracks = ['video', 'audio'], audio = true, failStats = false, holdRenewal = false} = {}) {
  const {timers, advance} = clock();
  const p = {c: {id: 'gate', audio, audio_codec: 'aac'}, video: {srcObject: null}, ready: false};
  const result = {p, advance, failures: [], plays: 0, renewals: 0, stats: 0, document: {hidden:false}};
  class Stream {
    tracks = [];
    addTrack(track) { this.tracks.push(track); }
    getTracks() { return this.tracks; }
    getVideoTracks() { return this.tracks.filter(t => t.kind === 'video'); }
    getAudioTracks() { return this.tracks.filter(t => t.kind === 'audio'); }
  }
  class Peer {
    connectionState = 'connected';
    iceConnectionState = 'connected';
    constructor() {
      result.setConnection=state=>{this.connectionState=state;this.onconnectionstatechange();};
      result.emit = kind => this.ontrack?.({track: {kind, readyState: 'live', stop() {}}});
    }
    addTransceiver() {}
    async createOffer() { return {type: 'offer', sdp: 'mock'}; }
    async setLocalDescription(description) { this.localDescription = description; }
    async setRemoteDescription(description) {
      this.remoteDescription = description;
      tracks.forEach(result.emit);
    }
    async getStats() {
      result.stats++;
      if (failStats) throw Error('Stats unavailable');
      return result.report||new Map();
    }
    close() { this.connectionState = 'closed'; }
  }
  const context = vm.createContext({
    ...timers, AbortController, RTCPeerConnection: Peer, MediaStream: Stream,
    document:result.document, Date:{now:timers.performance.now},
    t: english => english,
    fetch: async () => ({ok: true, status: 200, json: async () => ({answer: 'mock', viewer: 'mock'})}),
    api: async () => {
      result.renewals++;
      if (result.ended) throw Object.assign(Error('Lease ended'),{code:'ended'});
      if (result.noNetwork) throw TypeError('Network error');
      if (result.rejectRenewal) throw Error('Lease unavailable');
      return {ok: true};
    },
  });
  if (holdRenewal) {
    const listener={addEventListener(){}};
    const http=vm.createContext({
      ...timers, AbortController, URLSearchParams, window:{}, navigator:{language:'en'},
      location:{protocol:'http:',search:''}, document:{querySelector:()=>listener}, matchMedia:()=>listener,
      fetch:async (path,{body,signal})=>{
        if (JSON.parse(body).action==='renew'&&++result.renewals===1) {
          result.waiting=signal;
          const held=()=>new Promise((_,reject)=>signal.addEventListener('abort',()=>reject(signal.reason)));
          return holdRenewal==='headers'?held():{ok:true,json:held};
        }
        return {ok:true,json:async()=>({ok:true})};
      },
    });
    vm.runInContext(readFileSync(join(__dirname,'../web/core.js'),'utf8'),http);
    context.api=http.api;
  }
  player.runInContext(context);
  context.openPeer(p, () => {
    result.plays++;
    p.ready = true;
  }, reason => {
    result.failures.push(reason);
    p.closePeer();
  });
  t.after(() => p.closePeer());
  await flush();
  return result;
}

test('an audio track arriving after the answer joins the playing video', async t => {
  const s = await connect(t, {tracks: ['video']});
  await s.advance(100);
  assert.deepEqual(s.failures, []);
  const stream = s.p.video.srcObject;
  s.emit('audio');
  await s.advance(9000);
  assert.deepEqual(s.failures, []);
  assert.equal(s.p.video.srcObject, stream);
  assert.equal(stream.getAudioTracks().length, 1);
  assert.equal(s.plays, 1);
});

test('video and audio delivered together start the player only once', async t => {
  const s = await connect(t);
  assert.deepEqual(s.failures, []);
  assert.equal(s.plays, 1);
  assert.equal(s.p.video.srcObject.getTracks().length, 2);
});

test('incoming audio reports the negotiated codec and interval energy, including silence', async t => {
  const s = await connect(t);
  assert.equal(s.p.audioCodec, undefined);
  const rx={type:'inbound-rtp',kind:'audio',codecId:'codec',packetsReceived:123,totalAudioEnergy:.03,totalSamplesDuration:3};
  s.report=new Map([['rx',rx],['codec',{type:'codec',mimeType:'audio/opus'}]]);
  await s.advance(3100);
  assert.equal(s.p.audioPackets,123);
  assert.equal(s.p.audioCodec,'Opus');
  assert.equal(s.p.signalDb,-20);
  rx.totalSamplesDuration=5;
  rx.packetsReceived+=100;
  await s.advance(2000);
  assert.equal(s.p.signalDb,-Infinity);
  await s.advance(2000);
  assert.equal(s.p.signalDb,null);
});

test('missing requested audio causes one explained fallback at the startup deadline', async t => {
  const s = await connect(t, {tracks: ['video']});
  await s.advance(8499);
  assert.deepEqual(s.failures, []);
  await s.advance(1);
  assert.equal(s.failures.length, 1);
  assert.match(s.failures[0], /audio|sound/i);
  s.emit('audio');
  await s.advance(9000);
  assert.equal(s.p.video.srcObject, null);
  assert.equal(s.failures.length, 1);
});

test('a camera with audio disabled needs only video', async t => {
  const s = await connect(t, {audio: false, tracks: ['video']});
  await s.advance(9000);
  assert.deepEqual(s.failures, []);
  assert.equal(s.plays, 1);
});

test('silence with fresh packets stays connected, a stalled audio feed recovers',async t=>{
  const s=await connect(t);
  const track={type:'inbound-rtp',kind:'audio',packetsReceived:5,totalAudioEnergy:0,totalSamplesDuration:1};
  s.report=new Map([['rx',track]]);
  await s.advance(3000);
  for(let i=0;i<14;i++){
    track.packetsReceived+=100;
    track.totalSamplesDuration+=2;
    await s.advance(2000);
  }
  assert.equal(s.p.signalDb,-Infinity);
  assert.deepEqual(s.failures,[]);
  assert.equal(s.renewals,4);
  await s.advance(5999);
  assert.deepEqual(s.failures,[]);
  await s.advance(1);
  assert.deepEqual(s.failures,['Audio stalled']);
  await s.advance(10000);
  assert.deepEqual(s.failures,['Audio stalled']);
});


test('audio loss on the shared stream keeps the same video and lease until packets resume',async t=>{
  for(const missing of ['stopped','ended','absent','never']){
    const s=await connect(t,missing==='absent'?{tracks:['video']}:{});
    const stream=s.p.video.srcObject;
    s.p.ice.source='tap';
    const rx={type:'inbound-rtp',kind:'audio',packetsReceived:missing==='never'?0:50};
    if(missing!=='absent')s.report=new Map([['rx',rx]]);
    if(missing==='ended'){
      const track=stream.getAudioTracks()[0];
      track.readyState='ended';
      track.onended();
    }
    await s.advance(15000);
    assert.deepEqual(s.failures,[],missing);
    assert.match(s.p.audioProblem,/audio/i);
    assert.equal(s.renewals,2);
    assert.equal(s.p.video.srcObject,stream);
    if(missing==='ended'||missing==='absent')s.emit('audio');
    rx.packetsReceived+=50;
    s.report=new Map([['rx',rx]]);
    await s.advance(2000);
    assert.ok(!s.p.audioProblem);
    assert.equal(s.p.video.srcObject,stream);
    stream.getVideoTracks()[0].onended();
    assert.deepEqual(s.failures,['Video ended']);
  }
});

test('a background interval never counts as an audio outage',async t=>{
  const s=await connect(t);
  const rx={type:'inbound-rtp',kind:'audio',packetsReceived:5};
  s.report=new Map([['rx',rx]]);
  await s.advance(3000);
  s.document.hidden=true;
  await s.advance(11000);
  s.document.hidden=false;
  s.p.resumedAt=14000;
  await s.advance(2000);
  rx.packetsReceived+=100;
  await s.advance(4000);
  assert.deepEqual(s.failures,[]);
});

test('a transient lease failure retries without replacing either track',async t=>{
  const s=await connect(t);
  const stream=s.p.video.srcObject;
  s.rejectRenewal=true;
  await s.advance(7000);
  assert.equal(s.renewals,1);
  assert.deepEqual(s.failures,[]);
  s.rejectRenewal=false;
  await s.advance(750);
  assert.equal(s.renewals,2);
  assert.equal(s.p.video.srcObject,stream);
  assert.equal(s.plays,1);
  assert.deepEqual(s.failures,[]);
});

test('two failed HTTP renewals do not tear down moving video and audio',async t=>{
  const s=await connect(t);
  const stream=s.p.video.srcObject;
  s.noNetwork=true;
  await s.advance(7000);
  s.p.frameAt=7500;
  await s.advance(750);
  assert.equal(s.renewals,2);
  assert.deepEqual(s.failures,[]);
  s.noNetwork=false;
  await s.advance(1500);
  assert.equal(s.renewals,3);
  assert.equal(s.p.video.srcObject,stream);
  assert.equal(s.plays,1);
  assert.deepEqual(s.failures,[]);
});

test('live recovery shown between failed renewals keeps the same peer only while it advances',async t=>{
  const s=await connect(t);
  const stream=s.p.video.srcObject;
  s.noNetwork=true;
  s.p.frameAt=6500;
  await s.advance(7000);
  s.p.livePictureAt=7400;
  await s.advance(750);
  assert.equal(s.renewals,2);
  assert.deepEqual(s.failures,[]);
  assert.equal(s.p.video.srcObject,stream);
  assert.equal(s.p.frameAt,6500);
  // A pending request and a stale image prove no further progress.
  await s.advance(1500);
  assert.equal(s.renewals,3);
  assert.deepEqual(s.failures,['WebRTC session ended']);
});

test('a network retry needs fresh video and cannot extend an expired lease',async t=>{
  const stalled=await connect(t);
  stalled.noNetwork=true;
  stalled.p.frameAt=6999;
  await stalled.advance(7750);
  assert.deepEqual(stalled.failures,['WebRTC session ended']);
  const moving=await connect(t);
  moving.noNetwork=true;
  for(let j=0;j<101;j++){
    moving.p.frameAt=j*250;
    await moving.advance(250);
  }
  assert.equal(moving.p.leaseExpired(),true);
  await moving.advance(1500);
  assert.deepEqual(moving.failures,['WebRTC session ended']);
  assert.ok(moving.renewals<=20);
});

test('a hanging renewal cannot consume the entire lease while pictures advance',async t=>{
  for(const holdRenewal of ['headers','body']){
    const s=await connect(t,{holdRenewal});
    const stream=s.p.video.srcObject;
    await s.advance(7000);
    assert.equal(s.renewals,1);
    s.p.frameAt=7000;
    await s.advance(2999);
    assert.equal(s.waiting.aborted,false);
    await s.advance(1);
    assert.equal(s.waiting.aborted,true);
    s.p.frameAt=10000;
    await s.advance(750);
    assert.equal(s.renewals,2);
    assert.equal(s.p.video.srcObject,stream);
    assert.deepEqual(s.failures,[]);
    assert.equal(s.plays,1);
  }
});

test('a stall just before the heartbeat cannot reset the retry for a frozen picture',async t=>{
  const s=await connect(t);
  s.noNetwork=true;
  await s.advance(6984);
  s.p.frameAt=6983;
  s.p.checkStall();
  await flush();
  await s.advance(16);
  assert.equal(s.renewals,1);
  await s.advance(733);
  s.p.checkStall();
  await flush();
  assert.equal(s.renewals,1);
  await s.advance(1);
  assert.equal(s.renewals,2);
  assert.deepEqual(s.failures,['WebRTC session ended']);
});

test('repeated probes keep the same retry and require another visible frame',async t=>{
  const s=await connect(t);
  const stream=s.p.video.srcObject;
  s.noNetwork=true;
  await s.advance(7000);
  for(let i=1;i<=8;i++){
    await s.advance(250);
    s.p.checkStall();
    s.p.resumeLease();
    await flush();
    assert.equal(s.renewals,i<3?1:2);
    if(i===2)s.p.livePictureAt=7500;
  }
  assert.deepEqual(s.failures,[]);
  assert.equal(s.p.video.srcObject,stream);
  await s.advance(250);
  assert.equal(s.renewals,3);
  assert.deepEqual(s.failures,['WebRTC session ended']);
});

test('a retry skipped while hidden does not block renewal on return',async t=>{
  const s=await connect(t);
  s.noNetwork=true;
  await s.advance(7000);
  s.document.hidden=true;
  await s.advance(17200);
  assert.equal(s.renewals,1);
  s.noNetwork=false;
  s.document.hidden=false;
  s.p.resumeLease();
  await flush();
  await s.advance(2000);
  assert.equal(s.renewals,2);
  assert.equal(s.p.leaseExpired(),false);
  assert.deepEqual(s.failures,[]);
});

test('a foreground return can bring a pending retry forward just before expiry',async t=>{
  const s=await connect(t);
  s.document.hidden=true;
  await s.advance(24400);
  s.document.hidden=false;
  s.noNetwork=true;
  s.p.checkStall();
  await flush();
  s.document.hidden=true;
  await s.advance(300);
  s.document.hidden=false;
  s.noNetwork=false;
  s.p.resumeLease();
  s.p.resumeLease();
  await flush();
  assert.equal(s.renewals,2);
  await s.advance(1000);
  assert.equal(s.renewals,2);
  assert.equal(s.p.leaseExpired(),false);
  assert.deepEqual(s.failures,[]);
});

test('an explicit end wins immediately, including during a transport retry',async t=>{
  for(const clock of ['frameAt','livePictureAt']){
    const s=await connect(t);
    s.noNetwork=true;
    await s.advance(7000);
    s.p[clock]=7100;
    s.ended=true;
    await s.advance(750);
    assert.equal(s.p.publisherEnded,true);
    assert.deepEqual(s.failures,['WebRTC session ended']);
    await s.advance(10000);
    assert.equal(s.renewals,2);
  }
});

test('no video after signaling gives a reason and releases the player', async t => {
  const s = await connect(t, {tracks: ['audio']});
  await s.advance(9000);
  assert.equal(s.failures.length, 1);
  assert.match(s.failures[0], /\S/);
  assert.equal(s.plays, 0);
  assert.equal(s.p.video.srcObject, null);
});

test('a failed stats query leaves playback and lease renewal intact', async t => {
  const s = await connect(t, {failStats: true});
  const stream = s.p.video.srcObject;
  await s.advance(15000);
  assert.ok(s.stats > 0);
  assert.deepEqual(s.failures, []);
  assert.ok(s.renewals >= 2);
  assert.equal(s.p.video.srcObject, stream);
  // A real renewal failure must still switch away from the expired stream.
  s.rejectRenewal = true;
  await s.advance(7000);
  assert.equal(s.failures.length, 1);
  assert.equal(s.p.video.srcObject, null);
});

test('a stall check coalesces outstanding renewals and recognizes a retired publisher',async t=>{
  const s=await connect(t);
  s.p.checkStall();
  s.p.checkStall();
  await flush();
  assert.equal(s.renewals,1);
  assert.deepEqual(s.failures,[]);
  s.ended=true;
  s.p.checkStall();
  await flush();
  assert.deepEqual(s.failures,['WebRTC session ended']);
  assert.equal(s.p.publisherEnded,true);
});

test('only growing video packet counts with no decode progress identify a missing keyframe interval',async t=>{
  const s=await connect(t);
  const video={type:'inbound-rtp',kind:'video',packetsReceived:50,framesDecoded:20};
  const audio={type:'inbound-rtp',kind:'audio',packetsReceived:100};
  const repair={...video,codecId:'rtx'};
  s.report=new Map([['v',video],['a',audio],['r',repair],['rtx',{mimeType:'video/rtx'}]]);
  await s.advance(400);
  s.p.checkStall();
  await flush();
  audio.packetsReceived++;
  repair.packetsReceived+=10;
  await s.advance(600);
  await s.p.sampleRTC();
  assert.equal(s.p.undecodedSince,undefined);
  video.packetsReceived+=100;
  video.framesDecoded+=12;
  await s.advance(600);
  await s.p.sampleRTC();
  assert.equal(s.p.undecodedSince,undefined);
  video.packetsReceived+=100;
  await s.advance(600);
  await s.p.sampleRTC();
  assert.equal(s.p.undecodedSince,1600);
  assert.equal(s.p.ice.video.fps,0);
  assert.equal(s.p.videoPackets,250);
  assert.equal(s.renewals,1);
  assert.deepEqual(s.failures,[]);
});

test('a brief network interruption keeps the peer, a sustained one reconnects promptly',async t=>{
  const s=await connect(t);
  s.setConnection('disconnected');
  await s.advance(1400);
  s.setConnection('connected');
  await s.advance(500);
  assert.deepEqual(s.failures,[]);
  s.setConnection('disconnected');
  await s.advance(1500);
  assert.deepEqual(s.failures,['WebRTC disconnected']);
});

test('a hidden page stops extending the lease and recognizes expiry on return', async t=>{
  const s=await connect(t);
  await s.advance(7100);
  assert.equal(s.renewals,1);
  s.document.hidden=true;
  await s.advance(24899);
  assert.equal(s.p.leaseExpired(),false);
  await s.advance(1);
  assert.equal(s.renewals,1);
  assert.deepEqual(s.failures,[]);
  s.document.hidden=false;
  assert.equal(s.p.leaseExpired(),true);
});

test('a return just before expiry renews once without restarting video', async t=>{
  const s=await connect(t);
  s.document.hidden=true;
  await s.advance(24900);
  assert.equal(s.renewals,0);
  s.document.hidden=false;
  s.p.resumeLease();
  s.p.resumeLease();
  await flush();
  await s.advance(1000);
  assert.equal(s.p.leaseExpired(),false);
  assert.equal(s.renewals,1);
  assert.equal(s.plays,1);
  assert.deepEqual(s.failures,[]);
});
