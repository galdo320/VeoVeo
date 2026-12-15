'use strict';
// Only the recorder knows camera addresses. This browser is a receive-only peer.
const rtcBackoff=new Map();
const rtcAvailable=()=>!demo&&state?.webrtc&&typeof RTCPeerConnection==='function';
function wantsRTC(p){
  const c=p.c;
  return rtcAvailable()&&pref('transport')!=='hls'&&p.quality==='main'&&p.base===null&&
    c.enabled!==false&&/^(h264|avc)$/i.test(c.video_codec||c.streams?.main?.video_codec)&&
    !(rtcBackoff.get(c.id)>performance.now());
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
  let closed=false, timer, viewer, disconnected, checking=false;
  const closeViewer=key=>fetch('/api/'+path,{method:'POST',keepalive:true,
    headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'close',viewer:key})}).catch(()=>{});
  const deadline=setTimeout(()=>{if(!p.ready)fail();},8500);
  p.closePeer=()=>{
    if(closed)return;
    closed=true;
    clearTimeout(deadline);clearInterval(timer);clearTimeout(disconnected);
    abort.abort();
    pc.close();
    stream.getTracks().forEach(track=>track.stop());
    p.video.srcObject=null;
    if(viewer)closeViewer(viewer);
  };
  pc.ontrack=({track})=>{
    if(closed)return;
    stream.addTrack(track);
    if(track.kind==='audio')p.audioCodec='Opus';
    track.onended=()=>{if(!closed)fail();};
    if(!p.video.srcObject)p.video.srcObject=stream;
    if(stream.getVideoTracks().length)play();
  };
  pc.onconnectionstatechange=()=>{
    clearTimeout(disconnected);
    if(closed)return;
    if(['failed','closed'].includes(pc.connectionState))fail();
    else if(pc.connectionState==='disconnected')disconnected=setTimeout(()=>{if(!closed)fail();},3000);
  };
  const audio=p.c.audio&&p.c.audio_codec;
  pc.addTransceiver('video',{direction:'recvonly'});
  if(audio)pc.addTransceiver('audio',{direction:'recvonly'});
  async function connect(){
    await pc.setLocalDescription(await pc.createOffer());
    if(closed)return;
    const response=await fetch('/api/'+path,{method:'POST',cache:'no-store',signal:abort.signal,
      headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'offer',offer:pc.localDescription.sdp})});
    if(!response.ok)throw Error('RTC');
    const result=await response.json();
    viewer=result.viewer;
    if(closed){closeViewer(viewer);return;}
    await pc.setRemoteDescription({type:'answer',sdp:result.answer});
    if(closed)return;
    if(audio&&!stream.getAudioTracks().length)throw Error('audio');
    const check=async()=>{
      if(closed||checking)return;
      checking=true;
      try{
        await api(path,{action:'renew',viewer});
        if(closed)return;
        const stats=await pc.getStats();
        stats.forEach(v=>{
          if(v.type==='candidate-pair'&&v.nominated&&v.currentRoundTripTime!=null)p.rttMs=Math.round(v.currentRoundTripTime*1000);
          if(v.type==='inbound-rtp'&&v.kind==='video'&&v.jitterBufferEmittedCount)
            p.jitterMs=Math.round(v.jitterBufferDelay*1000/v.jitterBufferEmittedCount);
        });
      }catch{if(!closed)fail();}
      finally{checking=false;}
    };
    timer=setInterval(check,7000);
  }
  connect().catch(()=>{if(!closed)fail();});
}
