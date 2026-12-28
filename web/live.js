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
function liveView() {
  const online=cams().filter(c=>c.recording).length;
  const single=ui.mode==='single';
  const layouts=[['grid','layout-grid',t('Grid','Cuadrícula')],['focus','focusGrid',t('Focus','Enfoque')],['single','square',t('Single','Una cámara')]];
  $('main').innerHTML=`<div class="toolbar liveToolbar">
    <div class="row heading"><h1>${playbackTitle()}</h1>
    ${cams().length?`<span class="status">${dot(online===cams().length?'green':'red')}${online}/${cams().length} ${t('recording','grabando')}</span>`:''}</div>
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
  video.removeAttribute('src');
  video.load();
  if(video.playbackObject){
    URL.revokeObjectURL(video.playbackObject);
    delete video.playbackObject;
  }
}
function disposePlayer(p) {
  p.dead=true;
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
  if(c.recording)return dot('red')+'REC'+(quality?'<span class="recSize">'+Number(quality)+'p</span>':'');
  if(c.recording_enabled)return dot('red')+'<span>'+cameraStatus(c)+'</span>';
  return c.live.main||c.live.sub?dot('green')+t('LIVE','VIVO'):'';
}
function refreshFeeds() {
  const status=$('.liveToolbar .status'), count=cams().filter(c=>c.recording).length;
  if(status)status.innerHTML=dot(count===cams().length?'green':'red')+count+'/'+cams().length+' '+t('recording','grabando');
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
function steadyLiveFrames(p,stamp){
  const interval=stamp-(p.frameAt??p.previewAt);
  const recent=p.liveIntervals??=[];
  // A queued presentation can cancel the 225 ms timer before WebKit
  // delivers it. Allow one such gap after a run of fast frames. A second
  // gap, a discontinuity or a low frame rate must establish cadence again.
  if(!(interval>0&&interval<450)||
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
  video.defaultMuted=ui.sound!==c.id;
  setPlayerSound(p,ui.sound===c.id);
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
  function watchPicture(stamp,steady) {
    // An adopted tap may stall before its first *visible* callback.
    // Use that decoder's own cadence without advancing playback stats.
    clearTimeout(p.pictureTimer);
    if(!steady)return;
    // A short interruption can use the previous slot. If the last good
    // frame arrives during the cooldown, no later frame will arm a timer.
    // Keep the rate limit, and cancel the deferred check on any new frame.
    const wait=Math.max(225,Math.ceil((p.nextPicture||0)-performance.now()));
    p.pictureTimer=setTimeout(()=>{
      if(!active()||(!p.ready&&p.frameAt!=null)||document.hidden||blocked||p.queued||video.paused||
          (p.frameAt??p.previewAt)!==stamp||(p.resumedAt||0)>stamp||performance.now()-stamp>Math.max(850,wait+160)||
          !['connected','completed'].includes(p.ice?.state))return;
      p.nextPicture=performance.now()+1450;
      p.recoverPicture();
    },wait);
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
      watchPicture(stamp,steadyLiveFrames(p,stamp));
    }
    p.frameAt=stamp;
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
           Number.isFinite(meta.expectedDisplayTime)&&meta.expectedDisplayTime>=meta.receiveTime)
          p.presentationMs=Math.round(meta.expectedDisplayTime-meta.receiveTime);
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
  if(historical){
    p.target=p.base;
    const webkit=reviewWebKit();
    p.flat=!!continuation?.resume || (continuation?.next ? continuation.flat : (webkit ? attempt<2 : attempt>0));
    p.lookup=new AbortController();
    p.watch=setTimeout(fallback,20000);
    indicator(t('Loading recording…','Cargando grabación…'));
    // A paused seek must also decode the selected frame. Never let the
    // beginning of a file take over the shared clock while seeking.
    let positioned=false;
    // Keep one stable mapping for the lifetime of the seekable window.
    // This lets every speed, including 4×, use the same decoder and frame.
    p.smoothWindow=webkit&&!attempt;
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
      if(ui.seek>=p.end)return restartRecording(p,ui.seek);
      const goal=Math.max(0,(ui.seek-p.base)/1000);
      const offset=Math.min(goal/reviewScale(video),Math.max(0,video.duration-.025));
      // Do this only once. While a slow seek decodes, the other cameras
      // keep advancing. Chasing them on every seeked can starve this tile.
      if(!positioned&&Math.abs(video.currentTime-offset)*reviewScale(video)>.15){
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
        indicator(t('Damaged video · Waiting for the next clear picture','Video dañado · Esperando la próxima imagen'));
      }
      if(p.warming){
        p.warming=false;
        video.muted=ui.sound!==c.id;
      }
      watchRecording(p,fallback);
      updateQuality();
      p.refreshZones();
      syncPlayback(p);
    }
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
      p.base=p.flat?windowStart(segment,p.target):p.segmentStart;
      if(p.resume)p.base=Math.max(p.base,p.resume);
      if(p.resume&&ui.seek<p.base){
        // Keep the later picture hidden even while the decoder warms up.
        video.style.opacity='0';
        p.clearGap=()=>{video.style.opacity='';indicator('');p.clearGap=null;};
      }
      p.end=p.flat?Math.min(segment.end_ms,p.base+12000):segment.end_ms;
      video.addEventListener('ended',()=>{
        // At 4× waiting for the next ruler tick can lose 800 ms of
        // footage. Hand off on the boundary itself. A damaged or short
        // file is not allowed to move other cameras across a gap.
        if(!active()||!p.ready||ui.seek===null||!ui.playing||document.hidden||dragging)return;
        if(Math.abs(p.base+reviewSeconds(video)*1000-p.end)<150 && p.end-ui.seek<350+250*ui.speed)
          ui.seek=Math.max(ui.seek,p.end);
        syncPlayback(p);
      });
      for(const event of ['loadedmetadata','loadeddata','canplay','seeked'])video.addEventListener(event,position);
      if(!continuation?.next)loadRecording(p,video,segment,p.target).then(warm).catch(fallback);
      else if(video.error)fallback();
      else { position();warm(); }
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
    if(p.ready&&p.delivery==='rtc'&&frameAge<750&&!tile.dataset.wallHls&&p.slowWindows>=3)
      tryFresherRTC(p,stamp,next=>replaceFeed(p,quality,{...recovery},next));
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
async function loadRecording(p,video,segment,at){
  const query=new URLSearchParams({cam:p.c.id,start:segment.start_ms});
  const url='/api/playback.mp4?';
  if(!p.flat){video.src=url+query;return;}
  query.set('format','flat');
  query.set('at',video===p.video?p.base:windowStart(segment,at));
  const res=await fetch(url+query,{signal:p.lookup.signal,mode:'same-origin',cache:'no-store'});
  if(!res.ok||!res.headers.get('Content-Type')?.startsWith('video/mp4'))throw Error('Recording unavailable');
  const blob=await res.blob();
  if(p.dead||p.error||p.lookup.signal.aborted)return;
  if(!blob.size||blob.size>24*1024*1024)throw Error('Invalid recording size');
  let fast=null;
  if(p.smoothWindow)fast=await fastReviewBlob(blob).catch(()=>null);
  if(p.dead||p.error||p.lookup.signal.aborted)return;
  video.defaultPlaybackRate=ui.speed/(fast?2:1);
  reviewSource(video,fast||blob,fast?2:1);
}
function watchRecording(p,retry){
  const video=p.video;
  p.lastFrame=performance.now();
  let last=-1;
  function progress(time){
    if(time===last)return;
    const stamp=performance.now();
    if(p.primaryDuringRecovery)p.primaryDuringRecovery(stamp);
    else p.stopPicture?.();
    clearTimeout(p.pictureTimer);
    p.lastFrame=stamp;
    last=time;
    if(!video.requestVideoFrameCallback||!ui.playing||video.paused)return;
    const speed=ui.speed;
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
      setVideoRate(p.video,rate);
      // A preloaded file can span several changes of speed. WebKit reads
      // its default when play starts, before the play promise settles.
      if(p.next){
        p.next.defaultPlaybackRate=rate/reviewScale(p.next);
        setVideoRate(p.next,rate);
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
}
function syncPlayback(p) {
  if(!p.ready||p.error||p.dead||p.finished||ui.seek===null)return;
  const v=p.video, goal=(ui.seek-p.base)/1000;
  // A short break in one camera must not skip frames on the other cameras.
  if(goal<0){
    if(!v.paused)v.pause();
    return;
  }
  p.clearGap?.();
  if(ui.seek>=p.end||v.ended||goal>=v.duration*reviewScale(v)){
    if(ui.playing){
      const at=Math.max(ui.seek,p.end);
      const next=p.next && !p.next.error && p.nextSegment.end_ms>at ? p.next : null;
      if(next)p.next=null;
      restartRecording(p,at,0,next);
    }
    return;
  }
  if(ui.playing&&!p.prepared&&p.end-ui.seek<Math.min(10000,6000*Math.max(1,ui.speed))){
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
      // Resolve the keyframe and the three-second lead-in while this
      // window is still playing. Never play the speculative video.
      const offset=p.end-(p.flat?windowStart(segment,p.end):segment.start_ms);
      if(offset>0){
        const cue=()=>{
          if(p.next===next&&!p.dead&&!p.error&&next.duration*1000*reviewScale(next)>offset)
            next.currentTime=offset/1000/reviewScale(next);
        };
        if(next.readyState)cue();
        else next.addEventListener('loadedmetadata',cue,{once:true});
      }
    }).catch(()=>{}); // A speculative miss is retried at the boundary.
  }
  // Allow the usual startup jitter at ordinary speeds. At 4× a 220 ms
  // lag used to cost nearly a second of footage before the next check.
  const tolerance=ui.playing?Math.max(.45,.14*ui.speed):.15;
  if(!v.seeking&&Math.abs(reviewSeconds(v)-goal)>tolerance)v.currentTime=Math.max(0,goal)/reviewScale(v);
  setVideoRate(v,ui.speed);
  if(ui.playing && v.paused)playRecording(p);
  else if(!ui.playing && !v.paused)v.pause();
}
function restartRecording(p,at,tries=0,next=null,resume=null){
  if(p.dead||!p.media.isConnected||ui.seek===null)return;
  disposePlayer(p);
  players=players.filter(x=>x!==p);
  p.media.replaceChildren();
  mountVideo(p.media,p.c,p.quality,{tries},{next,at:next?p.end:at,flat:p.flat,segment:next?p.nextSegment:null,resume});
}
function tick() {
  const stamp=performance.now();
  if(!document.hidden&&authenticated){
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
      for(const p of current){
        const v=p.video;
        if(v.seeking||v.paused||v.readyState<2||stamp-p.lastFrame>850)continue;
        ui.seek=Math.max(ui.seek,Math.min(p.end,Math.round(p.base+reviewSeconds(v)*1000)));
      }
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
  else if(p?.video.videoWidth && !p.finished && !p.error && !p.clearGap) {
    const canvas=document.createElement('canvas');
    canvas.width=p.video.videoWidth;canvas.height=p.video.videoHeight;
    canvas.getContext('2d').drawImage(p.video,0,0);
    a.href=canvas.toDataURL('image/jpeg',.95);
  } else if(ui.seek===null&&c.live.snapshot)a.href=snap(c);
  else return toast(t('No image available','Imagen no disponible'));
  a.download=(demo?'Demo-':'')+id+'-'+(ui.seek||now())+'.jpg';
  a.click();
}
function setPlayerSound(p,on) {
  if(on)$('.audioResume',p.media.parentNode)?.remove();
  p.video.muted=!on||!!p.warming;
  const button=$('[data-do="sound:'+p.c.id+'"]',p.media.parentNode);
  if(!button)return;
  button.innerHTML=icon(on?'volume-2':'volume-x');
  button.setAttribute('aria-pressed',String(on));
  button.title=on?t('Mute audio','Silenciar audio'):t('Enable audio','Activar audio');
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
    if(!item.video.muted)setPlayerSound(item,false);
  }
  ui.sound=id;
  setPlayerSound(p,true);
  // Keep the browser's user activation on the existing media element. Safari
  // can pause when unmuted outside the originating tap or after a reload.
  if(ui.seek===null||ui.playing)p.video.play().catch(err=>{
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
  const skip=(back)=>btn('skip:'+(back?'-10':'10'),back?t('Back 10s','Retroceder 10 s'):t('Forward 10s','Avanzar 10 s'),back?'rotate-ccw':'rotate-cw','icon skip','<b>10</b>',23);
  $('#timeline').innerHTML=`<div class="transport">
    <div class="row dates">
      <label class="dateBtn">${icon('calendar-days',16)}${dayLabel(selected)} ${icon('chevron-down',14)}
      <input type="date" aria-label="${t('Playback date','Fecha de reproducción')}" id="playDate" value="${dateOf(selected)}" max="${dateOf(now())}"></label>
      ${btn('findTime',t('Find recording','Buscar grabación'),'clock-3','icon searchTime')}
      ${btn('hour:-1',t('Previous interval','Intervalo anterior'),'chevron-left')}
      ${btn('hour:1',t('Next interval','Próximo intervalo'),'chevron-right')}
    </div>
    <div class="row playerTools">
      ${skip(true)}${btn('play',ui.playing?t('Pause','Pausa'):live?t('Play last 2 minutes','Reproducir últimos 2 minutos'):t('Play','Reproducir'),ui.playing?'pause':'play','play','',16)}${skip(false)}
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
  for(const control of $$('[data-do="hour:1"],[data-do="skip:10"]'))control.disabled=live;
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
        if(e.key==='ArrowLeft')fromLive(10);
      }else goTo(ui.seek+(e.key==='ArrowLeft'?-10000:10000));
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
  $('h1').textContent=playbackTitle();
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
