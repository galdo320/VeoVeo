'use strict';
// Only the recorder knows camera addresses. This browser is a receive-only peer.
const rtcBackoff=new Map();
const rtcFailures=new Map();
function frameAdvanced(p,meta){
  // WebKit can report mediaTime = 0 for an entire live MediaStream.
  // Count actual presentations, never a timer or inbound packet activity.
  const presented=p.delivery==='rtc'&&Number.isFinite(meta.presentedFrames);
  const advanced=meta.mediaTime!==p.mediaTime||
    (presented&&meta.presentedFrames!==p.presentedFrames);
  p.mediaTime=meta.mediaTime;
  if(presented)p.presentedFrames=meta.presentedFrames;
  return advanced;
}
function retryFromRecorder(p){
  // This is called only on failure. A camera can stall long after decoding
  // its first frames. A lease failure can also precede the next stats sample.
  // The server checks freshness because the last /state may be out of date.
  if(p.recovery.recorderOnce||p.ice?.source==='recorder')return false;
  if(!p.c.live?.picture&&!p.c.recording)return false;
  return p.ice?.source==='camera'||p.ice?.source==='tap'||
    ['source_unavailable','publisher_unavailable','media_unavailable'].includes(p.ice?.code);
}
const rtcAvailable=()=>!demo&&state?.webrtc&&typeof RTCPeerConnection==='function';
function rtcEligible(p){
  const c=p.c;
  return rtcAvailable()&&pref('transport')!=='hls'&&p.quality==='main'&&p.base===null&&
    c.enabled!==false&&/^(h264|avc)$/i.test(c.video_codec||c.streams?.main?.video_codec);
}
function wantsRTC(p){
  return rtcEligible(p)&&!(rtcBackoff.get(p.c.id)>performance.now());
}
// Keep only numeric video counters for the most recent sample. A stats
// object can contain peer addresses, track names and browser identifiers.
function rtcVideoStats(v,previous,elapsed){
  const counters={};
  for(const key of ['packetsReceived','packetsLost','framesReceived','framesDecoded',
      'framesDropped','freezeCount','nackCount','pliCount','keyFramesDecoded']){
    if(Number.isSafeInteger(v[key])&&(v[key]>=0||key==='packetsLost'))counters[key]=v[key];
  }
  if(Number.isFinite(v.jitter)&&v.jitter>=0)counters.jitterMs=Math.round(v.jitter*1000);
  const delta=counters.framesDecoded-previous?.framesDecoded;
  // Older web engines omit framesPerSecond. Approximate it only when
  // two valid reports are separated by a meaningful interval.
  const fps=Number.isFinite(v.framesPerSecond)&&v.framesPerSecond>=0?v.framesPerSecond:
    elapsed>=500&&delta>=0?1000*delta/elapsed:null;
  if(Number.isFinite(fps))counters.fps=Math.round(fps*10)/10;
  return counters;
}
function transportSetting(){
  if(demo)return '';
  const enabled=rtcAvailable();
  const label=t('Live video on this device','Video en vivo en este dispositivo');
  const hint=!state.webrtc?t('HLS is active. Check that the recorder is running the full VeoVeo project with WebRTC enabled.',
    'HLS activo. Comprueba que el proyecto de VeoVeo esté completo y tenga WebRTC activado.'):
    !enabled?t('This browser can use HLS.','Este navegador puede usar HLS.'):
    t('WebRTC uses the live H.264 feed shared with the recorder when available. If live video fails, it can use the recorder’s recent segments. HLS is the last fallback.',
      'WebRTC usa la señal H.264 en vivo compartida con el grabador cuando está disponible. Si falla, puede usar los segmentos recientes del grabador. HLS es el último recurso.');
  return '<div class="transportSetting"><label>'+label+'<select id="transport" '+(enabled?'':'disabled')+'>'+
    optionsHtml([['auto',t('Automatic · WebRTC first','Automático · Preferir WebRTC')],['hls',t('Standard · HLS','Estándar · HLS')]],
      !enabled||pref('transport')==='hls'?'hls':'auto')+'</select></label><p>'+hint+'</p></div>';
}
function openPeer(p,play,fail){
  const pc=new RTCPeerConnection({iceServers:[],bundlePolicy:'max-bundle'});
  const stream=new MediaStream(), path='cameras/'+p.c.id+'/webrtc';
  const abort=new AbortController();
  const audio=p.c.audio&&p.c.audio_codec;
  const previous=rtcFailures.get(p.c.id);
  const ice=p.ice={local:null,remote:null};
  let closed=false, timer, viewer, disconnected, checking=false, started=false, statsTimer;
  // Match the server's 25 s lease. Wall time keeps advancing while mobile
  // browsers suspend their timers and performance clock.
  let renewedAt, lastVideoSample;
  p.leaseExpired=()=>viewer&&Date.now()-renewedAt>=25000;
  let stage=t('Could not create the WebRTC offer','No se pudo crear la oferta WebRTC');
  const closeViewer=key=>fetch('/api/'+path,{method:'POST',keepalive:true,
    headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'close',viewer:key})}).catch(()=>{});
  // Never expose SDP, peer addresses or exceptions in the diagnostics panel.
  function iceState(){
    if(closed)return;
    ice.state=['new','checking','connected','completed','failed','disconnected','closed'].includes(pc.iceConnectionState)?pc.iceConnectionState:null;
    ice.gathering=['new','gathering','complete'].includes(pc.iceGatheringState)?pc.iceGatheringState:null;
    if(ice.gathering==='complete')ice.local??=0;
  }
  let gathered=0;
  pc.onicecandidate=e=>{
    if(!closed&&e.candidate?.candidate)ice.local=Math.max(ice.local||0,++gathered);
  };
  pc.onicegatheringstatechange=pc.oniceconnectionstatechange=iceState;
  iceState();
  // An optional stats report must not block the next lease renewal.
  async function sample(){
    try{
      const stats=await pc.getStats();
      if(closed)return;
      iceState();
      let local=0,remote=0,pairs=0,requests=null,responses=null,selected=false;
      stats.forEach(v=>{
        if(v.type==='local-candidate')local++;
        if(v.type==='remote-candidate')remote++;
        if(v.type==='transport'&&v.selectedCandidatePairId)selected=true;
        if(v.type==='candidate-pair'){
          pairs++;
          if(Number.isFinite(v.requestsSent))requests=(requests??0)+v.requestsSent;
          if(Number.isFinite(v.responsesReceived))responses=(responses??0)+v.responsesReceived;
          if(v.nominated&&v.state==='succeeded')selected=true;
          if(v.nominated&&v.currentRoundTripTime!=null)p.rttMs=Math.round(v.currentRoundTripTime*1000);
        }
        if(v.type!=='inbound-rtp')return;
        if((v.kind||v.mediaType)==='audio'){
          p.audioPackets=v.packetsReceived;
          const codec=stats.get(v.codecId)?.mimeType?.toLowerCase();
          if(codec==='audio/opus')p.audioCodec='Opus';
          // Use only interval energy counters. Never sample or store the audio itself.
          const energy=v.totalAudioEnergy, seconds=v.totalSamplesDuration;
          if(Number.isFinite(energy)&&Number.isFinite(seconds)){
            const dt=seconds-(p.audioSeconds??0),delta=energy-(p.audioEnergy??0);
            p.signalDb=dt>0&&delta>=0?(delta===0?-Infinity:10*Math.log10(delta/dt)):null;
            p.audioEnergy=energy;
            p.audioSeconds=seconds;
          }
        }
        if((v.kind||v.mediaType)==='video'){
          if(/^video\/(rtx|red|ulpfec|flexfec)/i.test(stats.get(v.codecId)?.mimeType))return;
          const stamp=performance.now();
          ice.video=rtcVideoStats(v,ice.video,stamp-lastVideoSample);
          lastVideoSample=stamp;
          p.videoPackets=ice.video.packetsReceived;
          p.decodedFrames=ice.video.framesDecoded;
          if(v.jitterBufferEmittedCount&&Number.isFinite(v.jitterBufferDelay))
            p.jitterMs=Math.round(v.jitterBufferDelay*1000/v.jitterBufferEmittedCount);
        }
      });
      if(local)ice.local=Math.max(ice.local||0,local);
      if(remote)ice.remote=Math.max(ice.remote||0,remote);
      if(pairs||selected)Object.assign(ice,{pairs,requests,responses,selected});
    }catch{/* Playback can continue even when statistics are unavailable. */}
  }
  // A delayed offer may leave less than three seconds for the first stats poll.
  const lateSample=setTimeout(()=>{if(!closed&&viewer&&!p.ready)sample();},8000);
  const deadline=setTimeout(()=>{
    if(closed)return;
    if(!p.ready){
      if(!viewer)return fail(t('No answer from the bridge','El puente no respondió'));
      if(pc.connectionState!=='connected'&&!['connected','completed'].includes(pc.iceConnectionState))
        return fail(t('No WebRTC connection to the LAN bridge','Sin conexión WebRTC al puente local'));
      if(p.videoPackets===0)return fail(t('No video packets received','No se recibieron paquetes de video'));
      if(p.videoPackets>0&&p.decodedFrames===0)return fail(t('Video arrived but did not decode','Llegó video pero no se pudo decodificar'));
      return fail(t('First frame timeout','Demora del primer cuadro'));
    }
    if(audio&&!stream.getAudioTracks().length)
      fail(t('Audio track missing','Falta la pista de audio'));
  },8500);
  p.closePeer=()=>{
    if(closed)return;
    iceState();
    // Keep the reason for switching to the recorder or to HLS.
    const failure=rtcFailures.get(p.c.id);
    if(failure&&failure!==previous)failure.ice={...ice};
    closed=true;
    clearTimeout(lateSample);
    clearTimeout(deadline);clearInterval(timer);clearTimeout(disconnected);clearTimeout(statsTimer);
    abort.abort();
    pc.close();
    stream.getTracks().forEach(track=>track.stop());
    p.video.srcObject=null;
    if(viewer)return closeViewer(viewer);
  };
  pc.ontrack=({track})=>{
    if(closed)return;
    stream.addTrack(track);
    if(track.kind==='audio')p.hasAudioTrack=true;
    track.onended=()=>{if(!closed)fail(track.kind==='audio'?t('Audio ended','El audio terminó'):t('Video ended','El video terminó'));};
    // Track events may arrive in either order, even after setRemoteDescription.
    // Attach the stream once. A late audio track joins the same element.
    if(!started&&stream.getVideoTracks().length){
      started=true;
      p.video.srcObject=stream;
      play();
    }
  };
  pc.onconnectionstatechange=()=>{
    clearTimeout(disconnected);
    if(closed)return;
    if(['failed','closed'].includes(pc.connectionState))fail(t('WebRTC connection failed','Falló la conexión WebRTC'));
    else if(pc.connectionState==='disconnected')disconnected=setTimeout(()=>{
      if(!closed)fail(t('WebRTC disconnected','WebRTC se desconectó'));
    },3000);
  };
  pc.addTransceiver('video',{direction:'recvonly'});
  if(audio)pc.addTransceiver('audio',{direction:'recvonly'});
  async function connect(){
    await pc.setLocalDescription(await pc.createOffer());
    if(closed)return;
    stage=t('Bridge unavailable','Puente no disponible');
    const response=await fetch('/api/'+path,{method:'POST',cache:'no-store',signal:abort.signal,
      headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'offer',offer:pc.localDescription.sdp,source:p.recovery?.recorderOnce?'recorder':undefined})});
    const result=await response.json();
    if(!response.ok){
      switch(result?.code){
        case 'source_unavailable':
          stage=t('WebRTC source unavailable','Fuente WebRTC no disponible');break;
        case 'publisher_unavailable':
          stage=t('WebRTC publisher unavailable','Emisor WebRTC no disponible');break;
        case 'media_unavailable':
          stage=t('WebRTC media unavailable','Flujo WebRTC no disponible');break;
        case 'signaling_failed':
          stage=t('WebRTC signaling failed','Falló la señalización WebRTC');break;
        default:throw Error('RTC');
      }
      ice.code=result.code;
      throw Error('RTC');
    }
    viewer=result.viewer;
    renewedAt=Date.now();
    if(closed){closeViewer(viewer);return;}
    if(['camera','tap','recorder'].includes(result.source))ice.source=result.source;
    stage=t('Browser rejected the media format','El navegador rechazó el formato multimedia');
    await pc.setRemoteDescription({type:'answer',sdp:result.answer});
    if(closed)return;
    ice.remote=(result.answer.match(/^a=candidate:/gm)||[]).length;
    iceState();
    statsTimer=setTimeout(()=>{if(!closed)sample();},3000);
    const check=async()=>{
      if(closed||checking||document.hidden)return;
      checking=true;
      try{
        await api(path,{action:'renew',viewer});
        renewedAt=Date.now();
        if(!closed)sample();
      }catch{if(!closed)fail(t('WebRTC session ended','La sesión WebRTC terminó'));}
      finally{checking=false;}
    };
    // A return just before expiry cannot wait for the next periodic tick.
    p.resumeLease=()=>{if(Date.now()-renewedAt>=7000)check();};
    timer=setInterval(check,7000);
  }
  connect().catch(()=>{if(!closed)fail(stage);});
}
