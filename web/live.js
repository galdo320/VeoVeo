'use strict';
let players=[], timelineRequest=0, tracks={}, anchor=0, lastTick=0, dragging=false;
const primary = () => cam(ui.primary) || layoutCameras()[0];
const wideGrid=matchMedia('(min-width: 760px)');
let gridCapacity=pref('camera-page-size')==='9'?9:4;
// Derive the page from the selected camera, including jumps from event history.
// The video players and the timeline request exactly the same set of cameras.
function cameraPage() {
  const size=ui.mode==='single'?1:ui.mode==='focus'||!wideGrid.matches?4:gridCapacity;
  const index=Math.max(0,layoutCameras().findIndex(c=>c.id===ui.primary));
  const start=Math.floor(index/size)*size, total=layoutCameras().length;
  return {start,end:Math.min(start+size,total),size,total};
}
function visible() {
  const {start,end}=cameraPage();
  const list=layoutCameras().slice(start,end);
  if(ui.mode==='focus' && list.length) {
    const selected=primary();
    return [selected,...list.filter(c=>c!==selected)];
  }
  return list;
}
function cameraPager() {
  const {start,end,size,total}=cameraPage();
  if(total<=4||size===1)return '';
  const range=(start+1===end?end:(start+1)+'–'+end)+' '+t('of','de')+' '+total;
  const arrow=(step,label,disabled)=>`<button class="icon" type="button" data-camera-page="${step}"
    title="${label}" aria-label="${label}" ${disabled?'disabled':''}>${icon(step<0?'chevron-left':'chevron-right',17)}</button>`;
  return `<div class="cameraPager" role="group" aria-label="${t('Camera pages','Páginas de cámaras')}">
    <div class="pageArrows">
      ${arrow(-1,t('Previous cameras','Cámaras anteriores'),start===0)}
      <span role="status">${range}</span>
      ${arrow(1,t('Next cameras','Cámaras siguientes'),end===total)}
    </div>
    ${ui.mode==='grid'&&wideGrid.matches?`<select id="cameraPageSize" aria-label="${t('Cameras per page','Cámaras por página')}">
      ${[4,9].map(n=>`<option value="${n}" ${size===n?'selected':''}>${n} ${t('per page','por página')}</option>`).join('')}
    </select>`:''}
  </div>`;
}
function bindCameraPager() {
  for(const button of $$('[data-camera-page]'))button.onclick=()=>{
    const {start,size}=cameraPage(), step=Number(button.dataset.cameraPage);
    const camera=layoutCameras()[start+size*step];
    if(!camera)return;
    ui.primary=camera.id;ui.sound='';
    render();
    const target=$('[data-camera-page="'+step+'"]:enabled')||$('[data-camera-page]:enabled');
    target?.focus({preventScroll:true});
  };
  const picker=$('#cameraPageSize');
  if(picker)picker.onchange=()=>{
    gridCapacity=Number(picker.value);
    pref('camera-page-size',gridCapacity);
    if(!visible().some(c=>c.id===ui.sound))ui.sound='';
    render();
    $('#cameraPageSize')?.focus({preventScroll:true});
  };
}
wideGrid.addEventListener('change',()=>{
  if(videoWall)return;
  if($('#grid')&&ui.mode==='grid'&&cams().length>4) {
    if(gridCapacity===4){
      $('.cameraPager')?.replaceWith(document.createRange().createContextualFragment(cameraPager()));
      bindCameraPager();
      return;
    }
    if(enlarged){enlarged.deferGrid=true;return;}
    if(!visible().some(c=>c.id===ui.sound))ui.sound='';
    render();
  }
});
// Expanding the workspace changes geometry only. Keep the same media elements,
// audio focus, WebRTC session and paused frame while panels move.
function setViewerPanels(wall,hideSide) {
  ui.wall=wall;
  ui.hideSide=hideSide;
  app.classList.toggle('wall',wall);
  $('.console').classList.toggle('noSide',wall||hideSide);
  const update=(action,label,symbol,pressed)=>{
    const button=$('.liveToolbar [data-do="'+action+'"]');
    button.title=label;
    button.setAttribute('aria-label',label);
    button.setAttribute('aria-pressed',String(pressed));
    button.innerHTML=icon(symbol);
  };
  update('wall',wall?t('Exit expanded view','Salir de vista ampliada'):t('Expand view','Ampliar vista'),
    wall?'minimize':'maximize',wall);
  update('hideSide',hideSide?t('Show activity','Mostrar actividad'):t('Hide activity','Ocultar actividad'),
    hideSide?'panel-right-open':'panel-right-close',hideSide);
  moveCursor(ui.seek??now());
}
function recordingCount(){
  const count=cams().filter(c=>c.recording).length;
  return dot(count?'red':'off')+count+'/'+cams().length+' '+t('recording','grabando');
}
function liveView() {
  const single=ui.mode==='single';
  const layouts=[['grid','layout-grid',t('Grid','Cuadrícula')],['focus','focusGrid',t('Focus','Enfoque')],['single','square',t('Single','Una cámara')]];
  $('main').innerHTML=`<div class="toolbar liveToolbar">
    <div class="row heading"><h1 class="homeTitle"></h1>
    ${cams().length?`<span class="status">${recordingCount()}</span>`:''}</div>
    ${cameraPager()}
    ${cams().length?`<div class="row tools">
      ${single ? cameraSelect('singleCam',ui.primary,false):''}
      <div class="segment">${layouts.map(([mode,sym,title])=>btn('layout:'+mode,title,sym,ui.mode===mode?'picked':'')).join('')}</div>
      ${orderButton()}${layoutTools()}
      <div class="panelSwitch">
        ${btn('wall','','','btn square')}
        ${btn('hideSide','','','btn square sideToggle')}
      </div>${addCam()}${wallButton()}
    </div>`:''}</div>
    ${!cams().length?welcome():`<div class="console">
       <div class="monitor"><div id="grid"></div><section id="timeline" class="card"></section></div>
       <aside><section id="activity" class="card"></section><section id="health" class="card"></section></aside>
    </div>`}`;
  refreshHomeTitle();
  if(!cams().length)return;
  setViewerPanels(ui.wall,ui.hideSide);
  if(single) $('#singleCam').onchange=e=>{ui.primary=e.target.value;ui.sound='';drawGrid();updateTimeline();};
  bindCameraPager();
  drawGrid(); renderActivity(); renderHealth(); timelineControls(); updateTimeline();
}
function drawGrid() {
  disposePlayers();
  const grid=$('#grid'), list=visible(), single=list.length===1;
  if(!list.some(c=>c.id===ui.sound))ui.sound='';
  grid.className=single?'single':ui.mode;
  grid.style.setProperty('--rows',Math.max(1,list.length-1));
  grid.innerHTML=list.map((c,i)=>feedTile(c,single || (ui.mode==='focus'&&i===0))).join('');
  $$('.feed',grid).forEach((tile,i)=>attachFeed(tile,list[i]));
  bindLayouts();
  refreshShortcuts();
  if(videoWall)mountVideoWall();
}
function feedTile(c,large) {
    const quality=chooseLive(c,large);
    const rec=liveBadge(c);
    return `<article class="feed ${large?'large':''}" data-cam="${c.id}" data-quality="${quality}">
      <button class="feedAction" aria-label="${t('View','Ver')} ${camName(c)}" data-do="zoom:${c.id}"></button>
      <div class="media"></div>
      <div class="overlay" aria-hidden="true"></div>
      <div class="feedDock">
      <div class="feedTop">
        ${qualityControl(c)}
        ${btn('more:'+c.id,t('Camera options','Opciones de cámara'),'ellipsis','glass','',19)}
      </div>
      <div class="feedBottom">
        <div class="feedCaption">
          <div class="feedName">${camName(c)}</div>
          <span class="rec">${ui.seek===null?rec:icon('history',13)+'<time>'+timeOf(ui.seek,true)+'</time>'}</span>
        </div>
        <div class="row feedTools">
          ${btn('sound:'+c.id,t('Audio','Audio'),ui.sound===c.id?'volume-2':'volume-x')}
          ${btn('snapshot:'+c.id,t('Save snapshot','Guardar captura'),'camera')}
          ${btn('enlarge:'+c.id,t('Enlarge','Ampliar'),'maximize')}
        </div>
      </div>
      </div></article>`;
}
function attachFeed(tile,c) {
    const media=$('.media',tile);
    if(demo) {
      media.innerHTML=`<img alt="" src="${snap(c)}">`;
      if(ui.boxes && c.sample==='entrance' && c.motion.enabled) media.innerHTML+=`<div class="detection"><span>${icon('user',12)}${kinds().person[0]}</span></div>`;
      media.innerHTML=ui.seek!==null && ui.seek < state.storage.oldest_ms
        ? '<div class="videoMessage">'+icon('video-off')+t('No recording','Sin grabación')+'</div>'
        : '<div class="sampleFrame">'+media.innerHTML+(ui.zones?zoneRects(c.motion.zones):'')+'</div>';
    } else mountVideo(media,c,tile.dataset.quality);
}
function releaseMedia(video){
  video.cuedSound?.stop();
  delete video.reviewCopies;
  video.removeAttribute('src');
  video.load();
  if(video.playbackObject){
    URL.revokeObjectURL(video.playbackObject);
    delete video.playbackObject;
  }
}
function disposePlayer(p) {
  p.dead=true;
  p.reviewSpeaker?.stop();
  clearBatch(p);
  clearTimeout(p.holdTimer);
  clearTimeout(p.joinTimer);
  p.showSync?.(false);
  p.stopPicture?.();
  p.lookup?.abort();
  p.releaseStart?.();
  p.cancelProbe?.();
  p.closePeer?.();
  clearTimeout(p.renew);
  clearTimeout(p.checkReady);
  if(p.lease)lease(p,true).catch(()=>{});
  if(p.frameToken!=null)p.video.cancelVideoFrameCallback?.(p.frameToken);
  if(p.next){releaseMedia(p.next);p.next=null;}
  clearTimeout(p.watch);
  clearTimeout(p.pictureTimer);
  clearTimeout(p.decodeTimer);
  clearTimeout(p.retry);
  clearInterval(p.timer);
  p.hls?.destroy();
  releaseMedia(p.video);
}
function disposePlayers() {
  scanBatch=null;
  exitZoom(false);
  players.forEach(disposePlayer);
  players=[];
}
function playerMessage(p,text,sym='video-off') {
  p.media.innerHTML=`<div class="videoMessage">${icon(sym,26)}${esc(text)}</div>`;
}
// Quality preferences are local to this viewing device. Recording never changes.
const hasSub=c=>!!(c.streams?.sub||c.url_sub||c.live.sub);
const tabId=Array.from(crypto.getRandomValues(new Uint32Array(4)),v=>v.toString(16)).join('');
const recentFeed=new Map();
const liveFailures=new Map();
const extraQuality=q=>/^p(?:[0-9]|1[0-5])$/.test(q);
function lease(p,release=false){
  return api('cameras/'+p.c.id+'/preview',{quality:p.quality,viewer:tabId,release});
}
function liveProfiles(c) {
  const found=c.streams?.profiles||[];
  // Merge metadata by ID. Two profiles with the same resolution can have
  // different codecs, frame rates or bitrates and must stay selectable.
  const known=new Map(found.map(item=>[item.id,item]));
  const main={width:c.width,height:c.height,video_codec:c.video_codec,...known.get('main'),...c.streams?.main,id:'main'};
  const result=[main];
  if(hasSub(c)||known.has('sub'))result.push({...known.get('sub'),...c.streams?.sub,id:'sub'});
  for(const item of known.values())if(extraQuality(item.id)&&item.height)result.push(item);
  return result.sort((a,b)=>profilePixels(b)-profilePixels(a));
}
function liveMode(c) {
  const mode=pref('quality.'+c.id);
  // All layouts follow the configured recording stream unless the viewer
  // explicitly chooses a different live feed on this device.
  if(mode==='max'||mode==='auto'||(mode&&liveProfiles(c).some(q=>q.id===mode)))return mode;
  return 'main';
}
function profilePixels(item){
  return (Number(item.width)||0)*(Number(item.height)||0);
}
function largestProfile(profiles){
  const main=profiles.find(q=>q.id==='main');
  return profiles.reduce((best,q)=>profilePixels(q)>profilePixels(best)?q:best,main);
}
function profileResolution({width,height}){
  const w=Number(width), h=Number(height);
  if(!(h>0))return '';
  const long=Math.max(w,h), short=Math.min(w,h);
  const pixels=h+'p';
  if(short===4320&&(long===7680||long===8192))return '8K ('+pixels+')';
  if(short===2160&&(long===3840||long===4096))return '4K ('+pixels+')';
  return pixels;
}
function chooseLive(c,large) {
  const mode=liveMode(c);
  if(mode==='max')return largestProfile(liveProfiles(c)).id;
  if(mode!=='auto')return mode;
  const network=navigator.connection;
  const sys=state.health?.system;
  const tight=network?.saveData||/2g$/.test(network?.effectiveType)||sys?.cpu>85||
    (sys?.mem_total&&sys.mem_used/sys.mem_total>.92);
  if(!large||tight||!c.live.main)return c.live.sub?'sub':'main';
  // Prefer a native 1080p-or-lower profile when a high-resolution main is recording.
  const middle=liveProfiles(c).find(q=>extraQuality(q.id)&&q.height<=1080&&q.height>=720&&
      /^(?:h264|avc)$/i.test(q.video_codec));
  return c.height>1080&&middle?middle.id:'main';
}
// MPEG-TS carries the main H.264 picture and its optional AAC track. Audio
// focus must never influence the URL, decoder, playback position or quality.
function pictureMode(c,quality){
  return quality==='main'&&!!c.live.picture;
}
function qualityName(q){
  return q==='sub'?t('Secondary','Secundario'):q==='main'?t('Main','Principal'):t('Live','Vivo');
}
function qualityControl(c) {
  const profiles=liveProfiles(c);
  if(demo||ui.seek!==null||profiles.length<2)return '<span class="viewQuality"></span>';
  const label=t('Live quality','Calidad en vivo')+' · '+camName(c);
  const maximum=largestProfile(profiles);
  // Only the recording stream carries audio through the live player.
  const audioNote=item=>c.audio&&item.id!=='main'?t('Video only','Solo video'):'';
  const choices=[['max',[t('Maximum','Máxima'),profileResolution(maximum),audioNote(maximum)].filter(Boolean).join(' · ')],
    ['auto',t('Auto · Adapt to layout','Automática · Según la vista')],...profiles.map(item=>{
    const title=item.id==='main'?t('Main · Recording','Principal · Grabación'):
      item.id==='sub'?qualityName(item.id):item.name||t('Profile ','Perfil ')+(Number(item.id.slice(1))+1);
    const desc=[profileResolution(item),title,audioNote(item),item.video_codec?.toUpperCase(),item.fps?item.fps+' fps':''].filter(Boolean);
    return [item.id,esc(desc.join(' · '))];
  })];
  return '<label class="qualityPicker" title="'+label+'"><span class="viewQuality"></span>'+icon('chevron-down',15)+
    '<select class="liveQuality" aria-label="'+label+'">'+optionsHtml(choices,liveMode(c))+'</select></label>';
}
function liveBadge(c) {
  const quality=c.streams?.main?.height||c.height;
  if(c.enabled===false)return '';
  if(c.recording)return cameraStatusDot(c)+'REC'+(quality?'<span class="recSize">'+Number(quality)+'p</span>':'');
  if(c.recording_enabled)return cameraStatusDot(c)+'<span>'+cameraStatus(c)+'</span>';
  return c.live.main||c.live.sub?dot('green')+t('LIVE','VIVO'):'';
}
function refreshFeeds() {
  const status=$('.liveToolbar .status');
  if(status)status.innerHTML=recordingCount();
  if(ui.seek!==null)return;
  for(const p of [...players]){
    const c=cam(p.c.id), tile=p.media.parentNode;
    if(!c||!tile)continue;
    $('.rec',tile).innerHTML=liveBadge(c);
    const before=p.c.live;
    const recovered=c.recording&&(!p.c.recording||
      (c.diagnostics?.started_ms>0&&c.diagnostics.started_ms!==p.c.diagnostics?.started_ms));
    p.c=c;
    const quality=chooseLive(c,tile.classList.contains('large'));
    if(p.lease&&!p.ready&&!p.error)continue;
    if(recovered&&quality==='main'&&!document.hidden&&!tile.dataset.wallHls&&rtcEligible(p)){
      // An outage can outlast several retries. A newly verified writer
      // gets one immediate chance instead of waiting out the old cooldown.
      rtcBackoff.delete(c.id);
      p.recovery.rtcTries=p.recovery.tapDelay=p.probeAfter=0;
      if(p.error||(!p.ready&&p.delivery!=='rtc')){
        replaceFeed(p,quality,p.recovery);
        continue;
      }
    }
    const mode=liveMode(c),auto=mode==='auto';
    const stable=performance.now()-(p.playedAt||p.started)>45000&&performance.now()>=p.recovery.holdUntil;
    const downshift=auto&&quality==='sub'&&p.quality!=='sub';
    if((p.error&&((!before[quality]&&c.live[quality])||
          (pictureMode(c,quality)&&!before.picture)))||
        (p.ready&&p.quality!==quality&&(downshift||stable||mode==='max')&&
          (c.live[quality]||extraQuality(quality)))){
      replaceFeed(p,quality,p.recovery);
    }
  }
}
function replaceFeed(p,quality,recovery,peer) {
  if(p.dead||!p.media.isConnected||ui.seek!==null)return;
  const c=cam(p.c.id);
  if(!c)return;
  disposePlayer(p);
  players=players.filter(item=>item!==p);
  if(peer)p.video.remove();
  else p.media.replaceChildren();
  mountVideo(p.media,c,quality,recovery,peer?{peer}:null);
}
// Four of the last five intervals must be short. One delayed callback
// should not hide a broken keyframe. Start over after an actual stall.
function steadyLiveFrames(p,stamp,delayedTimer=false){
  const interval=stamp-(p.frameAt??p.previewAt);
  const recent=p.liveIntervals??=[];
  // A queued presentation can cancel the 225 ms timer before WebKit
  // delivers it. Allow one such gap after a run of fast frames. A second
  // gap, a discontinuity or a low frame rate must establish cadence again.
  // If the short watchdog is still pending, JS itself could not run.
  // Allow that single late callback to be the last good frame before a
  // loss, without accepting a slow cadence or extending a rate limit.
  if(!(interval>0&&interval<(delayedTimer?850:450))||
     (interval>=225&&(recent.length<4||recent.slice(-4).some(ms=>ms>130)))){
    recent.length=0;
    return false;
  }
  recent.push(interval);
  if(recent.length>5)recent.shift();
  return recent.filter(ms=>ms<=130).length>=4;
}
function mountVideo(media,c,quality,recovery={passes:{},tries:0,holdUntil:0},continuation=null) {
  const peer=continuation?.peer;
  const video=peer?.video||continuation?.next||document.createElement('video'), tile=media.parentNode;
  const attempt=recovery.tries;
  const p=Object.assign(peer||{},{media,video,c,quality,base:continuation?.at??ui.seek,
    dead:false,ready:false,started:peer?.started??performance.now(),attempt,recovery,
    rtcRecoveryMs:recovery.rtcRecoveryMs});
  players.push(p);
  tile.dataset.quality=quality;
  delete tile.dataset.transport;
  const historical=p.base!==null;
  const qualityTag=$('.viewQuality',tile), picker=$('.liveQuality',tile);
  const label=historical?t('Playback','Reproducción'):qualityName(quality);
  if(picker){
    picker.onchange=()=>{
      pref('quality.'+c.id,picker.value);
      recovery.holdUntil=0;
      const target=chooseLive(p.c,tile.classList.contains('large'));
      if(p.error||target!==p.quality||
          (pictureMode(p.c,target)&&p.delivery!=='picture'&&!p.ready))replaceFeed(p,target);
      else updateQuality();
    };
  }
  // Audio focus belongs to the camera, never to a tile position or a URL.
  if(ui.sound===c.id&&(!c.audio||!c.audio_codec||(!historical&&quality!=='main')))ui.sound='';
  video.playsInline=true;
  video.defaultMuted=historical||ui.sound!==c.id;
  if(historical)video.muted=true;
  else setPlayerSound(p,ui.sound===c.id);
  video.preload='auto';
  video.autoplay=!historical;
  if(!historical&&c.live.snapshot)video.poster=snap(c);
  if(!peer)media.append(video);
  const active=()=>!p.dead&&!p.error;
  function updateQuality() {
    if(!active())return;
    const decoded=(historical||p.ready)&&video.videoWidth>0&&video.videoHeight>0;
    const name=!historical&&liveMode(p.c)==='max'?t('Max','Máx.'):label;
    if(decoded){
      const source=document.createElement('span');
      source.className='qualitySource';
      source.textContent=name+' · ';
      qualityTag.replaceChildren(source,video.videoHeight+'p');
    }else qualityTag.textContent=picker?(liveMode(p.c)==='auto'?t('Auto','Automática'):name):'';
    qualityTag.title=decoded?video.videoWidth+' × '+video.videoHeight:'';
  }
  updateQuality();
  video.addEventListener('resize',updateQuality);
  function indicator(text,action) {
    $('.playerStatus',media)?.remove();
    if(!text)return;
    const bar=document.createElement('div');
    bar.className='playerStatus';
    const el=document.createElement(action?'button':'span');
    el.className='playerNotice';
    el.textContent=text;
    if(action)el.onclick=action;
    bar.append(el);
    // Offer an explicit switch even if a manual preference disables automatic fallback.
    if(picker&&quality!=='sub'&&p.c.live.sub&&(p.error||(!action&&attempt))){
      const alt=document.createElement('button');
      const height=Number(p.c.streams?.sub?.height);
      alt.className='playerAlternative';
      alt.textContent=height?t('Watch ','Ver ')+height+'p':t('Watch secondary stream','Ver flujo secundario');
      alt.onclick=()=>{
        if(p.dead)return;
        picker.value='sub';
        picker.onchange();
      };
      bar.append(alt);
    }
    media.append(bar);
  }
  // Zones are a presentation preference. Keep the decoder, audio focus and
  // retry state intact, including while an offline camera shows snapshots.
  p.refreshZones=()=>{
    if(p.dead)return;
    const overlay=$('.zoneFrame',media);
    const image=$('img',media);
    const width=image?.naturalWidth||video.videoWidth;
    const height=image?.naturalHeight||video.videoHeight;
    if(!ui.zones||!p.c.motion.zones.length||!width||!height){
      overlay?.remove();
      return;
    }
    const frame=overlay||document.createElement('div');
    frame.style.setProperty('--ratio',width/height);
    if(!overlay){
      frame.className='zoneFrame';
      frame.innerHTML=zoneRects(p.c.motion.zones);
      media.appendChild(frame);
    }
  };
  video.addEventListener('resize',p.refreshZones);
  function rememberFailure(reason) {
    // Only local error categories, never messages or URLs from a camera.
    liveFailures.set(c.id,{reason,engine:p.engine,quality,delivery:p.delivery,stamp:now()});
    if(liveFailures.size>128)liveFailures.delete(liveFailures.keys().next().value);
    if(p.playedAt&&progress-p.playedAt>=30000)recovery.tries=0;
    recovery.tries++;
    if(p.engine)recovery.passes[quality]=(recovery.passes[quality]||0)+1;
    if(quality!=='sub')recovery.holdUntil=performance.now()+120000;
  }
  // Suspended pages may lose the viewer lease even if the camera is fine.
  // Rejoin the live feed on return, without applying a failure cooldown.
  function rejoin(){
    if(p.dead||document.hidden)return;
    rtcBackoff.delete(c.id);
    replaceFeed(p,quality);
  }
  function parkPeer(){
    p.error=true;
    p.releaseStart?.();
    clearInterval(p.watch);
    p.closePeer?.();
    p.retryNow=rejoin;
  }
  function fallback(reason=t('Stream unavailable','Flujo no disponible')) {
    if(!active())return;
    const decodeFailure=historical&&video.error?.code===3&&p.segmentStart&&p.end;
    const failedAt=decodeFailure?Math.max(p.target,Math.min(p.end-1,
      p.base+Math.round((reviewSeconds(video)||0)*1000))):0;
    p.cancelProbe?.();
    p.releaseStart?.();
    if(p.engine==='WebRTC'){
      if(document.hidden)return parkPeer();
      recovery.afterRTC=true;
      if(p.ready&&p.frameAt!=null&&p.frameAt>=(p.resumedAt||0))recovery.lostAt=p.frameAt;
      if(p.playedAt&&progress-p.playedAt>=30000)recovery.tapDelay=0;
      const failure={reason,engine:p.engine,quality,stamp:now()};
      liveFailures.set(c.id,failure);
      rtcFailures.set(c.id,failure);
      for(const map of [rtcFailures,liveFailures])
        if(map.size>128)map.delete(map.keys().next().value);
      if(p.ready&&p.publisherEnded&&p.ice?.source==='tap'&&p.c.enabled!==false&&
         performance.now()>=(recovery.sharedRetryAt||0)){
        // The old publisher is gone. A single tap-only offer can join its
        // successor without a second camera connection or a playlist delay.
        // The writer can be between health reports when the publisher ends.
        recovery.sharedOnce=true;
        recovery.sharedRetryAt=performance.now()+25000;
        delete recovery.recorderOnce;
        rtcBackoff.delete(c.id);
        p.error=true;
        return replaceFeed(p,quality,recovery);
      }
      if(retryFromRecorder(p)){
        // Close this viewer before offering a new one. Keep the audio focus
        // and the main profile. Other viewers keep their shared source.
        recovery.recorderOnce=true;
        rtcBackoff.delete(c.id);
        p.error=true;
        indicator(t('Reconnecting via recorder…','Reconectando con el grabador…'));
        clearInterval(p.watch);
        const retry=()=>{
          if(document.hidden){p.retryNow=rejoin;return;}
          replaceFeed(p,quality,recovery);
        };
        p.retry=setTimeout(retry,650);
        Promise.resolve(p.closePeer?.()).then(()=>{
          if(p.dead)return;
          clearTimeout(p.retry);
          retry();
        });
        return;
      }
      // This offer exhausted the one-shot playlist fallback. Future
      // attempts should try the shared low-latency feed first again.
      delete recovery.recorderOnce;
      deferRTC(p);
      return replaceFeed(p,quality,recovery);
    }
    clearTimeout(p.checkReady);
    p.ready=false;
    updateQuality();
    p.error=true;
    p.stopPicture?.();
    if(p.frameToken!=null)video.cancelVideoFrameCallback?.(p.frameToken);
    clearTimeout(p.pictureTimer);
    clearTimeout(p.renew);
    if(p.lease){lease(p,true).catch(()=>{});p.lease=false;}
    clearInterval(p.watch);
    p.hls?.destroy();p.hls=null;
    releaseMedia(video);
    if(historical) {
      clearInterval(p.timer);
      if(p.next){releaseMedia(p.next);p.next=null;}
      p.lookup.abort();
      if(attempt<2){
        indicator(t('Retrying recording…','Reintentando la grabación…'));
        if(decodeFailure&&!continuation?.resume){
          // Hardware decoding can fail just before a damaged keyframe.
          // Avoid seeking back into it on every retry. Keep the other
          // cameras on their shared clock while this one recovers.
          p.lookup=new AbortController();
          const retry=resume=>{
            if(p.dead||!p.retry||ui.seek===null)return;
            clearTimeout(p.retry);
            restartRecording(p,ui.seek,attempt+1,null,resume);
          };
          p.retry=setTimeout(()=>retry(null),6000);
          recoveryPoint(p,failedAt).then(retry,()=>retry(null));
        }else p.retry=setTimeout(()=>restartRecording(p,ui.seek,attempt+1),500*(attempt+1));
      }else{
        indicator(t('Could not load recording · Retry','No se pudo cargar la grabación · Reintentar'),
          ()=>restartRecording(p,ui.seek));
      }
      return;
    }
    rememberFailure(reason);
    const retry=()=>{
      if(p.dead||!media.isConnected||ui.seek!==null)return;
      clearTimeout(p.retry);
      if(document.hidden){p.retry=setTimeout(retry,2000);return;}
      const large=tile.classList.contains('large');
      const target=chooseLive(p.c,large);
      const mode=liveMode(p.c);
      const canSwitch=mode==='auto'||(mode!=='max'&&state.settings.allow_fallback&&!rtcEligible(p));
      const other=quality!=='sub'&&p.c.live.sub?'sub':'main';
      const source=canSwitch&&target===quality&&p.c.live[other]?other:target;
      replaceFeed(p,source,recovery);
    };
    media.replaceChildren();
    if(p.c.live.snapshot){
      const img=new Image();
      img.alt='';
      img.onload=p.refreshZones;
      media.append(img);
      img.src=snap(p.c);
      p.timer=setInterval(()=>{if(!document.hidden&&p.c.live.snapshot)img.src=snap(p.c);},2000);
    }
    const title=p.c.live.snapshot?t('Stream unavailable · Snapshots','Flujo no disponible · Capturas'):p.c.status==='offline'?t('Offline','Sin conexión'):t('Stream unavailable','Flujo no disponible');
    p.retryNow=retry;
    const locked=liveMode(p.c)==='max';
    indicator(locked?(p.c.live.snapshot?t('Snapshots · Reconnecting at maximum quality','Capturas · Reconectando a calidad máxima'):
      t('Reconnecting at maximum quality','Reconectando a calidad máxima'))+' · '+t('Retry','Reintentar'):
      title+' · '+t('Retry','Reintentar'),()=>rtcEligible(p)?rejoin():retry());
    p.retry=setTimeout(retry,Math.min(12000,1200*2**Math.min(4,recovery.tries-1)));
  }

  let progress=performance.now(),position=0,blocked=false;
  let shortWatch=null;
  function watchPicture(stamp,steady) {
    // An adopted tap may stall before its first *visible* callback.
    // Use that decoder's own cadence without advancing playback stats.
    clearTimeout(p.pictureTimer);
    shortWatch=null;
    if(!steady)return;
    // A short interruption can use the previous slot. If the last good
    // frame arrives during the cooldown, no later frame will arm a timer.
    // Keep the rate limit, and cancel the deferred check on any new frame.
    const started=performance.now();
    const wait=Math.max(225,Math.ceil((p.nextPicture||0)-started));
    if(wait===225)shortWatch=stamp;
    function check(retry){
      const now=performance.now();
      if(!active()||(!p.ready&&p.frameAt!=null)||document.hidden||blocked||p.queued||video.paused||
          (p.frameAt??p.previewAt)!==stamp||(p.resumedAt||0)>stamp||now-stamp>Math.max(850,wait+160)||
          !['connected','completed'].includes(p.ice?.state))return;
      // A busy main thread can queue the watchdog ahead of a new frame on
      // every tile. Give those presentations one short turn before using
      // the decoder and the next recovery slot. A real stall still fires.
      if(!retry&&now-started>wait+55){
        p.pictureTimer=setTimeout(()=>check(true),50);
        return;
      }
      shortWatch=null;
      p.nextPicture=now+1450;
      p.recoverPicture();
    }
    p.pictureTimer=setTimeout(()=>check(false),wait);
  }
  function measuredFrame(stamp) {
    if(!active())return;
    if(p.primaryDuringRecovery)p.primaryDuringRecovery(stamp);
    else p.stopPicture?.();
    // The existing decoder won the race to the next good keyframe. An
    // upgrade from HLS or the relay, on the other hand, should keep trying.
    if(p.cancelProbe&&p.ice?.source==='tap'&&checkingLatency!==p)p.cancelProbe();
    if(p.firstMs==null)p.firstMs=Math.max(0,Math.round(stamp-p.started));
    if(p.delivery==='rtc'&&recovery.lostAt!=null){
      // Include detection, retries and any intervening HLS. A later
      // seamless return from the recorder relay keeps the measured gap.
      if(!document.hidden)p.rtcRecoveryMs=recovery.rtcRecoveryMs=Math.max(0,Math.round(stamp-recovery.lostAt));
      delete recovery.lostAt;
    }
    if(p.delivery==='rtc'&&p.ice?.source==='tap'&&p.recoverPicture){
      // Time this from the last actual presentation. Waiting for the next
      // status poll can add another 250 ms. Never arm on a low-rate feed.
      const delayed=shortWatch!=null&&shortWatch===p.frameAt&&shortWatch>=(p.resumedAt||0);
      watchPicture(stamp,steadyLiveFrames(p,stamp,delayed));
    }
    p.frameAt=stamp;
    // After a busy main thread, the wall timer can run just before a
    // queued presentation. Recheck its warning on the first new visible
    // picture. A recovery still may be covering the decoder until then.
    if(p.checkOnPicture&&p.livePictureAt==null&&!document.hidden)
      alignLiveWall(players,performance.now(),p);
    if(!p.lastSample||stamp-p.lastSample>500){
      p.lastSample=stamp;
      const ranges=video.buffered;
      const buffer=ranges.length?ranges.end(ranges.length-1)-video.currentTime:null;
      const edge=p.hls?.playingDate;
      const nativeStart=!edge&&video.getStartDate?.();
      const edgeMs=edge?+edge:(+nativeStart+video.currentTime*1000);
      const latency=edgeMs>0&&Number.isFinite(edgeMs)?Math.max(0,now()-edgeMs):null;
      recentFeed.set(c.id,{quality,delivery:p.delivery,engine:p.engine,firstMs:p.firstMs,
        rtcRecoveryMs:p.rtcRecoveryMs,stamp,buffer,latency,attempt});
      if(recentFeed.size>128)recentFeed.delete(recentFeed.keys().next().value);
    }
  }
  if(!historical&&video.requestVideoFrameCallback){
    const sample=(stamp,meta)=>{
      if(!active())return;
      if(frameAdvanced(p,meta)){
        // Both are local performance timestamps. The camera clock and
        // upstream network are outside the interval that this measures.
        if(p.delivery==='rtc'&&Number.isFinite(meta.receiveTime)&&meta.receiveTime>0&&
           Number.isFinite(meta.expectedDisplayTime)&&meta.expectedDisplayTime>=meta.receiveTime){
          p.presentationMs=Math.round(meta.expectedDisplayTime-meta.receiveTime);
          p.wallDelay=p.wallDelay==null||stamp-(p.frameAt??0)>600||
            p.frameAt<(p.resumedAt||0)?p.presentationMs:.85*p.wallDelay+.15*p.presentationMs;
        }
        measuredFrame(stamp);
        // A presented frame can precede the first timeupdate by hundreds
        // of milliseconds, especially on WebKit MediaStreams.
        if(!p.ready)moving();
      }
      p.frameToken=video.requestVideoFrameCallback(sample);
    };
    p.frameToken=video.requestVideoFrameCallback(sample);
  }
  function playLive(){
    if(!active())return;
    blocked=false;
    if(!p.ready&&video.readyState>=2)progress=performance.now();
    video.play().catch(err=>{
      if(!active()||err.name==='AbortError')return;
      if(!video.muted){
        audioBlocked(p);
        return playLive();
      }
      if(err.name==='NotAllowedError'){
        blocked=true;
        indicator(t('Tap to play','Toca para reproducir'),playLive);
      }else fallback(t('Playback failed','Falló la reproducción'));
    });
  }
  video.addEventListener('error',()=>fallback(t('Media error','Error de video')+(video.error?.code?' '+video.error.code:'')));
  video.addEventListener('loadeddata',()=>{
    if(!active())return;
    updateQuality();
    p.refreshZones();
  });
  let syncNotice;
  p.showSync=(visible,stopped=false)=>{
    if(!visible){
      syncNotice?.remove();
      syncNotice=null;
    }else if(active()&&!p.clearGap){
      const text=historical?t('Syncing…','Sincronizando…'):stopped?
        t('Picture stalled','Imagen detenida'):p.unverifiedTime?
        t('Time unverified','Hora sin verificar'):t('Out of sync','Fuera de sincronía');
      const style=stopped?'syncNotice pictureStalled':'syncNotice';
      if(syncNotice){
        if(syncNotice.className!==style)syncNotice.className=style;
        if(syncNotice.textContent!==text)syncNotice.textContent=text;
        return;
      }
      syncNotice=document.createElement('span');
      syncNotice.className=style;
      syncNotice.setAttribute('role','status');
      syncNotice.textContent=text;
      media.appendChild(syncNotice);
    }
  };
  if(historical){
    p.target=p.base;
    // Validate the presented picture after a fast hold. WebKit can complete
    // the seek at the requested time but leave the prior frame on screen.
    // At most one earlier decode, followed by the exact original request.
    p.checkHold=(at,goal)=>{
      clearTimeout(p.holdTimer);
      if(p.holdRetry===at||!p.played||!video.requestVideoFrameCallback||players.length<2)return;
      p.holdTimer=setTimeout(()=>{
        if(!active()||!p.ready||ui.playing||ui.seek!==at||!video.paused||
            video.seeking||document.hidden||p.clearGap||!Number.isFinite(p.lastPicture))return;
        const error=p.lastPicture-goal;
        // Match the other decoded pictures too. A small lead and a
        // small lag can sum to several frames across a paused wall.
        const others=players.filter(q=>q!==p&&q.ready&&!q.dead&&!q.error&&!q.finished&&
          q.video.paused&&!q.video.seeking&&Number.isFinite(q.lastPicture)&&q.base<=at&&q.end>at)
          .map(q=>(q.base-at)/1000+q.lastPicture).filter(d=>Math.abs(d)<.32).sort((a,b)=>a-b);
        const center=others.length ? others[others.length>>1] : 0;
        if(error<=.018&&error>=-.072&&Math.abs(error-center)<.061)return;
        // Seek outside the compositor's rounding tolerance in
        // presentation time, including a compressed scan preview.
        const lead=Math.max(0,goal-.09*reviewScale(video));
        if(goal-lead<.001)return;
        p.holdRetry=at;
        p.frozenAt=null;
        p.pendingHold=true;
        p.showSync?.(true);
        video.currentTime=lead/reviewScale(video);
      },47);
    };
    video.addEventListener('seeked',()=>{
      if(!active()||!p.ready||video.seeking||ui.seek===null)return;
      if(p.alignSeek!=null){
        const cost=performance.now()-p.alignSeek;
        if(cost>=0&&cost<300)p.seekCost=.5*((p.seekCost??cost)+cost);
        p.alignSeek=null;
      }
      if(!ui.playing&&!p.pendingHold&&p.frozenAt===ui.seek)
        p.checkHold(ui.seek,(ui.seek-p.base)/1000);
      if(!ui.playing&&p.pendingHold){
        // Wait for the just-completed seek to reach the compositor.
        // Seeking synchronously in "seeked" can leave that earlier
        // picture stuck even though currentTime is already exact.
        p.pendingHold=false;
        const at=ui.seek;
        requestAnimationFrame(()=>{
          if(active()&&p.ready&&!ui.playing&&ui.seek===at)syncPlayback(p);
        });
      }
    });
    const webkit=reviewWebKit();
    p.flat=!!continuation?.resume || (continuation?.next ? continuation.flat : (webkit ? attempt<2 : attempt>0));
    p.lookup=new AbortController();
    p.watch=setTimeout(fallback,20000);
    indicator(t('Loading recording…','Cargando grabación…'));
    // A paused seek must also decode the selected frame. Never let the
    // beginning of a file take over the shared clock while seeking.
    let positioned=false;
    // Keep one mapping within each group of rates. Crossing the 4×
    // boundary reuses the downloaded bytes and the shared source time.
    p.nativeWebKit=webkit;
    p.smoothWindow=webkit&&!attempt;
    p.preloaded=!!continuation?.next;
    // WebKit occasionally needs a muted decode after a seek. Do not
    // start an idle speculative decoder or move a healthy paused frame.
    function warm(){
      if(!webkit||!active()||p.ready)return;
      clearTimeout(p.decodeTimer);
      p.decodeTimer=setTimeout(()=>{
        if(!active()||p.ready||ui.seek===null||!video.paused)return;
        p.warming=true;
        video.muted=true;
        video.play().catch(()=>{});
      },450);
    }
    function position(){
      if(!active()||p.ready||ui.seek===null||!p.end||!video.readyState||video.seeking)return;
      // A file can become ready between ruler ticks. Measure the peers
      // now, before seeking into it, rather than replaying the last tick.
      if(ui.playing&&players.length>1)ui.seek=reviewCursor(players,performance.now());
      if(ui.seek>=p.end)return restartRecording(p,ui.seek);
      const goal=Math.max(0,(ui.seek-p.base)/1000);
      const offset=Math.min(goal/reviewScale(video),Math.max(0,video.duration-.025));
      // Do this only once. While a slow seek decodes, the other cameras
      // keep advancing. Chasing them on every seeked can starve this tile.
      const tolerance=ui.playing&&continuation?.next ? (ui.speed>4&&players.length>1 ? .150:.034)*ui.speed : .0005;
      if(!positioned&&Math.abs(video.currentTime-offset)*reviewScale(video)>tolerance){
        positioned=true;
        video.currentTime=offset;
        return;
      }
      if(video.readyState<2)return;
      clearTimeout(p.watch);
      clearTimeout(p.decodeTimer);
      indicator('');
      p.ready=true;
      if(p.clearGap&&ui.seek<p.base){
        indicator(p.resume?
          t('Damaged video · Waiting for the next clear picture','Video dañado · Esperando la próxima imagen'):
          t('No recording at this time','Sin grabación a esta hora'));
      }
      p.warming=false;
      setPlayerSound(p,ui.sound===c.id);
      watchRecording(p,fallback);
      updateQuality();
      p.refreshZones();
      syncPlayback(p);
    }
    p.retune=rate=>{
      if(players.length>1&&(rate>4||video.reviewCopies?.[1]))return;
      if(!active()||!video.reviewCopies||reviewScale(video)===previewClock(rate))return;
      // The whole group re-cues when the local preview clock changes.
      // A hold issued on the previous movie must not satisfy a new seek.
      p.ready=false;
      p.joinedWall=false;
      p.cuedAt=null;
      p.frozenAt=p.holdRetry=p.lastPicture=null;
      p.alignSeek=null;
      clearTimeout(p.holdTimer);
      positioned=false;
      p.stopPicture?.();
      clearTimeout(p.pictureTimer);
      clearTimeout(p.watch);
      clearTimeout(p.decodeTimer);
      clearInterval(p.timer);
      if(p.frameToken!=null)video.cancelVideoFrameCallback?.(p.frameToken);
      p.watch=setTimeout(fallback,20000);
      p.reviewSpeaker?.stop();
      video.pause();
      selectRecordingClock(video,rate);
      warm();
    };
    function open(segment){
      if(!active())return;
      if(!segment){
        clearTimeout(p.watch);
        if(cam(c.id)?.recording&&canAwaitRecording(p.target,performance.now()-p.started)){
          indicator(t('Waiting for the recording…','Esperando la grabación…'));
          p.retry=setTimeout(()=>{
            p.retry=null;
            if(!active()||ui.seek===null)return;
            // If other cameras were ready, rejoin at the current cursor.
            p.target=ui.seek;
            p.watch=setTimeout(fallback,20000);
            recordingAt(p,p.target).then(open).catch(fallback);
          },3000);
          return;
        }
        p.finished=true;
        const recent=now()-p.target < (state.settings.segment_seconds+15)*1000;
        playerMessage(p,recent?t('Recent video may still be processing','El video reciente podría estar en proceso'):
          t('No recording at this time','Sin grabación a esta hora'));
        return;
      }
      p.segmentStart=segment.start_ms;
      if(continuation?.resume?.start===p.segmentStart && continuation.resume.at<segment.end_ms)
        p.resume=continuation.resume.at;
      p.base=p.flat?(video.reviewBase??windowStart(segment,p.target)):p.segmentStart;
      if(p.resume)p.base=Math.max(p.base,p.resume);
      if(ui.seek<p.base&&(p.resume||p.target<p.segmentStart)){
        // A lookup can return the next file early. Hide the later picture
        // before attaching it, including paused seeks and decoder warmup.
        video.style.opacity='0';
        p.clearGap=()=>{video.style.opacity='';indicator('');p.clearGap=null;};
      }
      p.end=p.flat?Math.min(segment.end_ms,p.base+(video.reviewWindowMS||12000)):segment.end_ms;
      video.addEventListener('ended',()=>{
        // At 4× waiting for the next ruler tick can lose 800 ms of
        // footage. Hand off on the boundary itself. A damaged or short
        // file is not allowed to move other cameras across a gap.
        if(!active()||!p.ready||ui.seek===null||!ui.playing||document.hidden||dragging||sampleGrid())return;
        if(!players.some(q=>q!==p && q.ready && !q.dead && !q.finished && !q.error && q.base<=ui.seek &&
            !q.video.paused && performance.now()-q.lastFrame<850) &&
           Math.abs(p.base+reviewSeconds(video)*1000-p.end)<150 && p.end-ui.seek<350+250*ui.speed)
          ui.seek=Math.max(ui.seek,p.end);
        syncPlayback(p);
      });
      for(const event of ['loadedmetadata','loadeddata','canplay','seeked'])video.addEventListener(event,position);
      if(!continuation?.next)loadRecording(p,video,segment,p.target).then(warm).catch(fallback);
      else if(video.error)fallback();
      else { p.retune(ui.speed);position();warm(); }
    }
    if(continuation?.segment)open(continuation.segment);
    else recordingAt(p,p.target).then(open).catch(fallback);
    return;
  }
  indicator(recovery.recorderOnce&&wantsRTC(p)?t('Connecting via recorder…','Conectando con el grabador…'):
    c.live.snapshot?t('Preview · Connecting…','Vista previa · Conectando…'):t('Connecting…','Conectando…'));
  // Starting playback cannot depend on loadeddata. Some mobile players wait
  // for play() before fetching a first frame. Check progress after it too.
  const moving=()=>{
    if(!active()||!video.videoWidth||video.paused||video.readyState<2)return;
    if(video.requestVideoFrameCallback&&p.frameAt==null)return;
    // A live MediaStream can keep a fixed currentTime on WebKit. A new
    // presentation counts even if the clock stays at 0. Conversely, audio
    // can advance the clock while every incoming picture is dropped.
    const next=p.delivery!=='rtc'?video.currentTime:video.requestVideoFrameCallback?
      p.frameAt:displayedRTCFrames(video)??video.currentTime;
    if(next===position)return;
    position=next;
    if(!video.requestVideoFrameCallback)measuredFrame(performance.now());
    progress=performance.now();
    if(!p.ready||blocked){
      blocked=false;p.ready=true;
      if(p.delivery==='rtc'){
        p.releaseStart?.();
        tile.dataset.transport='rtc';
        rtcBackoff.delete(c.id);
        if(liveFailures.get(c.id)?.engine==='WebRTC')liveFailures.delete(c.id);
      }
      p.playedAt=progress;
      indicator('');updateQuality();
    }
  };
  video.addEventListener('timeupdate',moving);
  function recoverRTC(){
    if(p.cancelProbe||tile.dataset.wallHls)return;
    // Native HLS startup can outlast the entire WebRTC cooldown. Try a
    // muted peer in parallel, without tearing down the playlist on failure.
    if(!p.ready&&!(recovery.afterRTC&&p.engine&&p.delivery!=='rtc'))return;
    // An RTC connection to the rolling recorder playlist is a fallback
    // too. Rejoin the shared feed without waiting for this peer to die.
    if(p.delivery==='rtc'){
      if(p.ice?.source!=='recorder')return;
      const stamp=performance.now();
      if(stamp<p.probeAfter)return;
      // A tap that repeatedly starts then dies must not cause the tile
      // to alternate every few seconds while its recorder relay is good.
      if(stamp-p.playedAt<recovery.tapDelay)return;
      if(stamp-p.playedAt<1500&&stamp-Math.max(p.frameAt,p.resumedAt||0)<750)return;
    }
    if(!wantsRTC(p))return;
    probeRTC(p,next=>replaceFeed(p,quality,{passes:{},tries:0,holdUntil:0,
      tapDelay:next.tapOnly?Math.min(60000,(recovery.tapDelay||4000)*2):0,
      sharedRetryAt:recovery.sharedRetryAt,bufferSwitches:recovery.bufferSwitches,
      rtcRecoveryMs:recovery.rtcRecoveryMs,lostAt:recovery.lostAt},next));
  }
  p.resumeLive=(online=false)=>{
    if(document.hidden)return;
    if(online&&rtcEligible(p)&&p.delivery!=='rtc'){
      rtcBackoff.delete(c.id);
      recovery.rtcTries=0;
    }
    if(p.error)return p.retryNow?.();
    if(!active())return;
    if(p.leaseExpired?.())return rejoin();
    p.resumeLease?.();
    // Background tabs can suspend both playback and frame callbacks. Keep
    // the real last-frame timestamp for diagnostics while restarting the watchdog.
    progress=p.resumedAt=performance.now();
    if(p.ice?.source==='tap')p.cancelProbe?.();
    if(p.ready&&!blocked){
      if(ui.sound===p.c.id&&video.muted)setPlayerSound(p,true);
      if(video.paused)playLive();
      recoverRTC();
    }
  };
  const startRTC=peer||(!tile.dataset.wallHls&&wantsRTC(p));
  p.watch=setInterval(()=>{
    if(!active()||document.hidden||blocked||p.queued)return;
    moving();
    if(p.leaseExpired?.())return rejoin();
    recoverRTC();
    const stamp=performance.now(),elapsed=stamp-progress;
    const lastFrame=Math.max(p.frameAt??p.started,p.resumedAt||0);
    const frameAge=stamp-lastFrame;
    if(p.ready&&p.delivery==='rtc'&&frameAge<750&&!tile.dataset.wallHls&&p.audioProblem)
      tryAudioRTC(p,stamp,next=>replaceFeed(p,quality,{...recovery},next));
    else if(p.ready&&p.delivery==='rtc'&&frameAge<750&&!tile.dataset.wallHls&&p.slowWindows>=3)
      tryFresherRTC(p,stamp,next=>replaceFeed(p,quality,{...recovery},next),players);
    if(p.ready&&p.delivery==='rtc'&&frameAge>750){
      if(checkingLatency===p)p.cancelProbe?.();
      if(p.checkedFrame!==lastFrame){
        p.checkedFrame=lastFrame;
        p.checkStall?.();
      }else if(p.ice?.source==='tap'&&frameAge>=1250&&p.sampledFrame!==lastFrame){
        // Compare two video reports during this pause, with one renewal.
        p.sampledFrame=lastFrame;
        p.sampleRTC?.();
      }else if(p.ice?.source==='tap'&&frameAge>=2750&&p.undecodedSince>lastFrame&&
               p.recheckedFrame!==lastFrame){
        p.recheckedFrame=lastFrame;
        p.sampleRTC?.();
      }
    }
    const playlist=p.c.playlists?.[p.delivery||quality];
    const period=Math.max(p.targetSeconds||0,playlist?.target_s||0,playlist?.segment_s||0);
    // RTC has no playlist to refill. Once decoding has started, detect a
    // silent video stall without waiting through an HLS segment timeout.
    // A damaged IDR can leave a connected decoder waiting for the next
    // keyframe plus jitter. Give the original and a fresh decoder a single
    // bounded race. Neither packets nor a pending probe reset the deadline.
    const connectedTap=p.ready&&p.delivery==='rtc'&&p.ice?.source==='tap'&&
      ['connected','completed'].includes(p.ice.state);
    const waitingForIDR=connectedTap&&p.undecodedSince>lastFrame;
    // An element can stop presenting while its decoder and audio are
    // still advancing. Try a muted replacement on the same live feed
    // first. No new camera reader, no silent interval during negotiation.
    const stuckDisplay=connectedTap&&p.decodingSince>lastFrame&&!waitingForIDR;
    const idle=p.decoderIdleAt>lastFrame;
    // A second incomplete IDR can hold a two-second GOP for four
    // seconds. Only extend on fresh video traffic during that second GOP.
    // Keep the deadline relative to the last presented frame.
    const secondIDR=p.undecodedThrough>=lastFrame+2750;
    const rtcGrace=waitingForIDR?(secondIDR?4750:3500):stuckDisplay&&p.cancelProbe?3650:
      !idle?2500:p.ice?.state==='disconnected'?1500:2250;
    if((waitingForIDR&&frameAge>=1750||stuckDisplay&&frameAge>=1250)&&frameAge<=rtcGrace&&!p.cancelProbe&&
        stamp>=(p.probeAfter||0)&&!tile.dataset.wallHls&&wantsRTC(p)){
      p.probeAfter=stamp+4000;
      probeRTC(p,next=>replaceFeed(p,quality,{...recovery,lostAt:lastFrame},next));
    }
    const grace=p.ready&&p.delivery==='rtc'?rtcGrace:
      Math.min(18000,Math.max(p.ready?8500:10000,period*1500+2000));
    // After sleep or a network break the playhead can fall outside the rolling
    // playlist. Rejoin the live window once before discarding a working decoder.
    if(p.ready&&elapsed>1800&&p.catchup!==progress&&video.seekable.length){
      const i=video.seekable.length-1, end=video.seekable.end(i), start=video.seekable.start(i);
      if(video.currentTime<start||end-video.currentTime>Math.max(5,3*period)){
        p.catchup=progress;
        video.currentTime=Math.max(start,end-Math.max(1.5,period));
      }
    }
    if(elapsed>grace||(p.ready&&frameAge>(p.delivery==='rtc'?grace:Math.max(grace,10000)))){
      fallback(p.ready?t('Video stalled','Video detenido'):t('First frame timeout','Demora del primer cuadro'));
    }
    else if(p.ready&&p.delivery!=='rtc'&&liveMode(c)==='auto'&&quality!=='sub'&&p.c.live.sub&&
      (elapsed>3200||p.hls?.bandwidthEstimate>0&&p.c.streams?.main?.bitrate_bps>p.hls.bandwidthEstimate*1.2&&stamp-p.playedAt>5000)){
      rememberFailure(elapsed>3200?t('Video stalled','Video detenido'):t('Low bandwidth','Ancho de banda bajo'));
      replaceFeed(p,'sub',recovery);
    }
    else if(video.paused&&p.ready)playLive();
  },startRTC?250:recovery.afterRTC?500:1000);
  if(startRTC){
    p.engine='WebRTC';p.delivery='rtc';
    p.failPeer=fallback;
    p.audioChanged=()=>{if(active())soundButton(p,ui.sound===c.id);};
    if(peer){
      p.refreshZones();
      playLive();
      const age=performance.now()-p.previewAt;
      if(p.ice?.source==='tap'&&p.recoverPicture&&age>=0&&age<=130){
        watchPicture(p.previewAt,p.previewSteady);
      }else{
        delete p.previewAt;
        delete p.liveIntervals;
      }
      return;
    }
    if(document.hidden)return parkPeer();
    p.queued=true;
    queueRTC(p,()=>{
      p.queued=false;
      if(document.hidden)return parkPeer();
      // Start the media timeout now. Keep queue time in First frame.
      progress=performance.now();
      if(recovery.sharedOnce){p.tapOnly=true;delete recovery.sharedOnce;}
      try{openPeer(p,playLive,fallback);}catch{fallback(t('WebRTC unavailable','WebRTC no disponible'));}
    });
    return;
  }
  if(extraQuality(quality)){
    p.lease=true;
    let started=false;
    const renew=async()=>{
      if(!active())return;
      if(document.hidden){p.renew=setTimeout(renew,1500);return;}
      try{
        const res=await lease(p);
        if(!active())return;
        if(res.state==='busy')return fallback(t('Preview busy','Vista previa ocupada'));
        if(res.ready&&!started){started=true;progress=performance.now();startLive();}
        if(active())p.renew=setTimeout(renew,res.ready?6000:450);
      }catch{if(active())fallback();}
    };
    renew();
  }else if(c.live[quality]||pictureMode(c,quality))startLive();
  else if(c.recording||c.status==='starting'||c.status==='reconnecting'||c.worker_state==='starting'){
    const check=async()=>{
      if(!active())return;
      try {
        const fresh=await api('ready?cam='+c.id);
        if(!active())return;
        Object.assign(p.c.live,fresh);
        if(fresh[quality]||pictureMode(p.c,quality))return startLive();
        // With no live playlist there is nothing to play or probe in parallel.
        // Honor the RTC backoff, but don't also wait for a first HLS frame
        // from a player that was never started.
        if(recovery.afterRTC&&!document.hidden&&!tile.dataset.wallHls&&wantsRTC(p))
          return replaceFeed(p,quality,recovery);
        p.checkReady=setTimeout(check,500);
      }catch{if(active())fallback();}
    };
    check();
  }else fallback();
  function startLive(){
  const native=!!video.canPlayType('application/vnd.apple.mpegurl');
  const library=window.Hls&&Hls.isSupported();
  const hevc=/^h(evc|265)$/i.test(liveProfiles(c).find(item=>item.id===quality)?.video_codec||c.video_codec);
  // Alternate engines on capable browsers if a stream fails to start.
  const pass=recovery.passes[quality]||0;
  const dual=native&&library;
  const preferPicture=Math.floor(pass/(dual?2:1))%2===0;
  const picture=pictureMode(p.c,quality)&&(preferPicture||!p.c.live.main);
  p.delivery=picture?'picture':quality;
  const src='/live/'+c.id+'/'+p.delivery+'/index.m3u8';
  // Avoid a second startup timeout on Safari after a WebRTC failure.
  const nativeFirst=hevc||recovery.afterRTC;
  const useNative=native&&(!library||(nativeFirst?pass%2===0:pass%2===1));
  if(useNative){
    p.engine='Native HLS';
    video.src=src;
    playLive();
  }else if(library){
    p.engine='Hls.js';
    video.disableRemotePlayback=true;
    p.hls=new Hls({maxBufferLength:12,maxMaxBufferLength:30,backBufferLength:3,liveSyncDurationCount:2,liveMaxLatencyDurationCount:5,
      maxLiveSyncPlaybackRate:1.06,manifestLoadingTimeOut:5500,manifestLoadingMaxRetry:1});
    p.hls.on(Hls.Events.LEVEL_LOADED,(_,data)=>{
      if(Number.isFinite(data.details?.targetduration))p.targetSeconds=data.details.targetduration;
    });
    p.hls.on(Hls.Events.BUFFER_CREATED,(_,data)=>{
      const audio=data.tracks?.audio;
      if(audio)p.audioCodec=audio.codec||'audio';
    });
    p.hls.on(Hls.Events.BUFFER_APPENDED,(_,data)=>{
      const ranges=data.timeRanges?.audio;
      if(data.type==='audio'&&ranges?.length){
        p.audioAt=performance.now();
        p.audioEnd=ranges.end(ranges.length-1);
      }
    });
    p.hls.on(Hls.Events.ERROR,(_,data)=>{
      if(data.fatal)fallback(Object.values(Hls.ErrorDetails||{}).includes(data.details)?data.details:'HLS');
    });
    p.hls.on(Hls.Events.MANIFEST_PARSED,playLive);
    p.hls.attachMedia(video);
    p.hls.loadSource(src);
  }else fallback();
  }
}
// Let WebKit decode a keyframe before presenting a non-keyframe seek.
const windowStart=(segment,at)=>Math.max(segment.start_ms,at-3000);
async function recoveryPoint(p,failed){
  const query=new URLSearchParams({cam:p.c.id,start:p.segmentStart,failed});
  const res=await fetch('/api/playback?'+query,{signal:p.lookup.signal,mode:'same-origin',cache:'no-store'});
  if(!res.ok)return null;
  const at=(await res.json()).resume_ms;
  return Number.isSafeInteger(at)&&at>p.segmentStart&&at>=failed-3000&&at<=failed+6500
    ?{at,start:p.segmentStart}:null;
}
// WebKit may turn its clock while still showing the first frame of a long
// fragmented file. Fetch a complete, independently seekable window once.
function selectRecordingClock(video,rate){
  const scale=video.reviewCopies[1]?1:previewClock(rate);
  video.defaultPlaybackRate=scale===1?1:rate/scale;
  reviewSource(video,video.reviewCopies[scale],scale);
}
async function loadRecording(p,video,segment,at){
  const query=new URLSearchParams({cam:p.c.id,start:segment.start_ms});
  const url='/api/playback.mp4?';
  if(!p.flat){video.src=url+query;return;}
  // A flat preload already contains the keyframe preroll in its MP4
  // edit. Let it decode from the start instead of queuing an extra seek
  // into a second movie while all the main players are advancing.
  const offset=video===p.video?p.base:Math.max(segment.start_ms,at);
  video.reviewBase=offset;
  query.set('at',offset);
  // Avoid creating a 1–2 second tail at the end of a movie. At 16×
  // that's less than a typical preload request. Balance the last two
  // windows without extending either request or crossing an index gap.
  const remaining=segment.end_ms-offset;
  let scan=p.smoothWindow&&ui.speed>4&&remaining>12000&&
    (remaining<=22000||remaining>=30000);
  const request=()=>{
    query.set('format',scan?'scan':'flat');
    return fetch(url+query,{signal:p.lookup.signal,mode:'same-origin',cache:'no-store'});
  };
  let res=await request();
  // On a busy recorder, older server or oversized 22 s window, try the
  // ordinary 12 s preview once. Never turn an authorization error into a retry.
  if(scan&&(res.status===400||res.status===503)&&!p.dead&&!p.error&&!p.lookup.signal.aborted){
    scan=false;
    res=await request();
  }
  if(!res.ok||!res.headers.get('Content-Type')?.startsWith('video/mp4'))throw Error('Recording unavailable');
  const blob=await res.blob();
  if(p.dead||p.error||p.lookup.signal.aborted)return;
  if(!blob.size||blob.size>24*1024*1024)throw Error('Invalid recording size');
  video.reviewWindowMS=scan?22000:12000;
  if(video===p.video)p.end=Math.min(segment.end_ms,offset+video.reviewWindowMS);
  const copies=p.smoothWindow?await reviewCopies(blob,players.length>1).catch(()=>null):null;
  if(p.dead||p.error||p.lookup.signal.aborted)return;
  if(copies){
    video.reviewCopies=copies;
    // Seeking a muted sample works on the normal clock as well.
    // Keep its header so a large wall can instantly resume with audio.
    selectRecordingClock(video,players.length>1&&ui.speed>4?1:ui.speed);
  }else{
    video.defaultPlaybackRate=ui.speed;
    reviewSource(video,blob,1);
  }
}
function watchRecording(p,retry){
  const video=p.video;
  p.lastFrame=performance.now();
  p.alignAt=p.lastFrame;
  p.alignFrames=0;
  p.paintCount=0;
  p.smallDrift=0;
  p.inFlight=null;
  p.lastAdjustment=null;
  p.latePictures=0;
  let last=-1;
  function progress(time){
    if(time===last)return;
    const stamp=performance.now();
    if(p.primaryDuringRecovery)p.primaryDuringRecovery(stamp);
    else p.stopPicture?.();
    clearTimeout(p.pictureTimer);
    p.lastFrame=stamp;
    p.alignFrames=Math.min(2,p.alignFrames+1);
    last=time;
    if(!video.requestVideoFrameCallback||!ui.playing||video.paused)return;
    const speed=ui.speed;
    // Fast scan may intentionally skip a GOP. The real-time rescue
    // images would already be out of date at these speeds.
    if(speed>4)return;
    const wait=Math.max(225,160/speed,Math.ceil((p.nextPicture||0)-p.lastFrame));
    // While WebKit waits for a decodable keyframe, the audio clock can
    // still advance. Only cover that interval, never a paused or held seek.
    const clock=()=>p.base+reviewSeconds(video)*1000;
    const then=clock();
    p.pictureTimer=setTimeout(()=>{
      if(p.dead||p.error||!p.ready||document.hidden||!ui.playing||speed!==ui.speed||
        ui.seek===null||video.paused||video.seeking||video.ended||time!==last)return;
      const at=Math.round(clock());
      if(p.stopPicture||at-then<90||at<p.segmentStart||at>=p.end-150||Math.abs(at-ui.seek)>750*speed)return;
      const query=new URLSearchParams({cam:p.c.id,start:p.segmentStart,format:'pictures',at,rate:speed});
      p.nextPicture=performance.now()+1450;
      recoverPicture(p,'playback.mp4?'+query,null,{clock,speed});
    },wait);
  }
  function sample(_,frame){
    if(p.dead||p.error)return;
    p.lastPicture=frame.mediaTime*reviewScale(video);
    // The audio clock can differ from the actual presentation of the
    // video by more than one picture. Estimate that offset only while
    // frames advance steadily. An old callback must not adjust a seek.
    if(p.ready&&ui.playing&&!video.paused&&!video.seeking&&
       frame.mediaTime!==last&&Number.isFinite(frame.expectedDisplayTime)){
      p.played=true;
      const dt=performance.now()-frame.expectedDisplayTime;
      const age=(reviewSeconds(video)-p.lastPicture)/ui.speed-dt/1000;
      if(p.paintRate!==ui.speed){
        p.paintCount=0;
        p.paintRate=ui.speed;
        p.latePictures=0;
      }
      // Some decoders keep reporting the requested transport rate while
      // pictures queue up at half speed. Count fresh presented frames,
      // not timer ticks or the pending callback from an older seek.
      p.latePictures=ui.speed>4&&age>.135&&dt>=-90&&dt<100 ?
        Math.min(4,(p.latePictures||0)+1) : 0;
      if(dt>=-90&&dt<100&&Math.abs(age)<.12){
        p.paintLag=p.paintCount ? .85*p.paintLag+.15*age:age;
        p.paintCount=Math.min(8,(p.paintCount||0)+1);
      }
    }
    if(p.ready&&!ui.playing&&ui.seek!==null&&p.frozenAt===ui.seek&&
       video.paused&&!video.seeking&&!p.pendingHold)
      p.checkHold?.(ui.seek,(ui.seek-p.base)/1000);
    progress(frame.mediaTime);
    p.frameToken=video.requestVideoFrameCallback(sample);
  }
  if(video.requestVideoFrameCallback)p.frameToken=video.requestVideoFrameCallback(sample);
  p.timer=setInterval(()=>{
    const stamp=performance.now();
    if(!ui.playing||document.hidden||ui.seek<p.base||video.ended){
      p.lastFrame=stamp;
      return;
    }
    if(!video.requestVideoFrameCallback)progress(video.currentTime);
    if(stamp-p.lastFrame>3500)retry();
  },500);
}
async function recordingAt(p,start){
  const res=await fetch('/api/playback?'+new URLSearchParams({cam:p.c.id,start}),{
    signal:p.lookup.signal,cache:'no-store',mode:'same-origin'
  });
  if(!res.ok)throw Error('Recording lookup failed');
  const segment=await res.json();
  if(segment.start_ms===null&&segment.end_ms===null)return null;
  if(!Number.isSafeInteger(segment.start_ms)||!Number.isSafeInteger(segment.end_ms)||
      segment.end_ms<=Math.max(start,segment.start_ms))throw Error('Invalid recording interval');
  return segment;
}
function changeReviewRate(rate){
  if(!reviewRates.includes(rate))return;
  ui.speed=rate;
  if(ui.seek!==null){
    for(const p of players){
      if(p.dead||p.error||p.finished||p.base==null)continue;
      const scanned=p.scanCanvas||p.scanHidden;
      const batch=ui.playing&&typeof sampleGrid==='function'&&sampleGrid();
      // Never ask WebKit to start accelerated playback just before a seek.
      // The movie clock can advance while the surface stays on the last
      // picture from the previous speed.
      if(batch&&!p.video.paused)p.video.pause();
      if(scanned&&!batch)clearBatch(p);
      p.retune?.(rate);
      // While presenting a sheet, the decoder may already be seeking to
      // a future sample. Resume all of them at the last *visible* time.
      if(scanned&&ui.playing&&!batch&&p.ready&&p.base<=ui.seek&&ui.seek<p.end){
        p.joinedWall=false;
        p.cuedAt=null;
        p.alignAt=performance.now();
        p.alignFrames=p.paintCount=0;
        p.lastAdjustment=p.inFlight=null;
        const offset=(ui.seek-p.base)/1000;
        if(p.video.seeking||Math.abs(reviewSeconds(p.video)-offset)>.001)
          p.video.currentTime=offset/reviewScale(p.video);
      }
      if(p.media&&p.c)setPlayerSound(p,ui.sound===p.c.id);
      setVideoRate(p.video,batch?1:rate);
      // A preloaded file can span several changes of speed. WebKit reads
      // its default when play starts, before the play promise settles.
      if(p.next){
        if(!(players.length>1&&(rate>4||p.next.reviewCopies?.[1]))&&p.next.reviewCopies&&reviewScale(p.next)!==previewClock(rate)){
          selectRecordingClock(p.next,rate);
          cueNextRecording(p,p.next,p.nextSegment);
        }
        p.next.defaultPlaybackRate=(batch?1:rate)/reviewScale(p.next);
        setVideoRate(p.next,batch?1:rate);
      }
    }
  }
  for(const pick of $$('select.reviewSpeed'))pick.value=String(rate);
  const control=$('#timeline .speed');
  if(control){
    control.innerHTML=rateLabel(rate)+icon('chevron-down',13);
    control.title=t('Playback speed','Velocidad de reproducción')+' · '+rateLabel(rate);
    control.setAttribute('aria-label',control.title);
  }
}
function playRecording(p){
  const v=p.video;
  // WebKit can expose the requested rate after a paused seek while the
  // decoder starts at the original rate. Start from its matching clock,
  // then commit the current choice when playback actually begins.
  const restore=v.paused&&reviewWebKit()&&v.playbackRate!==v.defaultPlaybackRate;
  if(restore)v.playbackRate=v.defaultPlaybackRate;
  v.play().then(()=>{
    if(restore&&p.video===v&&!p.dead&&!p.error&&!p.finished&&!v.paused&&ui.playing&&ui.seek!==null)
      setVideoRate(v,ui.speed);
  }).catch(err=>{
    // A fast seek, pause or disposal can reject the previous play promise.
    // Only an actual autoplay refusal should ask the listener for another tap.
    if(err.name!=='NotAllowedError'||p.video!==v||p.dead||p.error||p.finished||!ui.playing||
       ui.seek===null||ui.sound!==p.c.id||p.video.muted)return;
    audioBlocked(p);
    if(p.video.paused)playRecording(p);
  });
  p.reviewSpeaker?.sync();
}
function cueNextRecording(p,next,segment){
  // Decode from the keyframe without playing the speculative video.
  const offset=p.end-(p.flat?(next.reviewBase??windowStart(segment,p.end)):segment.start_ms);
  if(offset<=0)return;
  const cue=()=>{
    if(p.next===next&&!p.dead&&!p.error&&next.duration*1000*reviewScale(next)>offset)
      next.currentTime=offset/1000/reviewScale(next);
  };
  if(next.readyState)cue();
  else next.addEventListener('loadedmetadata',cue,{once:true});
}
function alignRecording(p,goal,stamp){
  const v=p.video;
  if(v.seeking){
    if(!ui.playing)p.pendingHold=true;
    return 1;
  }
  const visible=ui.playing && p.paintRate===ui.speed && p.paintCount>=6 && stamp-p.lastFrame<220;
  const bias=visible ? p.paintLag*Math.min(4,ui.speed) : 0;
  const drift=reviewSeconds(v)-goal-bias;
  if(!Number.isFinite(drift))return 1;
  const magnitude=Math.abs(drift);
  if(!ui.playing){
    // A paused tile exposes a decoded picture, not the transport clock.
    // Commit the same absolute instant once even after a fast scan.
    p.pendingHold=false;
    p.joinedWall=false;
    p.cuedAt=null;
    p.inFlight=null;
    p.lastAdjustment=null;
    p.smallDrift=0;
    if(p.frozenAt===ui.seek)return 1;
    p.frozenAt=ui.seek;
    p.latePictures=0;
    p.stopPicture?.();
    clearTimeout(p.pictureTimer);
    p.showSync?.(false);
    if(magnitude<.0005&&!p.played)return 1;
    p.checkHold?.(ui.seek,goal);
  }else{
    p.pendingHold=false;
    p.frozenAt=null;
    p.holdRetry=null;
    clearTimeout(p.holdTimer);
    const elapsed=stamp-p.alignAt;
    const grouped=typeof players!=='undefined'&&players.length>1;
    const stale=stamp-p.lastFrame>850;
    const scale=Math.max(1,ui.speed);
    const distance=magnitude/scale;
    const seekingPicture=p.alignFrames<2&&elapsed<1100;
    const blocked=stale&&drift>0;
    const overdue=grouped&&ui.speed>4&&p.paintRate===ui.speed&&p.latePictures>=3&&elapsed>680&&
      stamp-p.lastFrame<230&&goal-p.lastPicture>.105*scale;
    if(grouped)p.showSync?.(overdue || stale || (distance>.18&&elapsed>260));
    // Preserve recovery and avoid starvation during the first decode.
    const fresh=grouped&&p.lastAdjustment==null;
    if(blocked||elapsed<(fresh?185:480)||seekingPicture)return 1;
    if(grouped){
      // A decoder can report a brief lead before delivering the frame.
      // Recheck small errors on the next tick, keeping the requested
      // rate constant even with WebKit audio time stretching.
      if(p.inFlight!=null){
        if(distance<.14)
          p.costHint=Math.max(0,Math.min(95,p.inFlight-1000*drift/scale));
        p.inFlight=null;
      }
      const scanning=ui.speed>4, large=players.length>4;
      // Settle a dense wall by changing only the silent decoders.
      // A random seek can cost more than a one-frame correction.
      if(large&&!p.nativeWebKit&&!p.smoothWindow&&p.joinedWall&&ui.speed>=1&&ui.speed<=4&&
         !v.paused&&stamp-p.lastFrame<150&&distance<.245&&p.end-ui.seek>120*scale){
        if(!v.muted&&distance<.115)return 1;
        if(v.muted){
          if(distance<.008||(distance<.016&&!p.trimming))return 1;
          // A delayed start needs to catch up before several new frames pass.
          const pull=ui.speed===1&&drift<-.10 ? .65:Math.min(.48,5*distance);
          return drift>0?1-pull:1+pull;
        }
      }

      const limit=scanning ? (large ? .120:.042) : ui.speed>1 ? .040 : .033;
      // A new movie can start a little earlier on one tile. At 2× a
      // corrective seek may cost more than the error, especially with
      // several GOPs decoding at once. Nudge only moving, silent tracks
      // on a continuous clock. Never alter the selected soundtrack.
      if(!p.nativeWebKit&&!p.smoothWindow&&ui.speed>1&&ui.speed<=4&&p.joinedWall&&v.muted&&
         !v.paused&&visible&&distance<.145&&p.end-ui.seek>180*scale&&stamp-p.lastFrame<130){
        if(magnitude<.012 || (magnitude<.035&&!p.trimming))return 1;
        const correction=distance>.055 ? .10 : distance>.022 ? .055 : .025;
        return drift>0?1-correction:1+correction;
      }
      // Avoid a second seek during a prepared handoff while the output
      // device and compositor settle on the speed of the new segment.
      if(p.preloaded&&!p.nativeWebKit&&!p.smoothWindow&&fresh&&ui.speed>1&&ui.speed<=4&&elapsed<630&&distance<.155)
        return 1;
      if(scanning&&large&&(elapsed<1080||distance<.315))return 1;
      // At full wall density an extra round of random seeks can starve
      // all the decoders. Converge small visual errors progressively on
      // silent, advancing tiles. Keep the selected microphone unchanged.
      // WebKit can jump directly to the next IDR on a small rate
      // change just after opening a file. Keep its native clock at 1×.
      if(!p.nativeWebKit&&!p.smoothWindow&&large&&ui.speed===1&&p.joinedWall&&v.muted&&!v.paused&&visible&&
         distance<.145&&p.end-ui.seek>180&&stamp-p.lastFrame<160){
        if(distance<.014 || (distance<.028&&!p.trimming))return 1;
        return drift>0 ? .95:1.05;
      }
      // Correct an actual picture outlier. Minor one-tick differences
      // between reported player clocks can vanish on the very next frame.
      if(!scanning&&large&&distance<.115&&
        (elapsed<580||stamp-p.lastFrame>150||!Number.isFinite(p.lastPicture)||
          Math.abs(p.lastPicture+(stamp-p.lastFrame)/1000*scale-goal)<.072*scale))return 1;
      if(!overdue&&distance<limit){p.smallDrift=0;return 1;}
      if(!overdue&&distance<.115){
        if(Math.sign(p.smallDrift||0)!==Math.sign(drift)){p.smallDrift=drift;return 1;}
        if(!fresh&&elapsed<780)return 1;
      }
      if(p.end-ui.seek<Math.max(150,190*scale)&&distance<.18)return 1;
      // Avoid a swarm of unnecessary simultaneous GOP decodes. Keep
      // measuring the others while a single decoder makes a small seek.
      if(!overdue&&(ui.speed>1||large)&&distance<.21&&players.some(q=>q!==p&&q.ready&&!q.dead&&
        !q.finished&&!q.error&&(q.video.seeking||stamp-q.lastAdjustment<55&&q.lastAdjustment!=null)))return 1;
      p.smallDrift=0;
      p.lastAdjustment=stamp;
    }else if(magnitude<=Math.max(.45,.14*ui.speed))return 1;
  }
  p.alignAt=stamp;
  p.alignFrames=0;
  p.stopPicture?.();
  clearTimeout(p.pictureTimer);
  // Learn the effective seek delay from the next moving pictures. A
  // seeked event alone does not include decoder/compositor startup.
  const cost=p.costHint??Math.min(75,p.seekCost??(p.played&&p.lastAdjustment!=null?(ui.speed<=2?9:28):0));
  const lead=ui.playing?cost*ui.speed/1000:0;
  p.inFlight=ui.playing&&p.lastAdjustment!=null?cost:null;
  const when=Math.min(goal+lead,Math.max(goal,(p.end-p.base-25)/1000));
  p.paintCount=0;
  p.latePictures=0;
  p.alignSeek=ui.playing?stamp:null;
  v.currentTime=Math.max(0,when)/reviewScale(v);
  return 1;
}
// Use the middle of the advancing clocks. A single stalled or premature
// decoder must not pull the other cameras across a file boundary.
function reviewCursor(current,stamp){
  if(current.some(p=>p.scanCanvas||p.scanHidden))return ui.seek;
  const times=[];
  for(const p of current){
    const v=p.video;
    if(p.dead||p.error||!p.ready||p.finished||p.base>ui.seek||
       v.seeking||v.paused||v.readyState<2||stamp-p.lastFrame>850)continue;
    const lag=p.paintRate===ui.speed&&p.paintCount>=6&&stamp-p.lastFrame<220 ?
      p.paintLag*Math.min(4,ui.speed) : 0;
    const at=p.base+(reviewSeconds(v)-lag)*1000;
    if(Number.isFinite(at))times.push(Math.min(p.end,Math.round(at)));
  }
  times.sort((a,b)=>a-b);
  // Follow the selected microphone only when it agrees with the wall.
  // A buffering tile must never become the reference for the others.
  let at=times[Math.floor(times.length/2)];
  if(times.length&&current.length>4&&ui.sound&&ui.speed>=1&&ui.speed<=4){
    const voice=current.find(p=>p.c?.id===ui.sound);
    if(voice&&!voice.nativeWebKit&&!voice.smoothWindow&&!voice.dead&&!voice.error&&voice.ready&&voice.base<=ui.seek&&
       !voice.finished&&!voice.video.paused&&!voice.video.seeking&&voice.video.readyState>=2&&
       stamp-voice.lastFrame<135){
      const sound=voice.base+Math.round(1000*reviewSeconds(voice.video));
      if(Math.abs(sound-at)<105*ui.speed)at=Math.min(sound,voice.end);
    }
  }
  return times.length?Math.max(ui.seek,at):ui.seek;
}
function startReviewGroup(p){
  if(typeof players==='undefined'||players.length<2||p.joinedWall)return false;
  // Resolve the initial seek before starting the wall. Never hold running
  // cameras for a late join, a missing file, or an unavailable camera.
  const active=players.filter(q=>!q.dead&&!q.error&&!q.finished);
  if(active.some(q=>q.joinedWall))return false;
  const now=performance.now();
  p.cuedAt??=now;
  if(active.some(q=>!q.ready||q.video.seeking)&&
      active.every(q=>now-(q.cuedAt??now)<650))return true;
  for(const q of active){
    if(!q.ready||q.video.seeking||q.base>ui.seek||q.end<=ui.seek)continue;
    q.joinedWall=q.played=true;
    if(q.video.paused)playRecording(q);
  }
  return p.joinedWall;
}
// A dense 1520p wall can outrun the decoders at 8× and 16×. An HTML
// media clock can advance while its pictures are still seconds behind.
// Ask for the same source instant on every tile, then paint together.
// A stalled feed gets a notice; it never holds the healthy feeds forever.
let scanBatch=null;
function sampleGrid(){
  if(!ui.playing||ui.seek===null||typeof players==='undefined'||players.length<2)return false;
  if(ui.speed>4)return true;
  return ui.speed>=2&&players.every(p=>p.dead||p.finished||p.error||
    p.smoothWindow&&(!p.ready||p.video.playbackObject));
}
function clearBatch(p){
  p.scanCanvas?.remove();
  p.scanCanvas=null;
  p.scannedAt=null;
  if(p.scanHidden){p.video.style.visibility='';p.scanHidden=false;}
}
function scanSurface(p){
  if(!p.scanCanvas){
    const c=document.createElement('canvas');
    c.className='reviewSample';
    c.setAttribute('aria-hidden','true');
    p.media.appendChild(c);
    p.scanCanvas=c;
  }
  return p.scanCanvas;
}
function collectSample(p,at){
  if(p.dead||p.error||p.finished||!p.ready||p.base>at)return null;
  let v=p.video,base=p.base;
  if(at>=p.end){
    const segment=p.nextSegment;
    if(!p.next||p.next.error||!segment||segment.start_ms>at||at>=segment.end_ms)return null;
    v=p.next;
    base=v.reviewBase??segment.start_ms;
  }
  const offset=(at-base)/1000;
  if(offset<0||!v.readyState||v.seeking||offset>=v.duration*reviewScale(v))return null;
  if(!v.paused)v.pause();
  if(v.sampleAt!==at||Math.abs(reviewSeconds(v)-offset)>.032){
    v.sampleAt=at;
    v.sampleSince=performance.now();
    v.sampleRetryAt=null;
    v.staleFrameAt=null;
    v.staleSeenAt=null;
    if(Math.abs(reviewSeconds(v)-offset)>.001){
      v.currentTime=offset/reviewScale(v);
      return null;
    }
  }
  if(v.readyState<2||!v.videoWidth||!v.videoHeight||Math.abs(reviewSeconds(v)-offset)>.032)return null;
  // A completed seek does not mean WebKit has replaced the picture yet.
  // Wait for the actual presentation time on a mounted, observed decoder.
  // Offscreen successors may receive no video frame callbacks at all.
  if(v===p.video&&v.requestVideoFrameCallback&&Number.isFinite(p.lastPicture)&&
     Math.abs(p.lastPicture-offset)>Math.max(.102,1/(Number(p.c?.fps)||12)+.015)&&
     !coversReviewTime(v.reviewCopies?.frames,p.lastPicture,offset)){
    v.staleFrameAt=at;
    const stamp=performance.now();
    v.staleSeenAt??=stamp;
    // A slow fragmented seek can finish immediately before the compositor
    // callback. Give it one paint before asking for a second seek.
    if(v.sampleRetryAt==null&&stamp-v.sampleSince>75&&stamp-v.staleSeenAt>=28){
      v.sampleRetryAt=stamp;
      if(offset+.001<v.duration*reviewScale(v))v.currentTime=(offset+.001)/reviewScale(v);
    }
    return null;
  }
  v.staleFrameAt=null;
  return v;
}
function drawSample(p,v,at){
  const surface=scanSurface(p);
  const w=Math.min(ui.speed>4||players.length>4?896:1344,v.videoWidth);
  const h=Math.max(1,Math.round(w*v.videoHeight/v.videoWidth));
  if(surface.width!==w||surface.height!==h){surface.width=w;surface.height=h;}
  try{
    const g=surface.getContext('2d',{alpha:false});
    g.drawImage(v,0,0,w,h);
  }catch{
    clearBatch(p);
    return false;
  }
  p.scannedAt=at;
  p.committedAt=performance.now();
  if(p.scanHidden){p.video.style.visibility='';p.scanHidden=false;}
  p.lastFrame=performance.now();
  p.played=true;
  p.frozenAt=null;
  p.showSync?.(false);
  return true;
}
function advanceScan(current,stamp){
  if(!scanBatch||scanBatch.rate!==ui.speed||ui.seek!==scanBatch.last||stamp-scanBatch.stamp>850){
    const prior=scanBatch;
    scanBatch={last:ui.seek,origin:ui.seek,rate:ui.speed,began:stamp,stamp};
    // On entry to silent scan, keep a visible sheet even if it came
    // from a sampled 2×–4× wall with sound. Finish a close, in-flight
    // sample when due at the new rate. Drop a distant one on slowdown.
    if(prior?.painted&&prior.rate!==ui.speed&&prior.rate>=2&&ui.speed>4&&
       prior.last===ui.seek&&stamp-prior.stamp<250&&current.length>1&&
       current.every(p=>p.scanCanvas&&!p.scanHidden&&p.scannedAt===ui.seek)){
      scanBatch.painted=true;
      if(!(prior.target>ui.seek&&prior.target-ui.seek<=240*ui.speed))return;
      scanBatch.target=prior.target;
      scanBatch.since=prior.since;
      scanBatch.refreshed=prior.refreshed;
    }
  }
  const scan=scanBatch;
  scan.stamp=stamp;
  if(scan.target==null){
    scan.since=stamp;
    scan.refreshed=false;
    scan.target=scan.origin+Math.round((stamp-scan.began)*scan.rate);
  }
  const at=scan.target;
  if(at>scan.origin+Math.round((stamp-scan.began)*scan.rate))return;
  const images=current.map(p=>collectSample(p,at));
  const count=images.filter(Boolean).length;
  // WebKit may signal seeked one paint before the picture arrives.
  // Give the individual retry time to present before redirecting every
  // decoder. Never reset the wall deadline or discard a near-ready sheet.
  if(count<images.length&&scan.painted&&!scan.refreshed&&stamp-scan.since<210&&
     current.some(({smoothWindow,video:v})=>smoothWindow&&v.staleFrameAt===at&&
       !v.seeking&&v.sampleRetryAt!=null&&stamp-v.sampleRetryAt>=40)){
    scan.target=scan.origin+Math.round((stamp-scan.began)*scan.rate);
    scan.refreshed=true;
    return;
  }
  const waiting=players.some(p=>!p.ready&&!p.error&&!p.dead&&!p.finished);
  // Two decoders still seeking this same sample can reflect a busy
  // WebKit process. Let both finish within one bounded window, even
  // after the first returns. A lone stuck camera gets no extra time.
  if(stamp-scan.since>=240&&count+2<=images.length&&current.filter(p=>
     p.smoothWindow&&p.video.sampleAt===at&&p.video.seeking).length>=2)scan.busyAt=at;
  const patience=scan.rate>4&&current.length>4 ? 490 : scan.busyAt===at ? 450 : 370;
  if((count<images.length||waiting)&&stamp-scan.since<patience)return;
  const stalled=!count && current.some(p=>p.base<=at&&at<p.end);
  if(stalled&&stamp-scan.since<550)return;
  // No callback or await between drawing the tiles. Never show an old
  // image with a new time, even across an unavailable recording.
  current.forEach((p,i)=>{
    const v=images[i];
    if(v&&drawSample(p,v,at))return;
    clearBatch(p);
    p.video.style.visibility='hidden';
    p.scanHidden=true;
    p.showSync?.(true);
  });
  // Let normal recovery retry a stalled decoder at the held time.
  // When a real gap begins the lookup below can move to its next file.
  if(stalled){
    scan.began=stamp;
    scan.origin=at;
    return;
  }
  if(!scan.painted){
    scan.origin=at;
    scan.began=stamp;
    scan.painted=true;
  }
  if(scan.rate<=4&&scan.lastPaint!=null){
    const gap=stamp-scan.lastPaint;
    if(gap>0&&gap<150)scan.period=(scan.period??gap)*.7+gap*.3;
  }
  scan.lastPaint=stamp;
  scan.last=ui.seek=at;
  scan.target=null;
}
function followBoundary(p,edge){
  const at=ui.seek;
  if(!ui.playing||players.length<2||p.joinTimer||edge<=at||
      edge-at>=135*ui.speed||ui.speed>4)return;
  p.joinTimer=setTimeout(()=>{
    p.joinTimer=null;
    if(p.dead||p.error||p.finished||!p.ready||ui.seek===null||!ui.playing||
       document.hidden||dragging||!players.includes(p))return;
    const cursor=reviewCursor(players,performance.now());
    if(cursor<=at)return;
    ui.seek=cursor;
    syncPlayback(p);
  },Math.max(6,Math.ceil((edge-at)/ui.speed)));
}
function syncPlayback(p) {
  if(!ui.playing||ui.speed<2||!sampleGrid()){
    if(p.scanCanvas||p.scanHidden)clearBatch(p);
    if(typeof scanBatch!=='undefined')scanBatch=null;
  }
  if(!p.ready||p.error||p.dead||p.finished||ui.seek===null)return;
  const v=p.video, goal=(ui.seek-p.base)/1000;
  // Honor a hold even on a truncated tail or at a prepared boundary.
  if(!ui.playing&&!v.paused)v.pause();
  p.reviewSpeaker?.sync();
  // A prepared item can arrive a fraction before its own start. At
  // 16x a 90 ms ruler tick would let other cameras run 1.44 s ahead.
  // Recheck their actual media time at this boundary. Never predict
  // across a gap, wake up paused media or spin if all peers are stuck.
  if(goal>=0||!ui.playing){clearTimeout(p.joinTimer);p.joinTimer=null;}
  if(goal<0){
    // A fast decoder may already have switched files when the user
    // pauses the wall. Ask for the file containing that precise instant
    // once. Never advance peers to the beginning of the prepared video.
    // If the fresh lookup itself starts later, respect the genuine gap.
    if(!ui.playing&&!p.clearGap&&p.target>ui.seek)return restartRecording(p,ui.seek);
    followBoundary(p,p.base);
    if(!v.paused)v.pause();
    if(!p.clearGap&&!p.waitingForStart){
      p.waitingForStart=true;
      v.style.visibility='hidden';
      p.showSync?.(true);
    }
    return;
  }
  if(p.waitingForStart){v.style.visibility='';p.waitingForStart=false;p.showSync?.(false);}
  p.clearGap?.();
  // A fast decoder can reach the end of a file between two ruler ticks.
  // Keep the outgoing frame in place for that fraction of a tick instead
  // of swapping it for a hidden, future video. Honor actual gaps below.
  if(ui.playing&&v.ended&&!sampleGrid()&&ui.seek<p.end&&p.end-ui.seek<135*ui.speed&&
     Math.abs(p.base+reviewSeconds(v)*1000-p.end)<150&&players.length>1){
    const stamp=performance.now();
    if(players.some(q=>q!==p&&q.ready&&!q.dead&&!q.error&&!q.finished&&q.base<=ui.seek&&
        !q.video.ended&&!q.video.paused&&stamp-q.lastFrame<850)){
      ui.seek=reviewCursor(players,stamp);
      if(ui.seek<p.end){followBoundary(p,p.end);return;}
    }
  }
  if(ui.seek>=p.end||(ui.playing&&v.ended&&!sampleGrid())||goal>=v.duration*reviewScale(v)){
    if(ui.playing||ui.seek>=p.end){
      const at=Math.max(ui.seek,p.end);
      const next=p.next && !p.next.error && p.nextSegment.end_ms>at ? p.next : null;
      if(next)p.next=null;
      restartRecording(p,at,0,next);
    }
    return;
  }
  const lead=ui.speed>4?Math.min(19000,1800*ui.speed):Math.min(10000,6000*Math.max(1,ui.speed));
  if(ui.playing&&!p.prepared&&p.end-ui.seek<lead){
    p.prepared=true;
    recordingAt(p,p.end).then(async segment=>{
      if(!segment||p.dead||p.error)return;
      const next=document.createElement('video');
      next.preload='auto';next.playsInline=true;next.muted=true;
      next.defaultPlaybackRate=ui.speed;
      await loadRecording(p,next,segment,p.end);
      if(p.dead||p.error){releaseMedia(next);return;}
      p.nextSegment=segment;
      p.next=next;
      cueNextRecording(p,next,segment);
      if(ui.sound===p.c.id&&next.reviewCopies?.audio&&ui.speed<=4)cueSpeaker(next);
    }).catch(()=>{}); // A speculative miss is retried at the boundary.
  }
  if(ui.playing&&ui.speed>=2&&sampleGrid()){
    if(!v.paused)v.pause();
    p.joinedWall=false;
    p.cuedAt=null;
    p.paintCount=0;
    p.trimming=false;
    setVideoRate(v,1);
    p.stopPicture?.();
    clearTimeout(p.pictureTimer);
    if(!p.scanCanvas&&!p.scanHidden&&v.readyState>=2&&!v.seeking){
      if(Math.abs(reviewSeconds(v)-goal)<=.055)drawSample(p,v,ui.seek);
      else {
        v.style.visibility='hidden';
        p.scanHidden=true;
        p.showSync?.(true);
      }
    }
    return;
  }
  const trim=alignRecording(p,goal,performance.now());
  p.trimming=trim!==1;
  if(p.trimming){
    const value=ui.speed*trim/reviewScale(v);
    if(v.playbackRate!==value)v.playbackRate=value;
  }else setVideoRate(v,ui.speed);
  if(ui.playing&&v.paused&&!startReviewGroup(p)){
    p.joinedWall=p.played=true;
    playRecording(p);
  }
}
function restartRecording(p,at,tries=0,next=null,resume=null){
  if(p.dead||!p.media.isConnected||ui.seek===null)return;
  const frame=next&&p.scannedAt===ui.seek?p.scanCanvas:null;
  disposePlayer(p);
  players=players.filter(x=>x!==p);
  p.media.replaceChildren();
  mountVideo(p.media,p.c,p.quality,{tries},{next,at:next?p.end:at,flat:p.flat,segment:next?p.nextSegment:null,resume});
  const tile=players.find(q=>q.media===p.media);
  if(frame&&tile&&sampleGrid()){
    tile.scanCanvas?.remove();
    tile.scanCanvas=frame;
    tile.scannedAt=ui.seek;
    tile.committedAt=p.committedAt;
    p.media.appendChild(frame);
  }
}
// Segment numbers, window positions and native currentTime values are
// independent. Map to the recorder's program date before comparing feeds.
function liveDate(p,tick){
  const v=p.video;
  if(!v||v.paused||v.seeking||v.readyState<2)return null;
  const edge=p.hls?.playingDate;
  const stamp=edge?+edge:+(v.getStartDate?.())+v.currentTime*1000;
  if(!Number.isFinite(stamp)||stamp<=0)return null;
  // On a writer restart the local player can rewind to zero before
  // HLS publishes the date for its new playlist. An old date attached to
  // a new movie would push a fresh picture several seconds into the future.
  const previous=p.programPoint;
  if(previous&&tick>=previous.tick&&tick-previous.tick<2500&&
      previous.seconds-v.currentTime>.8&&previous.date-stamp>1500&&
      tick-(p.lastWallSeek??-Infinity)>500){
    p.clockReset={previous,until:tick+1400};
  }
  p.programPoint={tick,seconds:v.currentTime,date:stamp};
  if(p.clockReset){
    const {previous:prior,until}=p.clockReset;
    if(tick<until&&prior.date-stamp>1500)return null;
    p.clockReset=null;
  }
  return stamp;
}
function returnToLiveRate(p){
  if(!p.wallRate)return;
  const v=p.video;
  if(v?.playbackRate===p.wallRate)v.playbackRate=1;
  p.wallRate=null;
}
function alignPlaylists(live,stamp){
  const positions=[];
  for(const p of live){
    p.playlistLate=p.unverifiedTime=false;
    if(p.delivery==='rtc')continue;
    // Only one controller can own playbackRate. Hls.js otherwise resets
    // it on every timeupdate, restarting the audio clock on WebKit.
    if(p.hls?.config){
      const maximum=live.length>1?1:1.06;
      if(p.hls.config.maxLiveSyncPlaybackRate!==maximum){
        p.hls.config.maxLiveSyncPlaybackRate=maximum;
        if(maximum===1&&p.video.playbackRate!==1)p.video.playbackRate=1;
      }
    }
    if(live.length>1&&p.ready&&stamp-p.frameAt<600&&p.frameAt>=(p.resumedAt||0)){
      const date=liveDate(p,stamp);
      if(date!==null&&Math.abs(now()-date)<30000){
        positions.push({p,date});
        continue;
      }
      if(!p.video.seeking&&p.video.readyState>=2)p.unverifiedTime=true;
    }
    returnToLiveRate(p);
  }
  if(positions.length<2){
    if(positions.length)returnToLiveRate(positions[0].p);
    return;
  }
  // Prefer the middle feed. In a pair aim halfway between the two,
  // unless one has fallen too far behind to safely hold the other.
  positions.sort((a,b)=>a.date-b.date);
  const i=positions.length>>1, fast=positions[i].date;
  const goal=positions.length%2 ? fast : fast-Math.min(190,(fast-positions[i-1].date)/2);
  for(const {p,date} of positions){
    const v=p.video,delta=goal-date,gap=Math.abs(delta);
    p.playlistLate=gap>230;
    if(gap<=(p.wallRate?32:72)){returnToLiveRate(p);continue;}
    if(gap>125&&stamp-(p.lastWallSeek??-Infinity)>(gap>550?1350:2500)){
      const current=v.currentTime,step=delta/1000;
      let target;
      for(let j=0;j<v.buffered.length;j++){
        const lo=v.buffered.start(j),hi=v.buffered.end(j);
        // Do not jump over a discontinuity just because the far end
        // also has buffered media. Close a large gap in bounded steps.
        if(!(lo<=current&&current<hi))continue;
        const change=Math.min(step,hi-current-.28);
        if(step>0&&change<Math.min(step,.26))continue;
        if(step<0&&change<step)continue;
        if(current+change>=lo)target=current+change;
        break;
      }
      if(Number.isFinite(target)&&target>=0){
        returnToLiveRate(p);
        p.lastWallSeek=stamp;
        v.currentTime=target;
        continue;
      }
    }
    // Stay inside the current buffered range. Avoid oscillating seeks
    // around a segment boundary or stretching a healthy feed for a stall.
    if(gap>1000||!v.buffered.length){returnToLiveRate(p);continue;}
    const rate=delta>0?1.05:0.95;
    if(v.playbackRate!==rate)v.playbackRate=rate;
    p.wallRate=rate;
  }
}
// Use only pictures actually presented for this warning. The primary
// decoder's watchdog still runs while recovery images are arriving.
function wallStillLimit(p){
  const rate=Number(p.c?.fps);
  if(rate>0&&rate<5)return Math.max(600,3000/rate);
  if(p.liveIntervals?.filter(ms=>ms<=130).length>=4)
    return Math.max(320,rate>0?Math.min(600,4000/rate):320);
  return 600;
}
// Per visible wall, independent of camera order, ID or count. Never compare
// RTP or media clocks across peers. Presentation delay is measured on this
// screen. A frozen, delayed or segmented feed cannot hold back the group.
function alignLiveWall(group,stamp,presented=null){
  const live=group.filter(p=>p.base===null&&!p.dead&&!p.error&&p.media?.isConnected);
  const grouped=live.length>1;
  // A presentation only refreshes that tile. Keep playlist corrections,
  // audio playout targets and the other tiles on the normal timer.
  if(!presented)alignPlaylists(live,stamp);
  let low=Infinity, direct=false;
  for(const p of live){
    const wire=p.delivery==='rtc'&&p.ice?.source!=='recorder';
    const fresh=p.ready&&stamp-p.frameAt<wallStillLimit(p)&&p.frameAt>=(p.resumedAt||0);
    if(wire&&fresh){
      direct=true;
      if(Number.isFinite(p.wallDelay))low=Math.min(low,p.wallDelay);
    }
    const target=grouped&&wire?160:0;
    if(!presented&&p.liveTarget!==target){
      p.liveTarget=target;
      p.setPlayout?.(target);
    }
  }
  for(const p of live){
    if(presented&&p!==presented)continue;
    const wire=p.delivery==='rtc'&&p.ice?.source!=='recorder';
    const since=Math.max(p.frameAt??p.started,p.resumedAt||0);
    const held=stamp-since;
    const limit=wallStillLimit(p);
    const stopped=stamp-Math.max(since,p.livePictureAt||0)>=limit;
    const fallback=!wire&&(direct||p.playlistLate||p.unverifiedTime);
    const late=wire&&(p.wallDelay>Math.min(420,low+130)||p.recentBufferMs>=500);
    p.checkOnPicture=p.ready&&held>=limit;
    if(!p.ready||(!stopped&&(!grouped||(!fallback&&!late&&held<limit)))){
      p.behindSince=null;
      p.showSync?.(false);
      continue;
    }
    p.behindSince??=stamp;
    p.showSync?.(fallback||held>=limit||p===presented||stamp-p.behindSince>=600,stopped);
  }
}
function tick() {
  const stamp=performance.now();
  if(!document.hidden&&authenticated){
    if(ui.seek===null&&players.length)alignLiveWall(players,stamp);
    for(const clock of $$('.recorderClock time')){
      const text=timeOf(now(),true);
      if(clock.textContent!==text)clock.textContent=text;
    }
  }
  const jump=Math.min(1000,stamp-lastTick);
  lastTick=stamp;
  if(ui.page!=='live'||!$('#timeline')||dragging || document.hidden)return;
  const date=$('#playDate');
  if(date&&date.max!==dateOf(now())&&document.activeElement!==date){
    timelineControls();paintTracks();
  }
  if(ui.seek!==null && ui.playing) {
    if(!demo && players.length && !players.some(p=>p.ready&&!p.finished&&!p.error)) {
      if(players.every(p=>(p.error&&!p.retry)||p.finished)) {
        ui.playing=false;timelineControls();paintTracks();
      }
      return;
    }
    // Drive the ruler from media time. A buffering browser must not advance
    // the displayed clock ahead of the recorded frames.
    const viable=players.filter(p=>p.ready&&!p.finished&&!p.dead&&!p.error);
    // A stalled tile cannot keep the others at the same frame forever.
    const current=viable.filter(p=>p.base<=ui.seek);
    if(current.length){
      if(sampleGrid())advanceScan(current,stamp);
      else ui.seek=reviewCursor(current,stamp);
    }else if(viable.length){
      // Only step over a shared gap once every camera has resolved its lookup.
      if(players.every(p=>p.ready||p.finished||p.error&&!p.retry))
        ui.seek=Math.min(...viable.map(p=>p.base));
    }else ui.seek+=jump*ui.speed;
    if(ui.seek>=now())return goTo(null);
    if(ui.seek>anchor) {ui.end=Math.min(now(),ui.seek+ui.span*.8);updateTimeline();}
    for(const p of [...players]){
      // A second camera can carry the playhead across this camera's gap.
      // Only rejoin on a new recorded interval, never loop on the failed file.
      if((p.finished||p.error)&&!p.retry&&((p.end&&ui.seek>=p.end)||
          tracks[p.c.id]?.segments.some(([a,b])=>a>p.target&&a<=ui.seek&&ui.seek<b))){
        restartRecording(p,ui.seek);
      }else syncPlayback(p);
    }
    $$('.rec time').forEach(el=>el.textContent=timeOf(ui.seek,true));
  }
  if(!ui.end && now()-anchor>10000 && !dragging) updateTimeline();
  moveCursor(ui.seek??now());
}
function saveFrame(id) {
  const a=document.createElement('a');
  const c=cam(id), p=players.find(p=>p.c.id===id);
  if(demo) a.href=snap(c);
  else if(p?.video.videoWidth && !p.finished && !p.error && !p.clearGap && !p.waitingForStart && !p.scanHidden) {
    const canvas=document.createElement('canvas');
    const image=p.scanCanvas||p.video;
    canvas.width=p.scanCanvas?.width||p.video.videoWidth;
    canvas.height=p.scanCanvas?.height||p.video.videoHeight;
    canvas.getContext('2d').drawImage(image,0,0);
    a.href=canvas.toDataURL('image/jpeg',.95);
  } else if(ui.seek===null&&c.live.snapshot)a.href=snap(c);
  else return toast(t('No image available','Imagen no disponible'));
  a.download=(demo?'Demo-':'')+id+'-'+(ui.seek||now())+'.jpg';
  a.click();
}
function setPlayerSound(p,on) {
  if(on)$('.audioResume',p.media.parentNode)?.remove();
  const audible=on&&!p.warming&&!(ui.seek!==null&&ui.speed>4);
  const mirror=audible&&ui.seek!==null&&p.smoothWindow&&p.video.playbackObject&&
    (players.length>1||p.video.reviewCopies?.audio);
  if(!mirror){
    p.video.cuedSound?.stop();
    p.next?.cuedSound?.stop();
  }
  if(!mirror||p.reviewSpeaker?.source!==p.video.playbackObject)p.reviewSpeaker?.stop();
  if(audible&&!mirror&&p.trimming&&ui.seek!==null){
    p.trimming=false;
    setVideoRate(p.video,ui.speed);
  }
  p.video.muted=!audible||!!mirror;
  if(mirror){
    if(p.next?.reviewCopies?.audio)cueSpeaker(p.next);
    p.reviewSpeaker??=reviewSpeaker(p);
    p.reviewSpeaker.sync();
  }
  soundButton(p,on);
}
// Some WebKit decoders let an audible tile's audio device pace the
// pictures. Use a single audio player on the same local movie bytes.
// It follows the visible video clock; it can never drive the playhead.
function cueSpeaker(video){
  const source=video.playbackObject;
  if(video.cuedSound&&video.cuedSound.source===source){
    video.cuedSound.prepare?.(ui.speed);
    return video.cuedSound;
  }
  video.cuedSound?.stop();
  const track=reviewScale(video)===1&&video.reviewCopies?.audio;
  const decoded=decodeReviewCue(video,track);
  if(decoded)return video.cuedSound=decoded;
  const audio=new Audio();
  const scale=track?1:reviewScale(video);
  audio.preload='auto';
  audio.preservesPitch=true;
  audio.defaultPlaybackRate=ui.speed/scale;
  const url=track?URL.createObjectURL(track):source;
  audio.src=url;
  const cue=video.cuedSound={audio,source,scale,stop(){
    if(video.cuedSound===cue)delete video.cuedSound;
    audio.onerror=null;
    audio.pause();
    audio.removeAttribute('src');
    audio.load();
    if(url!==source)URL.revokeObjectURL(url);
  }};
  return cue;
}
function soundFromFrames(p,cue){
  const video=p.video,{source,ctx}=cue;
  let closed=false, node=null, gain=null, began=0, offset=0, finish=0;
  let lastFix=-Infinity, tail=null, awaiting=null;
  const opened=performance.now();
  const current=()=>!closed&&!p.dead&&!p.error&&p.reviewSpeaker===api&&
    ui.seek!==null&&p.video===video&&video.playbackObject===source&&ui.sound===p.c.id;
  const stopNode=()=>{
    if(tail){
      tail.onended=null;
      try{tail.stop();}catch{}
      tail.disconnect();
      tail=null;
    }
    if(!node)return;
    node.onended=null;
    try{node.stop();}catch{}
    node.disconnect();
    gain?.disconnect();
    node=gain=null;
  };
  // Account for sound still queued on the output device, without trusting
  // an unbounded driver estimate or carrying an offset between devices.
  const output=()=>Math.min(.12,Math.max(0,(ctx.baseLatency||0)+(ctx.outputLatency||0)));
  const seconds=()=>node?Math.max(0,offset+ctx.currentTime-began-output())*cue.rate:null;
  // The final audio quantum may finish just before the wall swaps
  // players. Bridge at most one short tick, only from an already
  // decoded, contiguous recording of the same camera. All changes of
  // speaker, time, speed and document visibility cancel both nodes.
  function bridge(){
    const next=p.next, prepared=next?.cuedSound;
    if(!node||tail||!prepared?.buffer||prepared.ctx!==ctx||prepared.rate!==cue.rate||
       prepared.source!==next.playbackObject||next.reviewBase!==p.end||
       next.error||!p.nextSegment||p.nextSegment.start_ms>p.end||
       p.end-ui.seek>320*cue.rate||finish<ctx.currentTime||
       Math.abs(finish-began+offset-(p.end-p.base)/1000/cue.rate)>.005)return;
    const duration=Math.min(.100,prepared.buffer.duration,(p.nextSegment.end_ms-p.end)/1000/cue.rate);
    if(duration<.008)return;
    try{
      tail=ctx.createBufferSource();
      tail.buffer=prepared.buffer;
      tail.connect(gain);
      gain.gain.linearRampToValueAtTime(1,finish+.003);
      gain.gain.setValueAtTime(1,finish+duration-.003);
      gain.gain.linearRampToValueAtTime(0,finish+duration);
      tail.onended=stopNode;
      tail.start(finish,0,duration);
    }catch{
      if(tail){tail.onended=null;tail.disconnect();tail=null;}
    }
  }
  function fallback(){
    if(!current())return;
    video.noMixer=true;
    api.stop();
    setPlayerSound(p,true);
  }
  function sync(){
    if(closed)return;
    if(cue.failed||ctx.state==='closed')return fallback();
    const batch=sampleGrid();
    if(!current()||!p.ready||!ui.playing||ui.speed>4||document.hidden||
       (!batch&&(video.paused||video.ended))||p.scanHidden||p.clearGap||
       p.waitingForStart||ui.seek<p.base||ui.seek>=p.end){
      awaiting=null;
      stopNode();
      return;
    }
    if(cue.rate!==ui.speed){stopNode();cue.prepare(ui.speed);}
    if(ctx.state!=='running'){
      if(performance.now()-opened>850)fallback();
      return;
    }
    const t=performance.now();
    // play() and a completed seek can both precede the first visible
    // picture. Do not start the speaker on that old, stationary clock.
    // A canvas from the previous rate can still match the requested
    // instant. Wait for this rate's first committed sheet before sound.
    if(batch ? !scanBatch?.painted||scanBatch.rate!==ui.speed||scanBatch.last!==ui.seek||
        !p.scanCanvas||p.scannedAt!==ui.seek||t-p.committedAt>145 : video.seeking){
      awaiting=null;
      stopNode();return;
    }
    if(!batch&&!p.preloaded&&video.requestVideoFrameCallback&&!node&&p.paintCount===0){
      awaiting??=t;
      if(t-awaiting<180&&p.lastFrame<=awaiting)return;
    }
    if(!cue.buffer)return;
    let target=(ui.seek-p.base)/1000;
    const age=(t-p.lastFrame)/1000;
    if(!batch&&Number.isFinite(p.lastPicture)&&age>=0&&age<.135&&
       Math.abs(target-p.lastPicture)<.150*cue.rate){
      target=Math.max(0,p.lastPicture+age*cue.rate);
    }
    // Between sheets compare with the elapsed display clock. Repeated
    // polling on one frame must never cause a spurious rewind. A large
    // slip after a speed change must not wait for the minor trim window.
    if(batch){
      const age=Math.max(0,t-p.committedAt);
      // At 2–4× center the sound on the interval covered by this frame.
      const centre=cue.rate>=2 ? Math.min(48,(scanBatch.period??52)/2):0;
      target=Math.max(0,target+(age-centre)*cue.rate/1000);
    }
    const slip=node?Math.abs(seconds()-target)/cue.rate:0;
    if(node&&(slip<(batch ? .041 : .060)||slip<.140&&t-lastFix<450)){
      bridge();
      return;
    }
    const start=target/cue.rate+output();
    const duration=Math.min((p.end-p.base)/1000/cue.rate,cue.buffer.duration)-start;
    if(duration<.008){bridge();return;}
    stopNode();
    try{
      lastFix=t;
      node=ctx.createBufferSource();
      node.buffer=cue.buffer;
      gain=ctx.createGain();
      node.connect(gain);
      gain.connect(ctx.destination);
      began=ctx.currentTime;
      offset=start;
      gain.gain.setValueAtTime(0,began);
      gain.gain.linearRampToValueAtTime(1,began+.003);
      gain.gain.setValueAtTime(1,began+duration-.003);
      gain.gain.linearRampToValueAtTime(0,began+duration);
      node.start(began,offset,duration);
      finish=began+duration;
      node.onended=()=>{if(!tail)stopNode();};
      if(Math.abs(start+duration-(p.end-p.base)/1000/cue.rate)<.005)bridge();
    }catch{fallback();}
  }
  const api={source,ctx,sync,seconds,get node(){return node;},get rate(){return cue.rate;},
    stop(){
      if(closed)return;
      closed=true;
      if(p.reviewSpeaker===api)p.reviewSpeaker=null;
      document.removeEventListener('visibilitychange',sync);
      stopNode();
      cue.stop();
    }};
  document.addEventListener('visibilitychange',sync);
  if(ctx.state!=='running')ctx.resume().catch(fallback);
  return api;
}
function reviewSpeaker(p){
  const video=p.video;
  const cue=cueSpeaker(video);
  delete video.cuedSound;
  if(cue.ctx)return soundFromFrames(p,cue);
  const {audio,source,scale}=cue;
  let pending=false, closed=false, lastJump=-Infinity;
  let everPlayed=false;
  const current=()=>!closed&&!p.dead&&!p.error&&p.reviewSpeaker?.audio===audio&&
    ui.seek!==null&&p.video===video&&video.playbackObject===source&&ui.sound===p.c.id;
  function failed(){
    if(!current())return;
    api.stop();
    audioBlocked(p);
  }
  const sync=()=>{
    if(closed)return;
    const batch=ui.speed>=2&&sampleGrid();
    if(!current()||!p.ready||!ui.playing||ui.speed>4||(!batch&&(video.paused||video.ended))||
        p.scanHidden||p.clearGap||p.waitingForStart||ui.seek<p.base||ui.seek>=p.end){
      if(!audio.paused)audio.pause();
      return;
    }
    const t=performance.now(),rate=ui.speed/scale;
    if(audio.playbackRate!==rate)audio.playbackRate=rate;
    const reference=(ui.seek-p.base)/1000/scale;
    const delta=reference-audio.currentTime;
    if(!audio.seeking&&(!everPlayed||audio.paused||Math.abs(delta)>.140*rate&&t-lastJump>750)){
      lastJump=t;
      everPlayed=true;
      const advance=(audio.readyState>=2 ? .095 : .125)*rate;
      audio.currentTime=Math.min(reference+advance,Math.max(reference,(p.end-p.base-25)/1000/scale));
    }
    if(audio.paused&&!pending&&!audio.ended){
      pending=true;
      audio.play().then(()=>{pending=false;if(!current()||(!sampleGrid()&&video.paused)||!ui.playing)audio.pause();},err=>{
        pending=false;
        if(err.name!=='AbortError')failed();
      });
    }
  };
  const api={audio,scale,source,sync,stop(){
    if(closed)return;
    closed=true;
    if(p.reviewSpeaker===api)p.reviewSpeaker=null;
    audio.onerror=null;
    video.removeEventListener('pause',sync);
    video.removeEventListener('playing',sync);
    cue.stop();
  }};
  audio.onerror=failed;
  video.addEventListener('pause',sync);
  video.addEventListener('playing',sync);
  return api;
}
function soundButton(p,on){
  const button=$('[data-do="sound:'+p.c.id+'"]',p.media.parentNode);
  if(!button)return;
  const silent=ui.seek!==null&&ui.speed>4;
  button.innerHTML=icon(on&&!silent?'volume-2':'volume-x');
  button.setAttribute('aria-pressed',String(on));
  const action=on?t('Mute audio','Silenciar audio'):t('Enable audio','Activar audio');
  button.title=silent ? speedChoice(ui.speed)+' · '+action :
    p.audioProblem?t('Waiting for sound','Esperando sonido')+' · '+action:action;
  button.setAttribute('aria-label',button.title);
}
function audioBlocked(p) {
  if(p.dead||p.error||ui.sound!==p.c.id)return;
  ui.sound='';
  setPlayerSound(p,false);
  const tile=p.media.parentNode;
  if(!tile||$('.audioResume',tile))return;
  const resume=document.createElement('button');
  resume.className='audioResume';
  resume.innerHTML=icon('volume-2',16)+t('Tap to restore sound','Toca para recuperar audio');
  resume.onclick=()=>{if(!p.dead)toggleAudio(p.c.id);};
  p.media.append(resume);
}
function toggleAudio(id) {
  if(demo) return toast(t('Demo images have no audio','Las imágenes de muestra no tienen audio'));
  const p=players.find(p=>p.c.id===id);
  if(ui.sound===id){
    ui.sound='';
    if(p)setPlayerSound(p,false);
    return;
  }
  if(!p?.ready||p.error||p.finished||!p.c.audio||!p.c.audio_codec ||
     (ui.seek===null && p.media.parentNode.dataset.quality!=='main'))
    return toast(t('Open a camera with audio on the main stream.','Abre una cámara con audio en el flujo principal.'));
  for(const item of players)if(item!==p){
    $('.audioResume',item.media)?.remove();
    if(!item.video.muted||item.reviewSpeaker)setPlayerSound(item,false);
  }
  ui.sound=id;
  setPlayerSound(p,true);
  if(ui.seek!==null&&ui.speed>4)
    return toast(t('Audio resumes at 4× or slower.','El audio vuelve a 4× o menos.'));
  // Keep the browser's user activation on the existing media element. Safari
  // can pause when unmuted outside the originating tap or after a reload.
  if(ui.seek===null||ui.playing&&!sampleGrid())p.video.play().catch(err=>{
    if(err.name!=='AbortError')audioBlocked(p);
  });
}
const spans=[5*60000,15*60000,hour,6*hour,day];
function fromLive(seconds,play=!!ui.sound){
  const segments=tracks[primary()?.id]?.segments;
  const last=segments?.[segments.length-1];
  let when=now()-seconds*1000;
  if(last&&last[1]>=now()-Math.max(180000,2*(state.settings.segment_seconds||60)*1000)){
    when=Math.max(last[0],Math.min(when,last[1]-seconds*1000));
  }
  return goTo(when,play);
}
const spanLabel=(span=ui.span)=>span<hour?span/60000+'m':span/hour+'h';
function timelineControls() {
  const live=ui.seek===null;
  const selected=ui.seek??now();
  $('#timeline').innerHTML=`<div class="transport">
    <div class="row dates">
      <label class="dateBtn">${icon('calendar-days',16)}${dayLabel(selected)} ${icon('chevron-down',14)}
      <input type="date" aria-label="${t('Playback date','Fecha de reproducción')}" id="playDate" value="${dateOf(selected)}" max="${dateOf(now())}"></label>
      ${btn('findTime',t('Find recording','Buscar grabación'),'clock-3','icon searchTime')}
      ${btn('hour:-1',t('Previous interval','Intervalo anterior'),'chevron-left')}
      ${btn('hour:1',t('Next interval','Próximo intervalo'),'chevron-right')}
    </div>
    <div class="row playerTools">
      ${jumpButton(true)}${btn('play',ui.playing?t('Pause','Pausa'):live?t('Play last 2 minutes','Reproducir últimos 2 minutos'):t('Play','Reproducir'),ui.playing?'pause':'play','play','',16)}${jumpButton(false)}
      ${btn('speed',t('Playback speed','Velocidad de reproducción')+' · '+rateLabel(ui.speed),'','speed',rateLabel(ui.speed)+icon('chevron-down',13))}
    </div>
    <div class="row scale">
      <div class="row range">${btn('scale:-1',t('Zoom out','Alejar'),'minus','icon','',14)}${btn('timeRange',t('Timeline range','Intervalo de tiempo'),'','timeRange',spanLabel())}${btn('scale:1',t('Zoom in','Acercar'),'plus','icon','',14)}</div>
      ${btn('live',t('Return to live','Volver al directo'),'','liveBtn'+(live?' on':''),dot('')+t('Live','En vivo'))}
    </div>
  </div><div class="chart"><div class="legends"></div><div class="ruler" tabindex="0" role="slider" aria-label="${t('Recording timeline','Línea de tiempo')}" aria-valuemin="0" aria-valuemax="100"></div></div>
  ${visible().length<=2?`<div class="reviewBar">
    <span class="recordKey">${t('Recording','Grabación')}</span>
    <span class="motionKey">${t('Motion','Movimiento')}</span>
    ${btn('timelineExport',t('Export clip','Exportar clip'),'download','link',t('Export clip','Exportar clip'),15)}
  </div>`:''}`;
  $('#playDate').onchange=e=>{
    if(!e.target.value)return;
    const current=ui.seek??now();
    const when=recorderTime(e.target.value+'T'+recorderStamp(current).slice(11),current);
    if(!Number.isFinite(when))return toast(t('Choose a valid recorder time.','Elige una hora válida del grabador.'));
    goTo(Math.min(now()-1000,when));
  };
  $$('.range [data-do^="scale:"]').forEach((el,i)=>el.disabled=ui.span===(i?spans[0]:day));
  for(const control of $$('[data-do="hour:1"],#timeline .skipAhead'))control.disabled=live;
  const ruler=$('.ruler');
  let markedTime=null, initialX;
  const pick=e=>{
    const rect=ruler.getBoundingClientRect();
    return Math.min(now(),Math.round(anchor-ui.span+ui.span*Math.min(1,Math.max(0,(e.clientX-rect.left)/rect.width))));
  };
  ruler.onpointerdown=e=>{
    if(e.button!==0)return;
    markedTime=Number(e.target.dataset.ms)||null;
    initialX=e.clientX;
    dragging=true;ruler.setPointerCapture(e.pointerId);
    moveCursor(pick(e));
  };
  ruler.onpointermove=e=>{if(dragging)moveCursor(pick(e));};
  ruler.onpointerup=e=>{
    if(!dragging)return;
    dragging=false;
    const stamp=markedTime && Math.abs(e.clientX-initialX)<4 ? markedTime : pick(e);
    goTo(stamp>=now()-1000?null:stamp,undefined,true);
  };
  ruler.onpointercancel=()=>{dragging=false;};
  ruler.onkeydown=e=>{
    if(['ArrowLeft','ArrowRight'].includes(e.key)) {
      e.preventDefault();
      if(ui.seek===null){
        if(e.key==='ArrowLeft')fromLive(reviewJump(true));
      }else goTo(ui.seek+1000*(e.key==='ArrowLeft'?-reviewJump(true):reviewJump(false)));
      $('.ruler').focus();
    }
  };
  bindFilmstrip(ruler,pick);
}
function goTo(ms,play=ui.seek===null?!!ui.sound:ui.playing,retain=false) {
  ui.seek=ms===null||ms>=now()?null:Math.round(ms);
  if(ui.seek===null)ui.speed=1;
  ui.playing=ui.seek!==null&&play;
  ui.end=ui.seek===null?null:retain&&ui.seek>=anchor-ui.span&&ui.seek<=anchor?
    anchor:Math.min(now(),ui.seek+ui.span*.55);
  if(!$('#timeline'))return;
  syncPlaybackNav();
  $('[data-do="fullscreen"]')?.replaceWith(document.createRange().createContextualFragment(wallButton()));
  drawGrid(); timelineControls(); updateTimeline();
}
async function updateTimeline() {
  if(!$('.ruler')||dragging)return;
  const request=++timelineRequest, list=visible();
  // Leave HTTP connections available for the first set of WebRTC offers.
  // A manual seek or range change supersedes this initial background load.
  if(ui.seek===null&&players.some(p=>p.queued)){
    await new Promise(resolve=>setTimeout(resolve,rtcStartSlots*rtcSpacing));
    if(request!==timelineRequest||!$('.ruler')||dragging)return;
  }
  const end=ui.end??now(), start=end-ui.span;
  if(demo) {
    tracks=Object.fromEntries(list.map(c=>[c.id,{
      segments:c.recording?[[Math.max(start,state.storage.oldest_ms),end]]:[],
      events:allSamples.filter(e=>e.cam===c.id&&e.start_ms>=start&&e.start_ms<=end)
    }]));
  } else {
    const results=await Promise.all(list.map(async c=>{
      try {return [c.id,await api('timeline?'+new URLSearchParams({cam:c.id,start,end}))];}
      catch {return [c.id,{segments:[],events:[],error:true}];}
    }));
    if(request!==timelineRequest||!$('.ruler')||dragging)return;
    tracks=Object.fromEntries(results);
  }
  anchor=end;
  paintTracks();
}
function intervalTag(a,b,at,cls,label){
  const x=Math.max(0,at(a)),width=Math.min(100,at(b))-x;
  if(width<=0)return '';
  return '<i class="'+cls+'" style="left:'+x+'%;width:'+width+'%" title="'+label+' · '+timeOf(a,true)+' – '+timeOf(b,true)+'"></i>';
}
function paintTracks() {
  if(!$('.ruler'))return;
  const start=anchor-ui.span;
  const at=ms=>100*(ms-start)/ui.span;
  const tickEvery=ui.span/(ui.span===hour||ui.span===6*hour?6:ui.span===day?8:5);
  let html='<div class="ticks">';
  for(let ms=Math.ceil(start/tickEvery)*tickEvery;ms<=anchor;ms+=tickEvery) {
    if(at(ms)>2&&at(ms)<97) html+=`<span style="left:${at(ms)}%">${timeOf(ms)}</span>`;
  }
  html+='</div>';
  $('.legends').innerHTML=visible().map(c=>`<div>${camName(c)}</div>`).join('');
  for(const c of visible()) {
    const data=tracks[c.id]||{segments:[],events:[]};
    html+=`<div class="track" data-cam="${esc(c.id)}">`;
    for(const [a,b] of data.segments) {
      const left=Math.max(0,at(a));
      html+=`<i style="left:${left}%;width:${Math.max(0,Math.min(100,at(b))-left)}%"></i>`;
    }
    for(const [a,b] of data.gaps||[])html+=intervalTag(a,b,at,'noVideo',t('Recording interruption','Grabación interrumpida'));
    for(const [a,b] of data.holds||[])html+=intervalTag(a,b,at,'manualHold',t('Protected','Protegida'));
    for(const e of data.events)html+=`<i class="mark ${e.kind||'motion'}" data-ms="${e.start_ms}" style="left:${at(e.start_ms)}%;width:${100*e.dur*1000/ui.span}%" title="${timeOf(e.start_ms,true)}"></i>`;
    if(data.error)html+='<b>!</b>';
    html+='</div>';
  }
  $('.ruler').innerHTML=html+'<div id="needle"><span></span></div>';
  moveCursor(ui.seek??now());
}
function moveCursor(ms) {
  const el=$('#needle');
  if(!el)return;
  const pct=Math.max(0,Math.min(100,(ms-anchor+ui.span)*100/ui.span));
  el.style.left=pct+'%';
  el.className=dragging?'drag':'';
  el.firstChild.textContent=timeOf(ms,true);
  const width=el.parentNode.clientWidth;
  // Keep the whole time visible at both ends, including the AM/PM suffix.
  const size=el.firstChild.offsetWidth, x=width*pct/100;
  const left=Math.max(0,Math.min(x-size/2,width-size));
  el.firstChild.style.left=(1+left-x)+'px';
  let last=-Infinity;
  for(const tick of $$('.ticks span',el.parentNode)) {
    const pos=parseFloat(tick.style.left)*width/100;
    const half=tick.offsetWidth/2+4;
    const hide=pos-half<Math.max(0,last)||pos+half>width||(pos+half>left&&pos-half<left+size);
    tick.style.visibility=hide?'hidden':'';
    if(!hide)last=pos+half;
  }
  el.parentNode.setAttribute('aria-valuenow',Math.round(pct));
  el.parentNode.setAttribute('aria-valuetext',timeOf(ms,true));
}
