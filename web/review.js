'use strict';

// Some WebKit decoders render only keyframes when playbackRate exceeds
// two. Use an alternate movie clock for 8× and 16× so the native player
// only needs 1× or 2×. Leave the normal and slow paths at their old scale.
// Only the viewer's private preview changes. No transcoding, no changes
// to the source, the export, frame matching or the camera time base.
const reviewRates=Object.freeze([.5,1,1.5,2,2.5,3,4,8,16]);
const reviewJumps=Object.freeze([5,10,15,20,30,45,60]);
function reviewPreferences(value){
  const jump=n=>reviewJumps.includes(n)?n:10;
  const selected=Array.isArray(value?.rates)?value.rates:reviewRates;
  return {rates:reviewRates.filter(r=>r===1||selected.includes(r)),
    back:jump(value?.back),forward:jump(value?.forward)};
}
// Viewer preferences stay on this device, even for a read-only linked screen.
let playbackPrefs;
function playbackControls(){
  if(!playbackPrefs){
    let value;
    try{value=JSON.parse(pref('playback'));}catch{}
    playbackPrefs=reviewPreferences(value);
  }
  return playbackPrefs;
}
const reviewJump=back=>back?playbackControls().back:playbackControls().forward;
function jumpTitle(back){
  const n=reviewJump(back);
  return back?t(`Back ${n}s`,`Retroceder ${n} s`):t(`Forward ${n}s`,`Avanzar ${n} s`);
}
function jumpButton(back,clip=false){
  const step=reviewJump(back), delta=back?-step:step;
  return btn((clip?'clipSkip:':'skip:')+delta,jumpTitle(back),back?'rotate-ccw':'rotate-cw',
    'icon skip '+(back?'skipBack':'skipAhead'),`<b>${step}</b>`,23);
}
function playbackSetting(){
  const prefs=playbackControls();
  const select=(key,title)=>`<label>${title}<select data-jump="${key}">${
    reviewJumps.map(n=>`<option value="${n}"${prefs[key]===n?' selected':''}>${n} s</option>`).join('')
  }</select></label>`;
  return `<details class="playbackPrefs"><summary>${t('Playback controls','Controles de reproducción')}</summary>
    <div class="jumpChoices">${select('back',t('Back','Retroceder'))}${select('forward',t('Forward','Adelantar'))}</div>
    <fieldset><legend>${t('Speeds in the menu','Velocidades en el menú')}</legend>
      <div class="rateChoices">${reviewRates.map(r=>`<button type="button" data-choice="${r}"
        aria-pressed="${prefs.rates.includes(r)}"${r===1?' disabled':''}>${icon('check',15)}${rateLabel(r)}</button>`).join('')}</div>
    </fieldset>
    <small>${t('For this device. 1× is always available. 8× and 16× play without audio.',
      'Para este dispositivo. 1× siempre está disponible. 8× y 16× se reproducen sin audio.')}</small>
    <button class="restorePlayback" type="button">${t('Restore defaults','Restablecer controles')}</button>
  </details>`;
}
function bindPlaybackSettings(panel){
  function save(value){
    const prefs=playbackPrefs=reviewPreferences(value);
    pref('playback',JSON.stringify(prefs));
    for(const picker of $$('[data-jump]',panel))picker.value=String(prefs[picker.dataset.jump]);
    for(const b of $$('[data-choice]',panel))b.setAttribute('aria-pressed',String(prefs.rates.includes(+b.dataset.choice)));
    if(!prefs.rates.includes(ui.speed))changeReviewRate(1);
    for(const pick of $$('select.reviewSpeed'))pick.innerHTML=reviewOptions(ui.speed);
    if($('#timeline')){timelineControls();paintTracks();}
  }
  for(const picker of $$('[data-jump]',panel)){
    picker.onchange=()=>save({...playbackControls(),[picker.dataset.jump]:Number(picker.value)});
  }
  for(const b of $$('[data-choice]',panel)){
    b.onclick=()=>{
      const p=playbackControls(), speed=Number(b.dataset.choice);
      save({...p,rates:p.rates.includes(speed)?p.rates.filter(r=>r!==speed):[...p.rates,speed]});
    };
  }
  $('.restorePlayback',panel).onclick=()=>save(null);
}
function skipInClip(seconds){
  const video=$('.eventMovie video',modal);
  if(!video||!reviewJumps.includes(Math.abs(seconds))||!Number.isFinite(video.duration)||
     video.readyState<1||video.closest('.showPhoto'))return;
  video.cancelPhotoSearch?.();
  const target=(reviewSeconds(video)+seconds)/reviewScale(video);
  video.currentTime=Math.max(0,Math.min(video.duration,target));
}
const reviewScale=video=>video.reviewScale||1;
// In Activity, at 16× the decoder clock can run several source seconds
// ahead of the picture. Use the same position for the label, jumps and
// preview swaps. Mosaic players keep their own independent timing logic.
const eventFrames=new WeakMap();
const eventStart=new WeakMap();
// WebKit may dispatch an already submitted picture after a new seek or
// play. Its timestamp is from the previous position even when drawImage
// already returns the new pixels. Only accept new presentations.
function currentEventFrame(video,frame){
  return !video.seeking&&Number.isFinite(frame.mediaTime)&&frame.mediaTime>=0&&
    !(frame.expectedDisplayTime<eventStart.get(video));
}
const reviewSeconds=video=>{
  const shown=eventFrames.get(video);
  if(shown!=null&&!video.seeking&&!video.ended&&!video.paused)return shown;
  return video.currentTime*reviewScale(video);
};
const reviewWebKit=()=>/AppleWebKit/.test(navigator.userAgent)&&!/(Chrome|Chromium|Edg|OPR)\//.test(navigator.userAgent);
function rateLabel(speed){
  return speed.toLocaleString(lang==='es'?'es-PR':'en-US',{maximumFractionDigits:1})+'×';
}
function speedChoice(rate){
  return rateLabel(rate)+(rate>4?t(' · Muted',' · Sin audio'):'');
}
function reviewOptions(selected=1){
  return playbackControls().rates.map(r=>`<option value="${r}"${r===selected?' selected':''}>${speedChoice(r)}</option>`).join('');
}
function reviewSelect(){
  const title=t('Playback speed','Velocidad de reproducción');
  return `<select class="reviewSpeed" title="${title}" aria-label="${title}">${reviewOptions(ui.speed)}</select>`;
}
function setVideoRate(video,rate){
  if(!video||!reviewRates.includes(rate))return;
  if('preservesPitch' in video && !video.preservesPitch)video.preservesPitch=true;
  const native=rate/reviewScale(video);
  if(video.playbackRate!==native)video.playbackRate=native;
}

// Only accept our bounded, fast-start, single-edit MP4 layout. Inspect
// complete boxes and never search the compressed video for byte patterns.
// Unsupported headers take the ordinary native playback path.
function fastReviewHeader(buffer,factor=2,audioOnly=false,pictureOnly=false,clock=null){
  if(audioOnly||pictureOnly){
    if(factor!==1||audioOnly&&pictureOnly)return null;
  }else if(factor!==2&&factor!==8)return null;
  const data=new DataView(buffer);
  const word=off=>data.getUint32(off);
  function children(start,end,top=false){
    const boxes=[];
    while(start<end){
      if(end-start<8||boxes.length>=256)return [];
      const size=word(start),stop=start+size;
      const type=String.fromCharCode(...new Uint8Array(buffer,start+4,4));
      if(top&&type==='mdat')return boxes;
      if(size<8||stop>end)return [];
      boxes.push({type,body:start+8,end:stop});
      start=stop;
    }
    return boxes;
  }
  function one(list,type){
    const found=list.filter(box=>box.type===type);
    return found.length===1?found[0]:null;
  }
  const movie=one(children(0,buffer.byteLength,true),'moov');
  if(!movie)return null;
  const list=children(movie.body,movie.end);
  const header=one(list,'mvhd'),tracks=list.filter(box=>box.type==='trak');
  if(!header||!tracks.length||tracks.length>2||list.some(box=>box.type==='mvex'))return null;
  const scaleAt=header.body+12;
  if(header.end-scaleAt<8||word(header.body)!==0)return null;
  const timescale=word(scaleAt),duration=word(scaleAt+4);
  if(!timescale||timescale>1000000||duration<=0||duration>timescale*910)return null;
  const edits=[],layers=[];
  for(const track of tracks){
    if(factor===8||audioOnly||pictureOnly){
      const mdia=one(children(track.body,track.end),'mdia');
      const h=mdia&&one(children(mdia.body,mdia.end),'hdlr');
      if(h&&h.end-h.body>=12&&word(h.body)===0)
        layers.push({type:word(h.body+8),at:track.body-4});
    }
    const parent=one(children(track.body,track.end),'edts');
    if(!parent)return null;
    const elst=one(children(parent.body,parent.end),'elst');
    if(!elst||elst.end-elst.body!==20||word(elst.body)!==0||word(elst.body+4)!==1||
       !word(elst.body+8)||data.getInt32(elst.body+12)<0||word(elst.body+16)!==65536)return null;
    edits.push(elst.body+16);
    if(pictureOnly&&clock&&layers.at(-1)?.at===track.body-4&&layers.at(-1).type===0x76696465){
      const mdia=one(children(track.body,track.end),'mdia');
      const table=children(mdia.body,mdia.end);
      const timing=one(table,'mdhd'), media=one(table,'minf');
      const samples=media&&one(children(media.body,media.end),'stbl');
      if(timing&&timing.end-timing.body>=20&&!word(timing.body)&&samples){
        const boxes=children(samples.body,samples.end);
        const times=one(boxes,'stts');
        if(times&&!boxes.some(b=>b.type==='ctts')){
          clock.frames=reviewFrames(data,times,word(timing.body+12),word(elst.body+12));
        }
      }
    }
  }
  // Bounded in-memory previews keep every chunk offset intact. A high
  // speed scan skips the sound track. A separate sound preview, only
  // requested for a WebKit wall, must not decode the selected video twice.
  const picture=layers.find(t=>t.type===0x76696465);
  const sound=layers.find(t=>t.type===0x736f756e);
  if((pictureOnly||audioOnly)&&(!picture||!sound))return null;
  if(picture&&sound)data.setUint32(audioOnly?picture.at:sound.at,0x66726565);
  if(audioOnly||pictureOnly)return movie.end;
  data.setUint32(scaleAt,factor*timescale);
  for(const offset of edits)data.setUint32(offset,factor*65536);
  return movie.end;
}
// The first sample after a file change can legitimately span more
// time than the ordinary frame period. The display guard must follow
// those durations as well. Only use bounded, ordered presentation times.
function reviewFrames(data,box,hz,trim){
  const {body,end}=box;
  if(!hz||hz>10_000_000||end-body<16||data.getUint32(body)!==0)return null;
  const count=data.getUint32(body+4);
  if(!count||count>4096||end-body!==8+8*count)return null;
  let ticks=-trim;
  const frames=[];
  for(let at=body+8;at<end;at+=8){
    const n=data.getUint32(at),step=data.getUint32(at+4);
    if(!n||!step||step>5*hz||n>8192-frames.length)return null;
    for(let i=0;i<n;i++){
      frames.push(ticks/hz);
      ticks+=step;
    }
  }
  frames.push(ticks/hz);
  return frames;
}
function coversReviewTime(frames,seen,target){
  if(!frames||!Number.isFinite(target)||target>=frames.at(-1)||target<frames[0])return false;
  let start=0,end=frames.length-1;
  while(end-start>1){
    const mid=(start+end)>>1;
    if(frames[mid]>target)end=mid;
    else start=mid;
  }
  return Math.abs(seen-Math.max(0,frames[start]))<.012;
}
async function fastReviewBlob(original,factor=2,audioOnly=false,pictureOnly=false,clock=null){
  if(!original||original.type.split(';')[0]!=='video/mp4'||original.size>48*1024*1024)return null;
  const prefix=await original.slice(0,512*1024).arrayBuffer();
  const header=fastReviewHeader(prefix,factor,audioOnly,pictureOnly,clock);
  if(!header||header>=original.size)return null;
  return new Blob([prefix.slice(0,header),original.slice(header)],{type:audioOnly?'audio/mp4':'video/mp4'});
}
// Both previews share the same immutable media bytes. Only the small MP4
// headers differ. Never change the clock of the download or recording.
const previewClock=rate=>rate>4?8:2;
async function reviewCopies(blob,splitAudio=false){
  if(splitAudio){
    const audio=await fastReviewBlob(blob,1,true);
    const clock={};
    const picture=audio&&await fastReviewBlob(blob,1,false,true,clock);
    if(picture)return {1:picture,audio,frames:clock.frames};
  }
  const standard=await fastReviewBlob(blob);
  if(!standard)return null;
  const scan=await fastReviewBlob(blob,8);
  if(!scan)return null;
  return {2:standard,8:scan,audio:null};
}
// One selected microphone. Speed changes affect only short-lived local
// audio buffers. Overlap matching keeps the original pitch, without
// giving an independent media element control over any picture clock.
async function tempoBuffer(ctx,pcm,speed,current){
  const hz=pcm.sampleRate, channels=pcm.numberOfChannels;
  if(!(hz>=8000&&hz<=96000&&channels>=1&&channels<=2&&
      pcm.duration>0&&pcm.duration<=25&&reviewRates.includes(speed)&&speed<=4))return null;
  if(speed===1)return pcm;
  const size=Math.round(pcm.length/speed);
  const step=Math.round(.014*hz), radius=Math.round(.007*hz);
  if(size<step||pcm.length<2*step)return null;
  const out=ctx.createBuffer(channels,size,hz);
  const source=[],dest=[];
  for(let c=0;c<channels;c++){
    source.push(pcm.getChannelData(c));
    dest.push(out.getChannelData(c));
  }
  const overlap=new Float32Array(step);
  for(let i=0;i<step;i++)overlap[i]=.5-.5*Math.cos(i*Math.PI/step);
  const hop=Math.max(1,Math.round(hz/6000));
  const sample=Math.max(1,Math.floor(step/64));
  let deadline=performance.now()+4;
  for(let w=0;w<size;w+=step){
    if(!current())return null;
    if(performance.now()>deadline){
      await new Promise(done=>setTimeout(done,0));
      if(!current())return null;
      deadline=performance.now()+4;
    }
    const length=Math.min(2*step,size-w);
    const center=Math.min(pcm.length-length,Math.round(w*speed));
    let at=center, best=-Infinity;
    if(w&&length>=step){
      // Match the existing tail near the absolute target. Choosing a
      // local offset must never carry a growing error into the next hop.
      const low=Math.max(0,center-radius), high=Math.min(center+radius,pcm.length-length);
      function score(start){
        let xy=0,xx=1e-10;
        for(let c=0;c<channels;c++){
          const x=source[c],y=dest[c];
          for(let i=0;i<step;i+=sample){
            const a=x[start+i];
            xy+=a*y[w+i];
            xx+=a*a;
          }
        }
        const value=xy/Math.sqrt(xx);
        if(value>best||value===best&&Math.abs(start-center)<Math.abs(at-center)){
          best=value;at=start;
        }
      }
      score(center);
      for(let pos=low;pos<=high;pos+=hop)score(pos);
      const peak=at;
      for(let pos=Math.max(low,peak-hop+1);pos<=Math.min(high,peak+hop-1);pos++)score(pos);
    }
    for(let c=0;c<channels;c++){
      const input=source[c],output=dest[c],n=w?Math.min(step,length):0;
      for(let i=0;i<n;i++)output[w+i]+=(input[at+i]-output[w+i])*overlap[i];
      if(n<length)output.set(input.subarray(at+n,at+length),w+n);
    }
  }
  return out;
}

// Hold one context while there is a selected track or a prepared handoff.
// Do not retain microphone samples for other cameras, or decoded audio
// after changing user, closing the view, muting or returning to live.
let reviewMixer=null;
function decodeReviewCue(video,track){
  if(!track||video.noMixer||typeof AudioContext==='undefined')return null;
  if(!reviewMixer){
    try{ reviewMixer={ctx:new AudioContext({latencyHint:'interactive'}),refs:0}; }
    catch{return null;}
  }
  const mixer=reviewMixer,{ctx}=mixer;
  mixer.refs++;
  let closed=false, generation=0;
  const cue={source:video.playbackObject,ctx,failed:false,rate:null,buffer:null,
    prepare(rate){
      if(closed||cue.rate===rate)return;
      cue.buffer=null;
      cue.rate=rate;
      const order=++generation;
      const current=()=>!closed&&order===generation;
      pcm.then(input=>current()&&input?tempoBuffer(ctx,input,rate,current):null)
        .then(rendered=>{
          if(!current())return;
          if(!rendered)cue.failed=true;
          else cue.buffer=rendered;
        }).catch(()=>{if(current())cue.failed=true;});
    },
    stop(){
      if(closed)return;
      closed=true;
      if(video.cuedSound===cue)delete video.cuedSound;
      cue.buffer=null;
      if(--mixer.refs===0){
        if(reviewMixer===mixer)reviewMixer=null;
        ctx.close().catch(()=>{});
      }
    }};
  const pcm=track.arrayBuffer().then(raw=>closed?null:ctx.decodeAudioData(raw)).catch(()=>null);
  cue.prepare(ui.speed);
  return cue;
}

function reviewSource(video,blob,scale){
  if(video.playbackObject)URL.revokeObjectURL(video.playbackObject);
  video.playbackObject=URL.createObjectURL(blob);
  video.reviewScale=scale;
  video.src=video.playbackObject;
}

// Activity normally streams directly with byte ranges. Only fetch the
// bounded local copy when a viewer requests >2× in WebKit. The original
// keeps playing while it loads. Preserve the user's last play/pause,
// sound and actual recording position, even on preview decode failure.
function eventReview(video,href,plan,picker,clock,active,unavailable){
  const request=new AbortController();
  const valid=()=>!request.signal.aborted&&active();
  let loading=null, fetching=false, nativeOnly=false,copies=null;
  let beforeScan;
  function soundForRate(rate){
    if(rate>4){
      beforeScan??=video.muted;
      video.muted=true;
    }else if(beforeScan!==undefined){
      video.muted=beforeScan;
      beforeScan=undefined;
    }
  }
  video.addEventListener('volumechange',()=>{
    if(valid()&&beforeScan!==undefined&&!video.muted)video.muted=true;
  });
  let pendingFrame,clockSecond;
  function clearPicture(){
    eventFrames.delete(video);
    if(pendingFrame!=null)video.cancelVideoFrameCallback?.(pendingFrame);
    pendingFrame=null;
  }
  function newPosition(){
    clearPicture();
    eventStart.set(video,performance.now());
  }
  function followPicture(){
    if(!clock||!video.requestVideoFrameCallback||pendingFrame!=null||
       !valid()||loading||video.paused||video.seeking||video.ended)return;
    const scale=reviewScale(video);
    const id=video.requestVideoFrameCallback((_,frame)=>{
      if(id!==pendingFrame)return;
      pendingFrame=null;
      if(!valid()||loading||video.paused||video.seeking||video.ended||scale!==reviewScale(video))return;
      if(currentEventFrame(video,frame)){
        eventFrames.set(video,frame.mediaTime*scale);
        updateClock();
      }
      followPicture();
    });
    pendingFrame=id;
  }
  video.cancelReview=()=>{request.abort();copies=null;clearPicture();eventStart.delete(video);};
  function swap(fast){
    loading??={at:reviewSeconds(video),play:!video.paused&&!video.ended};
    newPosition();
    video.autoplay=false;
    const rate=Number(picker.value),scale=fast?previewClock(rate):1;
    video.defaultPlaybackRate=rate/scale;
    if(fast)reviewSource(video,copies[scale],scale);
    else{
      nativeOnly=true;
      copies=null;
      URL.revokeObjectURL(video.playbackObject);
      delete video.playbackObject;
      video.reviewScale=1;
      video.src=href;
    }
  }
  async function preview(){
    if(nativeOnly||fetching||loading||!reviewWebKit()||plan.dur_ms>120000)return;
    if(copies){
      const rate=Number(picker.value);
      if((rate>2||reviewScale(video)!==1)&&reviewScale(video)!==previewClock(rate))swap(true);
      return;
    }
    if(Number(picker.value)<=2)return;
    fetching=true;
    try{
      const res=await fetch(href,{signal:request.signal,mode:'same-origin',cache:'no-store'});
      const length=Number(res.headers.get('Content-Length'));
      if(!res.ok||!Number.isSafeInteger(length)||length<=0||length>48*1024*1024){
        nativeOnly=true;
        await res.body?.cancel();
        return;
      }
      copies=await reviewCopies(await res.blob());
      if(!copies){nativeOnly=true;return;}
      if(!valid()||video.error||video.ended||Number(picker.value)<=2)return;
      if(video.seeking)video.addEventListener('seeked',()=>{
        if(valid()&&!loading&&Number(picker.value)>2)preview();
      },{once:true});
      else if(video.playbackRate>2)swap(true);
    }catch{
      // An optional preview must never block playback of the original.
      nativeOnly=true;
    }finally{fetching=false;}
  }
  function updateClock(){
    if(!valid()||loading||!clock||video.readyState<1)return;
    const position=plan.start_ms+Math.round(reviewSeconds(video)*1000);
    const second=Math.floor(position/1000);
    if(!Number.isFinite(second)||clockSecond===second)return;
    clockSecond=second;
    clock.hidden=false;
    clock.textContent=timeOf(position,true);
  }
  picker.onchange=()=>{
    const rate=Number(picker.value);
    if(!valid()||picker.disabled||!reviewRates.includes(rate))return;
    video.cancelPhotoSearch?.();
    soundForRate(rate);
    if(loading)return;
    setVideoRate(video,rate);
    preview();
  };
  video.addEventListener('error',()=>{
    if(!valid())return;
    if(video.playbackObject)swap(null);
    else unavailable();
  });
  video.addEventListener('loadedmetadata',()=>{
    if(!valid())return;
    if(loading){
      const {at,play}=loading;
      if(copies&&reviewScale(video)!==previewClock(Number(picker.value)))return swap(true);
      loading=null;
      video.currentTime=Math.min(video.duration,at/reviewScale(video));
      setVideoRate(video,Number(picker.value));
      if(play&&!video.closest('.preview').classList.contains('showPhoto'))video.play().catch(()=>{});
    }
    updateClock();
  });
  video.addEventListener('ratechange',()=>{
    const rate=video.playbackRate*reviewScale(video);
    if(valid()&&!loading&&!picker.disabled&&playbackControls().rates.includes(rate)){
      picker.value=String(rate);
      soundForRate(rate);
    }
  });
  for(const type of ['play','seeking','emptied'])video.addEventListener(type,newPosition);
  for(const type of ['pause','ended','error'])
    video.addEventListener(type,clearPicture);
  for(const type of ['playing','seeked','timeupdate'])
    video.addEventListener(type,()=>{updateClock();followPicture();});
}
