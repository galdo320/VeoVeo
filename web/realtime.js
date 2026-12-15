'use strict';
// Only the recorder knows camera addresses. This browser is a receive-only peer.
const rtcBackoff=new Map();
const rtcFailures=new Map();
const rtcAvailable=()=>!demo&&state?.webrtc&&typeof RTCPeerConnection==='function';
function rtcEligible(p){
  const c=p.c;
  return rtcAvailable()&&pref('transport')!=='hls'&&p.quality==='main'&&p.base===null&&
    c.enabled!==false&&/^(h264|avc)$/i.test(c.video_codec||c.streams?.main?.video_codec);
}
function wantsRTC(p){
  return rtcEligible(p)&&!(rtcBackoff.get(p.c.id)>performance.now());
}
function transportSetting(){
  if(demo)return '';
  const enabled=rtcAvailable();
  const label=t('Live video on this device','Video en vivo en este dispositivo');
  const hint=!state.webrtc?t('HLS is active. Check that the recorder is running the full VeoVeo project with WebRTC enabled.',
    'HLS activo. Comprueba que el proyecto de VeoVeo esté completo y tenga WebRTC activado.'):
    !enabled?t('This browser can use HLS.','Este navegador puede usar HLS.'):
    t('WebRTC uses the main H.264 stream on your local network. HLS takes over if needed.',
      'WebRTC usa el flujo H.264 principal en la red local. Si hace falta, cambia a HLS.');
  return '<div class="transportSetting"><label>'+label+'<select id="transport" '+(enabled?'':'disabled')+'>'+
    optionsHtml([['auto',t('Automatic · WebRTC first','Automático · Preferir WebRTC')],['hls',t('Standard · HLS','Estándar · HLS')]],
      !enabled||pref('transport')==='hls'?'hls':'auto')+'</select></label><p>'+hint+'</p></div>';
}
function openPeer(p,play,fail){
  const pc=new RTCPeerConnection({iceServers:[],bundlePolicy:'max-bundle'});
  const stream=new MediaStream(), path='cameras/'+p.c.id+'/webrtc';
  const abort=new AbortController();
  const audio=p.c.audio&&p.c.audio_codec;
  let closed=false, timer, viewer, disconnected, checking=false, started=false, statsTimer;
  let stage=t('Could not create the WebRTC offer','No se pudo crear la oferta WebRTC');
  const closeViewer=key=>fetch('/api/'+path,{method:'POST',keepalive:true,
    headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'close',viewer:key})}).catch(()=>{});
  // Never expose SDP, peer addresses or exceptions in the diagnostics panel.
  // An optional stats report must not block the next lease renewal.
  async function sample(){
    try{
      const stats=await pc.getStats();
      if(closed)return;
      stats.forEach(v=>{
        if(v.type==='candidate-pair'&&v.nominated&&v.currentRoundTripTime!=null)
          p.rttMs=Math.round(v.currentRoundTripTime*1000);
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
          p.videoPackets=v.packetsReceived;
          p.decodedFrames=v.framesDecoded;
          if(v.jitterBufferEmittedCount&&Number.isFinite(v.jitterBufferDelay))
            p.jitterMs=Math.round(v.jitterBufferDelay*1000/v.jitterBufferEmittedCount);
        }
      });
    }catch{/* Playback can continue even when statistics are unavailable. */}
  }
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
    closed=true;
    clearTimeout(deadline);clearInterval(timer);clearTimeout(disconnected);clearTimeout(statsTimer);
    abort.abort();
    pc.close();
    stream.getTracks().forEach(track=>track.stop());
    p.video.srcObject=null;
    if(viewer)closeViewer(viewer);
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
      headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'offer',offer:pc.localDescription.sdp})});
    if(!response.ok)throw Error('RTC');
    const result=await response.json();
    viewer=result.viewer;
    if(closed){closeViewer(viewer);return;}
    stage=t('Browser rejected the media format','El navegador rechazó el formato multimedia');
    await pc.setRemoteDescription({type:'answer',sdp:result.answer});
    if(closed)return;
    statsTimer=setTimeout(()=>{if(!closed)sample();},3000);
    const check=async()=>{
      if(closed||checking)return;
      checking=true;
      try{
        await api(path,{action:'renew',viewer});
        if(!closed)sample();
      }catch{if(!closed)fail(t('WebRTC session ended','La sesión WebRTC terminó'));}
      finally{checking=false;}
    };
    timer=setInterval(check,7000);
  }
  connect().catch(()=>{if(!closed)fail(stage);});
}
