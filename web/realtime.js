'use strict';
// Only the recorder knows camera addresses. This browser is a receive-only peer.
const rtcBackoff=new Map();
const rtcFailures=new Map();
// Start a four-camera grid together. Pace requests slightly so a larger
// wall or a reconnect storm cannot launch every decoder at once.
const rtcQueue=new Set();
const rtcStartSlots=4, rtcSpacing=80;
let rtcStarting=0, rtcNext=0, rtcPump=null;
function pumpRTC(){
  if(rtcPump!==null||rtcStarting>=rtcStartSlots||!rtcQueue.size)return;
  rtcPump=setTimeout(()=>{
    rtcPump=null;
    const start=rtcQueue.values().next().value;
    if(!start)return;
    rtcQueue.delete(start);
    rtcStarting++;
    rtcNext=performance.now()+rtcSpacing;
    let done=false;
    const release=()=>{
      if(done)return;
      done=true;
      clearTimeout(limit);
      rtcStarting--;
      pumpRTC();
    };
    const limit=setTimeout(release,4000);
    start(release);
    pumpRTC();
  },Math.max(0,rtcNext-performance.now()));
}
function queueRTC(p,start){
  const launch=release=>{
    p.releaseStart=release;
    start();
  };
  p.releaseStart=()=>rtcQueue.delete(launch);
  rtcQueue.add(launch);
  pumpRTC();
}
function deferRTC(p){
  const tries=p.recovery.rtcTries||0;
  p.recovery.rtcTries=Math.min(4,tries+1);
  rtcBackoff.set(p.c.id,performance.now()+[1200,2400,6000,18000,60000][tries]);
  if(rtcBackoff.size>128)rtcBackoff.delete(rtcBackoff.keys().next().value);
}

// Use the element's output counter when available. A zero total is also
// reported by browsers that do not implement this for a MediaStream.
function displayedRTCFrames(video){
  const q=video.getVideoPlaybackQuality?.();
  return q?.totalVideoFrames>0?Math.max(0,q.totalVideoFrames-(q.droppedVideoFrames||0)):null;
}

// A lifetime mean stays high long after an interruption. Decide from
// independent, consecutive windows with newly released video frames only.
function sampleRTCBuffer(p,report,stamp){
  const count=report.jitterBufferEmittedCount, seconds=report.jitterBufferDelay;
  const prior=p.bufferWindow;
  const reset=()=>{p.slowWindows=0;p.recentBufferMs=null;p.sharedRiseAt=null;};
  if(!Number.isFinite(count)||!Number.isFinite(seconds)||count<=0||seconds<0){
    p.bufferWindow=null;reset();return;
  }
  p.jitterMs=Math.round(seconds*1000/count);
  p.bufferWindow={count,seconds,stamp,id:report.id};
  if(!prior||prior.id!==report.id||prior.count>=count||prior.seconds>seconds||
     stamp-prior.stamp>5000||prior.stamp<(p.resumedAt||0)){
    reset();return;
  }
  // Extra diagnostic polls must not make a two-second stall look sustained.
  if(stamp-prior.stamp<1100){p.bufferWindow=prior;return;}
  const ms=Math.round((seconds-prior.seconds)*1000/(count-prior.count));
  p.recentBufferMs=ms;
  // A decoder holding half a second leaves little time for capture,
  // forwarding and presentation. Require sustained delay, not one burst.
  p.slowWindows=ms>=500 ? Math.min(3,(p.slowWindows||0)+1) : 0;
  if(!p.slowWindows)p.sharedRiseAt=null;
}
let checkingLatency=null;
// Audio and latency repairs share one extra decoder per wall. A healthy
// picture can outlast an audio fault at the source by minutes. Never loop
// through HLS or reopen the camera to resolve a receiver-only problem.
function tryAudioRTC(p,stamp,adopt){
  if(!p.audioProblem||checkingLatency||p.cancelProbe||p.ice?.source!=='tap'||
     !p.ready||p.dead||p.error||document.hidden||ui.seek!==null||!wantsRTC(p)||
     stamp<(p.recovery.audioRetryAt||0))return;
  p.recovery.audioRetryAt=stamp+30000;
  checkingLatency=p;
  probeRTC(p,adopt,false,true);
}
// A brief common rise in the receiver buffers can subside on its own.
// Switching just one decoder then puts that tile hundreds of ms ahead.
// Check recent, visible taps only. An isolated or excessive delay, lost
// sound, a stalled picture or conflicting presentation evidence wins.
function sharedBufferRise(p,stamp,group){
  if(!group||group.length<2||!group.includes(p)||!p.media?.isConnected||p.base!==null)return false;
  let count=0,low=Infinity,high=0;
  for(const q of group){
    if(q.dead||q.error||q.base!==null||!q.media?.isConnected||
       q.delivery!=='rtc'||q.ice?.source!=='tap')continue;
    const seen=stamp-q.frameAt;
    const sampled=stamp-q.bufferWindow?.stamp;
    if(!q.ready||q.audioProblem||!(seen>=0&&seen<320)||
        q.frameAt<(q.resumedAt||0)||!(sampled>=0&&sampled<3200)||
        !(q.slowWindows>=1)||!(q.recentBufferMs>=500&&q.recentBufferMs<=640))return false;
    if(q.wallDelay>680||(Number.isFinite(p.wallDelay)&&Number.isFinite(q.wallDelay)&&
        Math.abs(p.wallDelay-q.wallDelay)>130))return false;
    low=Math.min(low,q.recentBufferMs);
    high=Math.max(high,q.recentBufferMs);
    count++;
  }
  return count>=2&&high-low<=110;
}
function waitingForWall(p,stamp,group){
  if(!sharedBufferRise(p,stamp,group))return false;
  p.sharedRiseAt??=stamp;
  return stamp-p.sharedRiseAt<6500;
}
function tryFresherRTC(p,stamp,adopt,group){
  if(checkingLatency||p.cancelProbe||p.ice?.source!=='tap'||!p.ready||p.dead||p.error||
      !(p.slowWindows>=3)||stamp-(p.bufferWindow?.stamp||0)>4000||
      stamp<(p.recovery.bufferRetryAt||0)||stamp<(p.probeAfter||0)||
      document.hidden||ui.seek!==null||!wantsRTC(p))return;
  if(waitingForWall(p,stamp,group))return;
  p.recovery.bufferRetryAt=stamp+90000;
  checkingLatency=p;
  probeRTC(p,adopt,true);
}

// Leave the current player in place while a muted peer proves it can deliver
// moving video and the requested audio. RTC probes may only join the shared
// feed, never open another connection to the camera.
function probeRTC(current,adopt,latency=false,sound=false){
  const tapOnly=current.delivery==='rtc';
  const replacingDecoder=tapOnly&&current.ice?.source==='tap';
  const video=document.createElement('video');
  video.muted=true;
  video.playsInline=true;
  video.style.opacity='0';
  video.style.pointerEvents='none';
  video.setAttribute('aria-hidden','true');
  const p={video,c:current.c,recovery:{},started:performance.now(),ready:false,tapOnly,liveTarget:current.liveTarget,measuringDelay:latency||sound};
  const available=()=>!document.hidden&&!current.dead&&!current.error&&
    current.media.isConnected&&ui.seek===null&&rtcEligible(current);
  let poll,frameToken,limit;
  function stopWatching(){
    clearTimeout(limit);
    if(checkingLatency===current)checkingLatency=null;
    clearInterval(poll);
    if(frameToken!=null)video.cancelVideoFrameCallback?.(frameToken);
  }
  const cancel=()=>{
    if(current.cancelProbe!==cancel)return;
    p.releaseStart();
    current.cancelProbe=null;
    stopWatching();
    video.remove();
    p.closePeer?.();
  };
  current.cancelProbe=cancel;
  if(latency||sound)limit=setTimeout(cancel,9500);
  p.failPeer=()=>{
    if(current.cancelProbe!==cancel)return;
    // A failed upgrade from the relay must not defer a real outage or a
    // subsequent login. Keep its cooldown local to this working player.
    if(sound)return cancel();
    if(tapOnly){
      current.probeDelay=Math.min(60000,(current.probeDelay||1500)*2);
      current.probeAfter=performance.now()+current.probeDelay;
    }else deferRTC(current);
    cancel();
  };
  queueRTC(p,()=>{
    if(!available())return cancel();
    p.started=performance.now();
    current.media.append(video);
    let first,shown=0;
    const play=()=>{
      video.play().catch(()=>{if(current.cancelProbe===cancel)p.failPeer();});
      function verify(){
        if(current.cancelProbe!==cancel)return;
        if(!available())return cancel();
        if(sound){
          // The original peer can recover while this offer is in flight.
          if(!current.audioProblem)return cancel();
          if(!p.audioAdvancedAt||performance.now()-p.audioAdvancedAt>2500||
             video.videoHeight<current.video.videoHeight||video.videoWidth<current.video.videoWidth){
            first=null;
            return;
          }
        }
        if(latency){
          if(!current.slowWindows)return cancel();
          // Keep playing until the new peer proves lower delay and real audio.
          if(p.recentBufferMs==null||p.recentBufferMs>475||
             p.recentBufferMs+250>=current.recentBufferMs||
             video.videoHeight<current.video.videoHeight||video.videoWidth<current.video.videoWidth||
             (p.c.audio&&p.c.audio_codec&&
               (!p.audioAdvancedAt||performance.now()-p.audioAdvancedAt>2500))){
            first=null;
            return;
          }
        }
        const audio=video.srcObject?.getAudioTracks()[0];
        if(video.paused||video.readyState<2||!video.videoWidth||
            (p.c.audio&&p.c.audio_codec&&(!audio||audio.muted||audio.readyState!=='live'))){
          first=null;
          return;
        }
        // A stale, nonzero decoder counter is not proof of progress.
        // Require two samples from the same source, with audio ready.
        // During a decoder stall a clock driven by audio is especially
        // misleading. Prefer actual presentation before replacing the peer.
        if(replacingDecoder&&video.requestVideoFrameCallback&&!shown)return;
        const displayed=shown?null:displayedRTCFrames(video);
        if(replacingDecoder&&!shown&&displayed==null&&!p.decodedFrames)return;
        const source=shown?'presented':displayed!=null?'displayed':p.decodedFrames?'decoded':'clock';
        const count=shown||(displayed??(p.decodedFrames||video.currentTime));
        if(!first||first.source!==source){
          first={source,count};
          return;
        }
        if(!(count>first.count))return;
        if(sound){
          p.measuringDelay=false;
          current.recovery.audioSwitches=(current.recovery.audioSwitches||0)+1;
        }
        if(latency){
          // Opening a second receiver can take several seconds. Check
          // the current wall again before moving just one camera ahead.
          // Release the extra decoder if the original pictures now agree.
          const stamp=performance.now();
          if(typeof players!=='undefined'&&waitingForWall(current,stamp,players)){
            current.recovery.bufferRetryAt=Math.min(current.sharedRiseAt+6500,stamp+2000);
            return cancel();
          }
          p.measuringDelay=false;
          current.recovery.bufferSwitches=(current.recovery.bufferSwitches||0)+1;
          current.recovery.bufferRetryAt=performance.now()+45000;
        }
        stopWatching();
        p.releaseStart();
        current.cancelProbe=null;
        video.style.removeProperty('opacity');
        video.style.removeProperty('pointer-events');
        video.removeAttribute('aria-hidden');
        adopt(p);
      }
      // A WebKit MediaStream may report currentTime=0 and no quality
      // counters. Use presented frames instead of waiting for stats polls.
      // Keep polling for older browsers or a suppressed hidden video.
      poll=setInterval(verify,200);
      if(video.requestVideoFrameCallback){
        const sample={delivery:'rtc'};
        const frame=(stamp,meta)=>{
          if(current.cancelProbe!==cancel)return;
          if(frameAdvanced(sample,meta)){
            // These callbacks belong to the same element and peer that
            // will be revealed. Never borrow timing from the old player.
            if(p.ice?.source==='tap'&&Number.isFinite(stamp)){
              p.previewSteady=steadyLiveFrames(p,stamp);
              p.previewAt=stamp;
            }
            shown++;
            verify();
          }
          if(current.cancelProbe===cancel)frameToken=video.requestVideoFrameCallback(frame);
        };
        frameToken=video.requestVideoFrameCallback(frame);
      }
    };
    try{openPeer(p,play,reason=>p.failPeer(reason));}
    catch{p.failPeer();}
  });
}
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
  const hint=!state.webrtc?t('Standard playback is available on this recorder.',
    'Este grabador ofrece reproducción estándar.'):
    !enabled?t('This browser uses standard playback.','Este navegador usa la reproducción estándar.'):
    t('Automatic keeps the delay low and switches if needed. Try Standard if video keeps freezing.',
      'Automático reduce el retraso y cambia de conexión si hace falta. Si el video se congela, prueba Estándar.');
  return '<div class="transportSetting"><label>'+label+'<select id="transport" '+(enabled?'':'disabled')+'>'+
    optionsHtml([['auto',t('Automatic','Automático')],['hls',t('Standard','Estándar')]],
      !enabled||pref('transport')==='hls'?'hls':'auto')+'</select></label><p>'+hint+'</p></div>';
}
// The private Tailscale endpoint forwards the existing encrypted ICE/DTLS
// datagrams. Keep the SDP fingerprints, codecs, and ICE credentials intact.
// LAN replies carry no such header and must never depend on remote access.
function tailnetAnswer(answer,ip){
  if(ip==null)return answer;
  const octets=ip.split('.');
  if(ip==='100.100.100.100'||octets.length!==4||octets[0]!=='100'||Number(octets[1])<64||Number(octets[1])>127||
     octets.some(n=>!/^(?:0|[1-9]\d{0,2})$/.test(n)||Number(n)>255))throw Error('Invalid Tailscale endpoint');
  let count=0;
  const lines=[];
  for(const line of answer.split(/\r?\n/)){
    if(!line.startsWith('a=candidate:')){lines.push(line);continue;}
    const parts=line.trim().split(/ +/);
    if(parts[1]!=='1'||parts[2]?.toLowerCase()!=='udp'||parts[5]!=='8189'||
       parts[6]!=='typ'||parts[7]!=='host')continue;
    parts[4]=ip;
    lines.push(parts.join(' '));
    count++;
  }
  if(!count)throw Error('No WebRTC endpoint');
  return lines.join('\r\n');
}

// Only the recording form includes a media timestamp (ms into the file).
// Neither form can advance the playhead or satisfy the primary watchdog.
async function readRecovery(reader,show,timed=false){
  const head=timed?8:4;
  let bytes=new Uint8Array(head), offset=0, header=true, point=-1;
  while(true){
    const {value,done}=await reader.read();
    if(done)return;
    let start=0;
    while(start<value.length){
      const n=Math.min(bytes.length-offset,value.length-start);
      bytes.set(value.subarray(start,start+n),offset);
      offset+=n;
      start+=n;
      if(offset!==bytes.length)continue;
      if(header){
        const fields=new DataView(bytes.buffer), size=fields.getUint32(0);
        if(size<4||size>1536*1024)return;
        if(timed){
          const time=fields.getUint32(4);
          if(time<=point)return;
          point=time;
        }
        bytes=new Uint8Array(size);
      }else{
        if(bytes[0]!==255||bytes[1]!==216||bytes.at(-2)!==255||bytes.at(-1)!==217)return;
        if(timed)await show(bytes,point);
        else show(bytes);
        bytes=new Uint8Array(head);
      }
      header=!header;
      offset=0;
    }
  }
}

function recoverPicture(p,path,viewer,recording=null){
  if(p.stopPicture||p.dead||document.hidden||(!viewer&&!recording)||!p.video.isConnected||p.video.paused||
      !p.video.requestVideoFrameCallback||p.video===document.pictureInPictureElement)return;
  function visible(){
    const rect=p.video.getBoundingClientRect();
    return rect.width&&rect.height&&rect.bottom>0&&rect.top<innerHeight&&rect.right>0&&rect.left<innerWidth;
  }
  if(!visible())return;
  const frame=()=>recording?p.lastFrame:(p.frameAt??p.previewAt);
  const abort=new AbortController(), initial=frame();
  let showing,pending,note,timer,last=initial,lastPicture;
  let returning,cleanSince,baseline,polled=-Infinity,catchingUp=false;
  function sampleKeys(stamp){
    if(stamp-polled<180)return;
    polled=stamp;
    p.sampleRTC?.();
  }
  function primaryReady(stamp){
    // After a missing reference picture, a decoder can present old blocks
    // with new timestamps. Wait for a clean run after an independent frame.
    // Some browsers omit the keyframe count. Bound the wait in either case.
    if(returning==null||stamp-last>215){
      returning=stamp;
      cleanSince=null;
    }
    const keys=p.ice?.video?.keyFramesDecoded;
    if(Number.isSafeInteger(baseline)&&keys>baseline)cleanSince??=stamp;
    else{
      cleanSince=null;
      sampleKeys(stamp);
    }
    // The tap can be several frames ahead of WebRTC's playout buffer.
    // Stop replacing the last still while clean video catches up. Keep
    // the still's original expiry, even if primary frames stop again.
    const elapsed=stamp-returning;
    catchingUp=cleanSince!=null||elapsed>=830;
    if(catchingUp){
      clear(pending);
      pending=null;
    }
    return elapsed>=1150||(cleanSince!=null&&stamp-cleanSince>=125&&stamp-lastPicture>=310);
  }
  function clear(img){
    if(!img)return;
    img.onload=img.onerror=null;
    img.remove();
    URL.revokeObjectURL(img.src);
  }
  function stop(){
    if(p.stopPicture!==stop)return;
    p.stopPicture=null;
    if(!recording)p.livePictureAt=null;
    p.primaryDuringRecovery=null;
    abort.abort();
    clearTimeout(timer);
    document.removeEventListener('visibilitychange',stop);
    if(recording)for(const event of ['pause','seeking','ratechange','ended'])p.video.removeEventListener(event,stop);
    clear(pending);
    clear(showing);
    note?.remove();
  }
  function expire(){
    // Ending a still's display must not uncover an older frozen video
    // frame. Drop the pixels and freshness clock now. Allow one bounded
    // gap on the same reader while the decoder and audio keep running.
    if(recording||initial==null||p.dead||document.hidden||p.video.paused||
       !p.video.isConnected||p.video.parentNode!==p.media||
       p.video===document.pictureInPictureElement||!visible())return stop();
    clear(showing);
    showing=null;
    p.livePictureAt=null;
    note.className='picturePending';
    note.textContent=t('Recovering video…','Recuperando video…');
    clearTimeout(timer);
    timer=setTimeout(stop,1650);
  }
  // A burst of queued pictures can reach the screen immediately before a
  // damaged keyframe. Bound the grace period by time, independent of fps.
  // Never leave the overlay up or extend the original start-up deadline.
  p.primaryDuringRecovery=stamp=>{
    if(initial==null||stamp<=last||frame()!==last||
       p.dead||document.hidden||p.video.paused||!p.video.isConnected||
       p.video.parentNode!==p.media||p.video===document.pictureInPictureElement||!visible())return stop();
    if(lastPicture!=null&&!recording){
      if((returning==null&&stamp-last<450)||primaryReady(stamp))return stop();
      // Only fresh, dimension-checked pictures may extend the display
      // timer. Advancing primary callbacks cannot keep a stale image up.
      last=stamp;
      return;
    }
    if(stamp-initial>650)return stop();
    clear(pending);
    pending=null;
    if(showing){
      // The player delivered a late frame. Uncover it immediately, but
      // keep the timed reader if the next keyframe is also missing.
      clear(showing);
      showing=null;
      note?.remove();
      note=null;
    }
    last=stamp;
  };
  function show(bytes,at){
    if(abort.signal.aborted||p.dead||document.hidden||frame()!==last||p.video.paused)return stop();
    if(catchingUp&&performance.now()-last<=215)return;
    if(returning==null&&last!==initial&&performance.now()-last<Math.max(225,recording?160/recording.speed:0))return;
    clear(pending);
    const img=pending=new Image();
    img.alt='';
    img.className='recoveredPicture';
    img.onload=()=>{
      if(abort.signal.aborted||pending!==img)return;
      // Only a replacement tap can be waiting for its first video dimensions.
      // Validate that picture against the same main stream's advertised size.
      const rejoining=initial==null&&!recording&&p.tapOnly&&p.recovery?.lostAt!=null;
      const width=p.video.videoWidth||(rejoining&&p.c.width);
      const height=p.video.videoHeight||(rejoining&&p.c.height);
      if(frame()!==last||p.dead||p.video.paused||!p.video.isConnected||p.video.parentNode!==p.media||
         img.naturalWidth!==width||img.naturalHeight!==height)return stop();
      if(recording&&Math.abs(recording.clock()-at)>180*recording.speed){
        clear(pending);
        pending=null;
        return;
      }
      if(!note){
        note=document.createElement('span');
        p.media.append(note);
      }
      note.className='pictureNotice';
      note.textContent=t('Recovering · Picture may be incomplete','Recuperando · La imagen puede estar incompleta');
      p.media.insertBefore(img,note);
      // Keep this separate from the primary frame clock. The decoder and
      // stall watchdog must still notice when the original feed recovers.
      if(!recording){
        lastPicture=p.livePictureAt=performance.now();
        if(returning==null){
          baseline=p.ice?.video?.keyFramesDecoded;
          sampleKeys(p.livePictureAt);
        }
      }
      clear(showing);
      pending=null;
      showing=img;
      clearTimeout(timer);
      timer=setTimeout(expire,550);
    };
    img.onerror=stop;
    img.src=URL.createObjectURL(new Blob([bytes],{type:'image/jpeg'}));
  }
  async function timed(bytes,point){
    const at=p.segmentStart+point;
    if(at>=p.end||at<p.base||abort.signal.aborted)return stop();
    const wait=(at-recording.clock())/recording.speed;
    if(wait>500)return stop();
    if(wait>0)await new Promise(resolve=>setTimeout(resolve,wait));
    if(abort.signal.aborted)return;
    const age=(recording.clock()-at)/recording.speed;
    if(age>=-40&&age<=165)show(bytes,at);
  }
  p.stopPicture=stop;
  timer=setTimeout(stop,recording?1200:1650);
  document.addEventListener('visibilitychange',stop);
  if(recording)for(const event of ['pause','seeking','ratechange','ended'])p.video.addEventListener(event,stop);
  const request=recording?{headers:{'X-VeoVeo-Playback':'1'}}:{method:'POST',
    headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'recover-picture',viewer})};
  const send=()=>fetch('/api/'+path,{...request,mode:'same-origin',redirect:'error',cache:'no-store',signal:abort.signal});
  send()
    .then(async r=>{
      // Another tile may be releasing one of the two recovery decoders.
      // Keep the initial deadline, abort signal and existing viewer lease.
      if(!recording&&r.status===503&&!abort.signal.aborted){
        await new Promise(resolve=>setTimeout(resolve,240));
        // A burst can end during the quiet check. Follow its last frame
        // within the original 650 ms grace and 1650 ms startup deadline.
        // Still send at most one retry, only after 225 ms of silence.
        while(last!==initial&&!abort.signal.aborted){
          const grace=Math.ceil(last+225-performance.now());
          if(grace<=0)break;
          await new Promise(resolve=>setTimeout(resolve,grace));
        }
        if(abort.signal.aborted||p.stopPicture!==stop||frame()!==last||p.dead||document.hidden||
           p.video.paused||!p.video.isConnected||p.video.parentNode!==p.media||
           p.video===document.pictureInPictureElement||!visible())return;
        r=await send();
      }
      // Confirm an ended publisher on the lease endpoint. A missing helper
      // alone must never close an otherwise valid viewer on an older server.
      if(!recording&&r.status===404&&!abort.signal.aborted&&p.stopPicture===stop&&
         frame()===initial&&!p.dead&&!document.hidden)p.checkStall?.();
      if(r.ok&&r.body?.getReader&&r.headers.get('Content-Type')==='application/octet-stream')
        return readRecovery(r.body.getReader(),recording?timed:show,!!recording);
    }).catch(()=>{}).finally(()=>{
      // EOF can arrive between a still and the next keyframe. Keep the
      // original expiry and decoder checks, without opening another lease.
      if(recording||lastPicture==null||initial==null||p.dead||document.hidden||
         p.video.paused||!p.video.isConnected||p.video.parentNode!==p.media)return stop();
    });
}

// Give every receiver in a live wall the same small audio and video
// playout target. This is a hint, not a capture timestamp. Never add a
// slow camera's entire delay to the healthy feeds.
function setRTCPlayout(receiver,ms){
  try{
    if('jitterBufferTarget' in receiver){receiver.jitterBufferTarget=ms;return;}
  }catch{}
  try{if('playoutDelayHint' in receiver)receiver.playoutDelayHint=ms/1000;}catch{}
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
  let renewedAt, lastVideoSample, renewRetry, lastAudioAt, sampling=false;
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
  function audioFault(reason){
    // A private probe has no displayed picture to preserve. Fail it
    // immediately. The live tile schedules a bounded shared-feed probe.
    if(!p.ready||ice.source!=='tap')return fail(reason);
    if(p.audioProblem===reason)return;
    p.audioProblem=reason;
    p.signalDb=null;
    p.audioChanged?.();
  }
  // An optional stats report must not block the next lease renewal.
  async function sample(){
    if(closed||sampling||document.hidden)return;
    sampling=true;
    const stamp=performance.now();
    try{
      const stats=await pc.getStats();
      if(closed||document.hidden)return;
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
          if(Number.isFinite(v.packetsReceived)){
            if(v.packetsReceived>(p.audioPackets??0)&&
               stream.getAudioTracks().some(track=>track.readyState==='live'&&!track.muted)){
              if(p.audioPackets!=null)p.audioAdvancedAt=performance.now();
              if(p.audioProblem){
                p.audioProblem=null;
                p.audioChanged?.();
              }
            }
            if(v.packetsReceived!==p.audioPackets)lastAudioAt=performance.now();
            p.audioPackets=v.packetsReceived;
          }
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
          ice.video=rtcVideoStats(v,ice.video,stamp-lastVideoSample);
          if(stamp>lastVideoSample&&p.decodedFrames!=null&&ice.video.framesDecoded>p.decodedFrames)
            p.decodingSince=lastVideoSample;
          // Remember the START of the interval. A report spanning the last
          // displayed frame or a tab suspension cannot establish a stall.
          if(stamp>lastVideoSample&&ice.video.packetsReceived>p.videoPackets&&
             (ice.video.framesDecoded!=null&&p.decodedFrames!=null?
               ice.video.framesDecoded===p.decodedFrames:ice.video.fps===0)){
            p.undecodedSince=lastVideoSample;
            p.undecodedThrough=stamp;
          }
          p.decoderIdleAt=ice.video.fps===0?stamp:null;
          lastVideoSample=stamp;
          p.videoPackets=ice.video.packetsReceived;
          p.decodedFrames=ice.video.framesDecoded;
          sampleRTCBuffer(p,v,stamp);
        }
      });
      if(local)ice.local=Math.max(ice.local||0,local);
      if(remote)ice.remote=Math.max(ice.remote||0,remote);
      if(pairs||selected)Object.assign(ice,{pairs,requests,responses,selected});
      if(audio&&p.ready&&lastAudioAt!=null&&
         performance.now()-Math.max(lastAudioAt,p.resumedAt||0)>=6000)
        audioFault(t('Audio stalled','Audio detenido'));
    }catch{/* Playback can continue even when statistics are unavailable. */}
    finally{sampling=false;}
  }
  // A delayed offer may leave less than three seconds for the first stats poll.
  const lateSample=setTimeout(()=>{if(!closed&&viewer&&!p.ready)sample();},8000);
  const deadline=setTimeout(()=>{
    if(closed)return;
    if(!p.ready){
      if(!viewer)return fail(t('No answer from the bridge','El puente no respondió'));
      if(pc.connectionState!=='connected'&&!['connected','completed'].includes(pc.iceConnectionState))
        return fail(ice.tailnet?t('No WebRTC connection over Tailscale','Sin conexión WebRTC por Tailscale'):
          t('No WebRTC connection to the LAN bridge','Sin conexión WebRTC al puente local'));
      if(p.videoPackets===0)return fail(t('No video packets received','No se recibieron paquetes de video'));
      if(p.videoPackets>0&&p.decodedFrames===0)return fail(t('Video arrived but did not decode','Llegó video pero no se pudo decodificar'));
      return fail(t('First frame timeout','Demora del primer cuadro'));
    }
    if(audio&&!stream.getAudioTracks().length)
      audioFault(t('Audio track missing','Falta la pista de audio'));
  },8500);
  p.closePeer=()=>{
    if(closed)return;
    p.stopPicture?.();
    iceState();
    // Keep the reason for switching to the recorder or to HLS.
    const failure=rtcFailures.get(p.c.id);
    if(failure&&failure!==previous)failure.ice={...ice};
    closed=true;
    clearTimeout(lateSample);
    clearTimeout(renewRetry?.timer);
    clearTimeout(deadline);clearInterval(timer);clearTimeout(disconnected);clearTimeout(statsTimer);
    abort.abort();
    delete p.setPlayout;
    pc.close();
    stream.getTracks().forEach(track=>track.stop());
    p.video.srcObject=null;
    if(viewer)return closeViewer(viewer);
  };
  p.setPlayout=ms=>{
    if(!closed)for(const receiver of pc.getReceivers?.()||[])setRTCPlayout(receiver,ms);
  };
  pc.ontrack=({track,receiver})=>{
    if(closed)return;
    // Hints, not a promise of zero delay. Browsers still handle loss and A/V sync.
    if(receiver)setRTCPlayout(receiver,p.liveTarget??0);
    stream.addTrack(track);
    if(track.kind==='audio')p.hasAudioTrack=true;
    track.onended=()=>{
      if(closed)return;
      if(track.kind==='audio')audioFault(t('Audio ended','El audio terminó'));
      else fail(t('Video ended','El video terminó'));
    };
    // Track events may arrive in either order, even after setRemoteDescription.
    // Attach the stream once. A late audio track joins the same element.
    if(!started&&stream.getVideoTracks().length){
      started=true;
      p.video.srcObject=stream;
      play();
      // Only after a confirmed publisher exit, and only with the new lease.
      // The first presentation cancels this assist. It never counts as live.
      if(p.tapOnly&&p.recovery?.lostAt!=null&&p.frameAt==null&&
         performance.now()-p.recovery.lostAt<3500)p.recoverPicture?.();
    }
  };
  pc.onconnectionstatechange=()=>{
    clearTimeout(disconnected);
    if(closed)return;
    if(['failed','closed'].includes(pc.connectionState))fail(t('WebRTC connection failed','Falló la conexión WebRTC'));
    else if(pc.connectionState==='disconnected')disconnected=setTimeout(()=>{
      if(!closed)fail(t('WebRTC disconnected','WebRTC se desconectó'));
    },1500);
  };
  pc.addTransceiver('video',{direction:'recvonly'});
  if(audio)pc.addTransceiver('audio',{direction:'recvonly'});
  async function connect(){
    await pc.setLocalDescription(await pc.createOffer());
    if(closed)return;
    stage=t('Bridge unavailable','Puente no disponible');
    const response=await fetch('/api/'+path,{method:'POST',cache:'no-store',signal:abort.signal,
      headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'offer',offer:pc.localDescription.sdp,
        source:p.tapOnly?'tap':p.recovery?.recorderOnce?'recorder':undefined})});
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
    if(ice.source==='tap')p.recoverPicture=()=>{if(!closed)recoverPicture(p,path,viewer);};
    if(p.tapOnly&&ice.source!=='tap')return fail(t('Shared feed unavailable','Señal compartida no disponible'));
    stage=t('Browser rejected the media format','El navegador rechazó el formato multimedia');
    const tailIP=response.headers?.get?.('X-VeoVeo-Tailnet-IPv4');
    const sdp=tailnetAnswer(result.answer,tailIP);
    ice.tailnet=!!tailIP;
    await pc.setRemoteDescription({type:'answer',sdp});
    if(closed)return;
    ice.remote=(sdp.match(/^a=candidate:/gm)||[]).length;
    iceState();
    // Local stats can detect a dead audio stream before the next HTTP
    // lease renewal. Silence still delivers packets and is not an outage.
    function pollStats(){
      if(closed)return;
      sample();
      statsTimer=setTimeout(pollStats,p.measuringDelay?1300:2000);
    }
    statsTimer=setTimeout(pollStats,p.measuringDelay?600:3000);
    const check=async(failedAt=null)=>{
      // Stall probes and the heartbeat share one retry. An extra check
      // must not restart the grace period for a stationary picture.
      if(closed||checking||document.hidden||renewRetry)return;
      checking=true;
      try{
        await api(path,{action:'renew',viewer});
        renewedAt=Date.now();
      }catch(err){
        if(closed)return;
        // An explicit end always wins. After one missed retry, tolerate
        // transport errors only while new pictures are still being shown.
        // A failed request never extends the existing 25-second lease.
        const transient=['TypeError','NetworkError','AbortError'].includes(err?.name);
        const playing=transient&&p.ready&&(p.frameAt>failedAt||p.livePictureAt>failedAt);
        if(err?.code!=='ended'&&!p.leaseExpired()&&(failedAt===null||playing)){
          const stamp=performance.now(),delay=failedAt===null?750:1500;
          const timer=setTimeout(()=>{
            renewRetry=null;
            check(stamp);
          },delay);
          renewRetry={timer,stamp,due:Date.now()+delay};
        }else{
          p.publisherEnded=err?.code==='ended';
          fail(t('WebRTC session ended','La sesión WebRTC terminó'));
        }
      }
      finally{checking=false;}
    };
    // A return just before expiry cannot wait for the next periodic tick.
    p.resumeLease=()=>{
      if(closed||document.hidden||Date.now()-renewedAt<7000)return;
      if(renewRetry&&renewRetry.due>=renewedAt+25000){
        const {timer,stamp}=renewRetry;
        clearTimeout(timer);
        renewRetry=null;
        check(stamp);
      }else check();
    };
    // A dead publisher may stop presenting frames without an ICE event.
    // Ask the recorder once per interruption before giving up on the peer.
    p.checkStall=()=>{sample();check();};
    p.sampleRTC=sample;
    timer=setInterval(check,7000);
  }
  connect().catch(()=>{if(!closed)fail(stage);});
}
