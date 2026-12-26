'use strict';

// Some WebKit decoders render only keyframes when playbackRate exceeds
// two. For an explicit fast review, map two seconds of source to one
// second of presentation and let the native player run at 1.25…2×.
// Only the viewer's private preview changes. No transcoding, no changes
// to the source, the export, frame matching or the camera time base.
const reviewRates=Object.freeze([.5,1,1.5,2,2.5,3,4]);
const reviewScale=video=>video.reviewScale||1;
const reviewSeconds=video=>video.currentTime*reviewScale(video);
const reviewWebKit=()=>/AppleWebKit/.test(navigator.userAgent)&&!/(Chrome|Chromium|Edg|OPR)\//.test(navigator.userAgent);
function rateLabel(speed){
  return speed.toLocaleString(lang==='es'?'es-PR':'en-US',{maximumFractionDigits:1})+'×';
}
function reviewOptions(selected=1){
  return reviewRates.map(r=>`<option value="${r}"${r===selected?' selected':''}>${rateLabel(r)}</option>`).join('');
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
function fastReviewHeader(buffer){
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
  const edits=[];
  for(const track of tracks){
    const parent=one(children(track.body,track.end),'edts');
    if(!parent)return null;
    const elst=one(children(parent.body,parent.end),'elst');
    if(!elst||elst.end-elst.body!==20||word(elst.body)!==0||word(elst.body+4)!==1||
       !word(elst.body+8)||data.getInt32(elst.body+12)<0||word(elst.body+16)!==65536)return null;
    edits.push(elst.body+16);
  }
  data.setUint32(scaleAt,2*timescale);
  for(const offset of edits)data.setUint32(offset,2*65536);
  return movie.end;
}
async function fastReviewBlob(original){
  if(!original||original.type.split(';')[0]!=='video/mp4'||original.size>48*1024*1024)return null;
  const prefix=await original.slice(0,512*1024).arrayBuffer();
  const header=fastReviewHeader(prefix);
  if(!header||header>=original.size)return null;
  return new Blob([prefix.slice(0,header),original.slice(header)],{type:'video/mp4'});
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
  let loading=null, fetching=false, nativeOnly=false;
  video.cancelReview=()=>request.abort();
  function swap(fast){
    loading??={at:reviewSeconds(video),play:!video.paused&&!video.ended};
    video.autoplay=false;
    video.defaultPlaybackRate=Number(picker.value)/(fast?2:1);
    if(fast)reviewSource(video,fast,2);
    else{
      nativeOnly=true;
      URL.revokeObjectURL(video.playbackObject);
      delete video.playbackObject;
      video.reviewScale=1;
      video.src=href;
    }
  }
  async function preview(){
    if(nativeOnly||fetching||loading||!reviewWebKit()||reviewScale(video)!==1||
       plan.dur_ms>120000||Number(picker.value)<=2)return;
    fetching=true;
    try{
      const res=await fetch(href,{signal:request.signal,mode:'same-origin',cache:'no-store'});
      const length=Number(res.headers.get('Content-Length'));
      if(!res.ok||!Number.isSafeInteger(length)||length<=0||length>48*1024*1024){
        nativeOnly=true;
        await res.body?.cancel();
        return;
      }
      const fast=await fastReviewBlob(await res.blob());
      if(!fast){nativeOnly=true;return;}
      if(valid()&&!video.error&&!video.ended&&!video.seeking&&video.playbackRate>2&&
         Number(picker.value)>2)swap(fast);
    }catch{
      // An optional preview must never block playback of the original.
      nativeOnly=true;
    }finally{fetching=false;}
  }
  function updateClock(){
    if(!valid()||loading||!clock||video.readyState<1)return;
    clock.hidden=false;
    clock.textContent=timeOf(plan.start_ms+Math.round(reviewSeconds(video)*1000),true);
  }
  picker.onchange=()=>{
    const rate=Number(picker.value);
    if(!valid()||picker.disabled||!reviewRates.includes(rate))return;
    video.cancelPhotoSearch?.();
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
      loading=null;
      video.currentTime=Math.min(video.duration,at/reviewScale(video));
      setVideoRate(video,Number(picker.value));
      if(play&&!video.closest('.preview').classList.contains('showPhoto'))video.play().catch(()=>{});
    }
    updateClock();
  });
  video.addEventListener('ratechange',()=>{
    const rate=video.playbackRate*reviewScale(video);
    if(valid()&&!loading&&!picker.disabled&&reviewRates.includes(rate))picker.value=String(rate);
  });
  video.addEventListener('timeupdate',updateClock);
}
