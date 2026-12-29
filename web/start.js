'use strict';
function renameHome(){
  if(!state||state.viewer)return;
  const previous=state.settings.home_name||'';
  popup(t('Home name','Nombre de la casa'),`<form class="form" id="renameHome">
    <label>${t('Name shown in Live','Nombre que aparece en En vivo')}
      <input name="home" dir="auto" autocomplete="off" maxlength="48" value="${esc(previous)}"
        placeholder="${t('My home','Mi casa')}" aria-describedby="nameHelp" autofocus></label>
    <p id="nameHelp">${t('Linked viewers can see this name. Clear it to use the default.',
      'Los visores vinculados pueden ver este nombre. Déjalo en blanco para usar el original.')}</p>
    <div role="alert" class="error" hidden></div>
    <div class="actions">${pill('close',t('Cancel','Cancelar'))}
      <button type="submit" class="btn primary">${t('Save','Guardar')}</button></div>
  </form>`);
  const form=$('#renameHome'),field=form.elements.home,save=$('[type=submit]',form),error=$('.error',form);
  field.select();
  form.onsubmit=async event=>{
    event.preventDefault();
    if(save.disabled||!state||state.viewer)return;
    const name=field.value.trim().normalize('NFC');
    error.hidden=true;
    save.disabled=field.disabled=true;
    try{
      const result=demo?{home_name:name}:await api('settings',{home_name:name},'PATCH');
      if(!state||state.viewer||!form.isConnected)return;
      if(result?.home_name!==name)throw new Error(t('Update the recorder to rename this home.',
        'Actualiza el grabador para cambiar el nombre.'));
      state.settings.home_name=name;
      refreshHomeTitle();
      modal.close();
      toast(saved());
    }catch(err){
      error.textContent=err.message;
      error.hidden=false;
      save.disabled=field.disabled=false;
      field.focus();
    }
  };
}
function settings() {
  appearance.checkContrast();
  popup(t('Settings','Ajustes'),`<div class="form" id="appSettings">
    ${state?.viewer?'':pill('renameHome',t('Home name','Nombre de la casa'),'pencil')}
    <div class="appearanceSetting"><strong>${themeTitle()}</strong>${appearancePanel(true)}
      <small class="themeNotice">${t('Your browser is changing the page colors. Check its appearance settings or color extensions.',
        'El navegador está cambiando los colores. Revisa sus ajustes de apariencia o las extensiones de color.')}</small>
    </div>
    <label>${t('Language','Idioma')}<select id="lang">${optionsHtml([['en','English'],['es','Español']],lang)}</select></label>
    ${playbackSetting()}
    ${demo?timeFormatPicker():transportSetting()}
    ${state?.viewer?`<p>${t('Linked for viewing only. Sign out to remove access on this screen.',
      'Esta pantalla solo puede ver las cámaras y las grabaciones. Cierra sesión para quitarle el acceso.')}</p>
      ${pill('logout',t('Sign out','Cerrar sesión'),'log-out')}`:`
    <label class="row spread">${t('Show exclusion zones','Mostrar zonas de exclusión')}<input type="checkbox" id="zones" ${ui.zones?'checked':''}></label>
    ${demo?`<label class="row spread">${t('Show sample detections','Mostrar detecciones de ejemplo')}<input type="checkbox" id="boxes" ${ui.boxes?'checked':''}></label>
    <p>${t('Demo images, detections, times and system data are simulated. Language and appearance stay on this device. Demo data resets on reload.','Las imágenes, detecciones, horas y datos del sistema de la demo son simulados. El idioma y el aspecto se guardan en este dispositivo. Los datos de muestra se reinician al recargar.')}</p>
    ${pill('reset',t('Reset demo','Reiniciar demo'),'refresh-cw')}
    ${location.protocol==='file:'?'':pill('exit',t('Exit demo','Salir de la demo'),'log-out')}`:
    `<div class="row spread">VeoVeo ${esc(state.version)} <span class="status">${recordingCount()}</span></div>
    <div class="recorderClock row spread"><span>${icon('clock-3',16)}${esc(recorderZone())}</span><time>${timeOf(now(),true)}</time></div>
    ${pill('preferences',t('Clock and alerts','Reloj y alertas'),'clock-3')}
    <span id="accountSlot" hidden></span>
    ${canSaveRecovery()?pill('recoveryFile',t('Download recovery file','Descargar archivo de recuperación'),'download'):''}
    ${state.mac_recorder?'':pill('updates',t('Updates','Actualizaciones'),'refresh-cw')}
    ${pill('logs',t('System log','Registro del sistema'),'activity')}${pill('logout',t('Sign out','Cerrar sesión'),'log-out')}`}
    `}</div>`);
  bindPlaybackSettings($('.playbackPrefs',modal));
  if(!demo&&!state?.viewer)loadAccountButton($('#accountSlot'));
  if(demo)$('#appSettings [name=time_format]').onchange=e=>{
    state.settings.time_format=e.target.value;
    if($('#timeline')){
      paintTracks();
      if(ui.seek!==null)$$('.rec time').forEach(el=>el.textContent=timeOf(ui.seek,true));
    }
    refresh();
  };
  if($('#transport'))$('#transport').onchange=e=>{
    pref('transport',e.target.value);
    rtcBackoff.clear();
    if($('#grid')&&ui.seek===null)drawGrid();
  };
  $('#lang').onchange=e=>{changeLanguage(e.target.value);settings();};
  for(const field of ['zones','boxes'])if($('#'+field))$('#'+field).onchange=e=>{
    ui[field]=e.target.checked;
    if(!$('#grid'))return;
    if(demo)drawGrid();
    else for(const player of players)player.refreshZones?.();
  };
}
function changeLanguage(value) {
  const previous=$('.auth form');
  if(previous?.hasAttribute('aria-busy'))return;
  lang=value;pref('lang',lang);
  if(authenticated)return render();
  loginView({recover:previous?.id==='recover'});
  if(!previous)return;
  // Move the native fields, including the file input, without copying their values.
  const current=$('.auth form');
  if(current?.id!==previous.id)return;
  for(const field of $$('input',previous)){
    const replacement=current.elements.namedItem(field.name);
    if(field.type!==replacement.type)field.type=replacement.type;
    field.removeAttribute('aria-invalid');
    replacement.replaceWith(field);
  }
  current.onchange?.();
}
async function dispatch(el) {
  const [name,id]=el.dataset.do.split(':');
  const c=cam(id);
  const findEvent=()=>events.find(e=>String(e.id)===id);
  switch(name) {
    case 'nav':return navigate(id);
    case 'recordings':return navigate('recordings');
    case 'close':return modal.close();
    case 'linkHere':if(!authenticated&&!demo)return linkHere();return;
    case 'devices':if(authenticated&&!demo&&!state.viewer)return linkedDevices();return;
    case 'language':return dropdown(el,[['lang:en','English','',lang==='en'],['lang:es','Español','',lang==='es']]);
    case 'lang':return changeLanguage(id);
    case 'sidebar':{
      const compact=!app.classList.contains('compact');
      pref('sidebar',compact?'compact':'open');
      return setSidebar(compact);
    }
    case 'themes':return dropdown(el,themeChoices().map(([key,label,sym])=>['appearance:'+key,label,sym,appearance.mode===key]));
    case 'appearance':return appearance.choose(id);
    case 'quick':
      if(!c)return;
      window.scrollTo(0,0);
      ui.page='live';ui.playing=false;ui.seek=ui.end=null;
      if(ui.sound!==id)ui.sound='';
      ui.mode='single';ui.primary=id;
      return refresh(true);
    case 'favorite':{
      const view=savedLayouts.favorites[id];
      if(!view?.order.some(key=>cam(key)))return;
      window.scrollTo(0,0);
      if(ui.page==='live')return applyLayout(view);
      savedLayouts.current=view;
      setLayout(view);
      persistLayouts();
      return navigate('live');
    }
    case 'settings':case 'demo':return settings();
    case 'renameHome':return renameHome();
    case 'preferences':return openPreferences();
    case 'localAI':return openLocalAI();
    case 'remoteAccess':return openRemoteAccess();
    case 'recoveryFile':return openRecoveryDownload();
    case 'skipRecovery':return skipRecovery();
    case 'alerts':return showAlarms();
    case 'diagnose':return openDiagnostics(id);
    case 'findTime':return findRecording();
    case 'nextVideo':return nextRecording();
    case 'protectVideo':return holdRecording(id);
    case 'updates':return openUpdates();
    case 'reviewUpdate':return openUpdates(id);
    case 'laterUpdate':return deferUpdate(id);
    case 'reset':return location.reload();
    case 'exit':return location.assign('./');
    case 'logout':await api('logout',{});return location.reload();
    case 'logs':{
      const log=await api('log');
      return popup(t('System log','Registro del sistema'),'<div class="log">'+log.map(r=>`<div><small>${timeOf(r.ts_ms,true)} · ${esc(r.source)}</small><p>${esc(r.message)} ${esc(r.detail)}</p></div>`).join('')+'</div>',true);
    }
    case 'layout':
      if(ui.mode===id)return;
      if(id==='single'&&ui.sound)ui.primary=ui.sound;
      ui.mode=id;return render();
    case 'reorder':return openCameraOrder();
    case 'fullscreen':return enterVideoWall();
    case 'wall':return setViewerPanels(!ui.wall,ui.hideSide);
    case 'hideSide':return setViewerPanels(ui.wall,!ui.hideSide);
    case 'watch':
      ui.page='live';ui.seek=ui.end=null;
      ui.playing=false;ui.mode='single';ui.primary=id;return refresh(true);
    case 'enlarge':return enlargeCamera(el.closest('.feed'));
    case 'exitZoom':return exitZoom();
    case 'zoomIn':return adjustZoom(.5);
    case 'zoomOut':return adjustZoom(-.5);
    case 'zoomReset':return adjustZoom(0);
    case 'zoom':
      if(enlarged){
        if(enlarged.moved){enlarged.moved=false;return;}
        return adjustZoom(enlarged.scale>1?0:1);
      }
      if(cams().length===1)return enlargeCamera(el.closest('.feed'));
      if(ui.sound!==id)ui.sound='';
      if(ui.mode==='focus'&&id!==ui.primary){ui.primary=id;return render();}
      ui.primary=id;ui.mode=ui.mode==='grid'?'single':'grid';return render();
    case 'more':return dropdown(el,state?.viewer?[
      ['watch:'+id,t('Live view','En vivo'),'radio'],
      ['history:'+id,t('View events','Ver eventos'),'history'],
      ['export:'+id,t('Export clip','Exportar clip'),'download'],
      ...(ui.seek===null?[['retryLive:'+id,t('Reconnect viewer','Reconectar visor'),'refresh-cw']]:[])
    ]:[
      ...(!demo&&ui.seek!==null&&ui.page==='live'?[[ 'protectVideo:'+id,
        tracks[id]?.holds?.some(([a,b])=>a<=ui.seek&&ui.seek<b)?t('Release segment','Quitar protección'):t('Protect segment · 60 days','Proteger segmento · 60 días'),'lock']]:[]),
      ...(!demo?[['diagnose:'+id,t('Diagnostics','Diagnóstico'),'activity']]:[]),
      ['watch:'+id,t('Live view','En vivo'),'radio'],
      ['edit:'+id,t('Camera settings','Ajustes de cámara'),'settings-2'],
      ['history:'+id,t('View events','Ver eventos'),'history'],
      ['export:'+id,t('Export clip','Exportar clip'),'download'],
      ...(demo?[['simulate:'+id,t('Simulate motion','Simular movimiento'),'activity']]:
        [['streams:'+id,t('Change streams','Cambiar flujos'),'radio'],
          ...(ui.page==='live'?(ui.seek===null?[['retryLive:'+id,t('Reconnect viewer','Reconectar visor'),'refresh-cw']]:[]):
            [['reconnect:'+id,t('Reconnect','Reconectar'),'refresh-cw']])]),
      ['remove:'+id,t('Remove camera','Quitar cámara'),'trash-2']]);
    case 'simulate':
      if(!c.motion.enabled)return toast(t('Motion is disabled','Detección desactivada'));
      allSamples.unshift({id:Date.now(),cam:id,kind:'motion',start_ms:now()-100,dur:7});
      ui.primary=id;ui.activityFilter='all';ui.hideSide=false;ui.page='live';ui.wall=false;
      ui.seek=ui.end=null;ui.playing=false;ui.mode='grid';
      await refresh(true);$('[data-cam="'+id+'"]')?.classList.add('alert');
      return toast(t('Motion detected · ','Movimiento detectado · ')+(c.name||samples()[c.sample]));
    case 'retryLive':{
      // Retrying playback should never restart the writer or tear down other tiles.
      const current=players.find(p=>p.c.id===id&&p.base===null&&!p.dead);
      if(!current)return;
      rtcBackoff.delete(id);
      return replaceFeed(current,current.quality);
    }
    case 'reconnect':await api('cameras/'+id+'/reconnect',{});rtcBackoff.delete(id);toast(t('Reconnecting…','Reconectando…'));return refresh(true);
    case 'remove':
      if(!confirm(t('Remove this camera? Its recordings will leave this view. Existing files remain subject to retention.','¿Quitar la cámara? Sus grabaciones saldrán de esta vista. Los archivos siguen sujetos a la política de retención.')))return;
      if(demo)state.cameras=cams().filter(item=>item!==c);
      else await api('cameras/'+id,{},'DELETE');
      ui.camFilter=ui.activityFilter='all';ui.mode='grid';
      return refresh(true);
    case 'add':return addCamera();
    case 'timelineExport':return exportDialog(primary()?.id);
    case 'export':return exportDialog(id);
    case 'inventory':return exportInventory();
    case 'streams':return addCamera(c);
    case 'edit':return editCamera(c);
    case 'sound':return toggleAudio(id);
    case 'snapshot':return saveFrame(id);
    case 'filter':return dropdown(el,[['all',t('All cameras','Todas las cámaras')],...layoutCameras().map(item=>[item.id,item.name||samples()[item.sample]])].map(([key,title])=>['feed:'+key,title,'',ui.activityFilter===key]));
    case 'clearSide':case 'feed':ui.activityFilter=id||'all';return refresh();
    case 'clearEvents':ui.activityFilter='all';return navigate('events');
    case 'history':ui.activityFilter=id;return navigate('events');
    case 'event':return eventDetail(findEvent());
    case 'lock':return lockEvent(findEvent());
    case 'hold':return lockEvent(openedEvent);
    case 'jump': {
      const moment=Number($('#showMoment',modal)?.dataset.moment);
      const begin=Number($('.eventMovie video',modal)?.dataset.begin);
      const speed=Number($('#eventSpeed',modal)?.value);
      if(reviewRates.includes(speed))ui.speed=speed;
      ui.page='live';ui.mode='grid';ui.primary=openedEvent.cam;
      ui.seek=moment||(openedEvent.frame_ms?Math.max(begin||0,openedEvent.frame_ms-5000):begin)||openedEvent.start_ms;
      modal.close();
      ui.playing=true;
      ui.end=Math.min(now(),ui.seek+ui.span*.6);
      window.scrollTo(0,0);return showRecordings();
    }
    case 'play':
      if(ui.seek===null)return fromLive(120,true);
      if(!ui.playing&&players.length&&players.every(p=>p.error||p.finished))return goTo(ui.seek,true);
      if(ui.playing)ui.seek=reviewCursor(players,performance.now());
      ui.playing=!ui.playing;
      for(const p of [...players]){
        if(ui.playing&&p.error&&!p.retry)restartRecording(p,ui.seek);
        else syncPlayback(p);
      }
      timelineControls();return paintTracks();
    case 'clipSkip':return skipInClip(Number(id));
    case 'skip':
      if(!reviewJumps.includes(Math.abs(Number(id))))return;
      return ui.seek===null?fromLive(reviewJump(true)):goTo(ui.seek+Number(id)*1000);
    case 'live':return goTo(null);
    case 'hour':return goTo((ui.seek??now())+Number(id)*ui.span);
    case 'speed':return dropdown(el,playbackControls().rates.map(v=>['rate:'+v,speedChoice(v),'',v===ui.speed]));
    case 'rate':
      changeReviewRate(Number(id));
      $('#timeline .speed')?.focus({preventScroll:true});
      return;
    case 'timeRange':return dropdown(el,spans.map(span=>['setRange:'+span,spanLabel(span),'clock-3',span===ui.span]));
    case 'setRange':
    case 'scale':
      ui.span=name==='setRange'?Number(id):spans[spans.indexOf(ui.span)-Number(id)]||ui.span;
      if(ui.seek!==null)ui.end=Math.min(now(),ui.seek+ui.span*.55);
      timelineControls();return updateTimeline();
  }
}
document.addEventListener('change',e=>{
  if(e.target.matches('select.reviewSpeed'))changeReviewRate(Number(e.target.value));
});
document.addEventListener('click',e=>{
  menu.hidden=true;
  // Backdrop clicks never discard a dialog. Use its own controls or Escape.
  const el=e.target.closest('[data-do]');
  if(el)dispatch(el).catch(err=>toast(err.message));
});
document.addEventListener('keydown',e=>{
  if(e.key==='Escape'){
    if(!menu.hidden){menu.hidden=true;return;}
    if(modal.open)return;
    if(videoWall)return leaveVideoWall();
    if(enlarged)return exitZoom();
    if(ui.wall)setViewerPanels(false,ui.hideSide);
    else if(ui.mode!=='grid'&&ui.page==='live'&&authenticated){ui.mode='grid';render();}
  }
});
window.addEventListener('resize',()=>menu.hidden=true);
window.addEventListener('scroll',()=>menu.hidden=true);
let polling=false;
if(demo)seedDemo();
refresh(true).then(()=>{
  // One-time Mac setup choice. This opens the optional model picker only.
  if(location.hash==='#local-ai'&&authenticated&&!demo&&state?.mac_recorder){
    history.replaceState(null,'',location.pathname);
    openLocalAI();
  }
});
// A 200 ms tick spans over three seconds in a 16× scan. Follow the
// presented frames more often only while a fast scan is visible.
function schedulePlaybackTick(){
  const grouped=ui.seek!==null&&ui.playing&&!document.hidden&&players.length>1;
  const scan=ui.seek!==null&&ui.playing&&ui.speed>4&&!document.hidden;
  setTimeout(()=>{
    schedulePlaybackTick();
    tick();
  },scan?40:grouped?(ui.speed>=2&&sampleGrid()?22:ui.speed>1?55:70):200);
}
schedulePlaybackTick();
setInterval(()=>{if(authenticated && !document.hidden && !dragging && menu.hidden && !polling) {polling=true;refresh().finally(()=>polling=false);}},demo?30000:6500);
function resumeFeeds(event){
  if(document.hidden||!authenticated)return;
  for(const p of [...players])p.resumeLive?.(event?.type==='online');
  refresh();
}
document.addEventListener('visibilitychange',resumeFeeds);
window.addEventListener('online',resumeFeeds);
window.addEventListener('pagehide',()=>{
  for(const p of players)if(p.lease){
    fetch('/api/cameras/'+p.c.id+'/preview',{method:'POST',keepalive:true,
      headers:{'Content-Type':'application/json'},body:JSON.stringify({quality:p.quality,viewer:tabId,release:true})}).catch(()=>{});
    p.lease=false;
  }
  disposePlayers();
});
window.addEventListener('pageshow',e=>{if(e.persisted&&authenticated)refresh(true);});
