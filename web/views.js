'use strict';
const optionsHtml = (items,value) => items.map(([key,title])=>`<option value="${esc(key)}" ${key===value?'selected':''}>${title}</option>`).join('');
const cameraSelect = (id,value,all=true) => `<select id="${id}" aria-label="${pages().cameras[0]}">${optionsHtml([
  ...(all?[['all',t('All cameras','Todas las cámaras')]]:[]),...layoutCameras().map(c=>[c.id,camName(c)])
],value)}</select>`;
function welcome() {
  if(state?.viewer)return `<div class="welcome card">${icon('cctv',39)}<h2>${t('No cameras available','No hay cámaras disponibles')}</h2></div>`;
  return `<div class="welcome card"><span class="welcomeLens">${icon('cctv',39)}</span>
    <h2>${t('Connect your first camera','Conecta tu primera cámara')}</h2>
    <p>${t('Discover cameras on your local network or connect a stream with its RTSP URL.','Busca cámaras en la red local o conecta un flujo con su enlace RTSP.')}</p>
    ${addCam()}${demo?'':'<a href="?demo" class="link">'+t('Explore the demo','Explorar la demo')+'</a>'}</div>`;
}
function eventRow(ev,archive=false) {
  const [kind,sym]=aiEventTitle(ev),locked=isLocked(ev);
  const img=thumb(ev), date=recorderLabel(ev.start_ms,{dateStyle:'medium',timeStyle:'medium'});
  if(archive){
    const duration=Math.max(0,Math.round(ev.dur));
    const name=camName(cam(ev.cam));
    const action=locked?t('Remove protection','Quitar protección'):t('Protect for 60 days','Proteger 60 días');
    return `<div class="event ${ev.kind}">
      <button type="button" class="eventBody" data-do="event:${ev.id}" title="${name} · ${esc(date)}">
        <span class="thumb">${img?`<img loading="lazy" decoding="async" src="${img}" alt="">`:icon('video-off',24)}
          <span class="dur">${Math.floor(duration/60)}:${pad(duration%60)}</span>
        </span>
        <span class="eventKind">${icon(sym,15)}${kind}</span>
        <span class="eventText">
          <strong>${name}</strong>
          ${aiCaption(ev)}
          <span class="when"><small>${timeOf(ev.start_ms,true)}</small></span>
        </span>
      </button>
      ${state?.viewer?'':btn('lock:'+ev.id,action,locked?'lock':'lock-open','icon eventLock'+(locked?' blue':''),'',17)}
    </div>`;
  }
  return `<div class="event ${ev.kind}">
    <button class="eventBody" data-do="event:${ev.id}" title="${esc(date)}">
      <span class="thumb">${img?`<img loading="lazy" decoding="async" src="${img}" alt="">`:icon('video-off')}
        <span class="activityPlay">${icon('play',13)}</span>
        ${locked?`<span class="activityLock">${icon('lock',12)}</span>`:''}
      </span>
      <span class="eventText"><strong>${icon(sym,15)}${kind}</strong>
        ${aiCaption(ev)}
        <small>${camName(cam(ev.cam))}</small></span>
      <span class="when"><time>${timeOf(ev.start_ms)}</time><small>${ago(ev.start_ms)}</small></span>
    </button>
  </div>`;
}
const emptyEvents = () => `<div class="empty">${icon('history',26)}${t('No events found','Sin eventos')}</div>`;
// API results arrive newest first. Subtract recorder-local minutes and seconds
// to keep half-hour offsets and the two occurrences of a DST hour separate.
function eventGroups(clips,byKind=false) {
  const groups=new Map();
  for(const ev of clips){
    const stamp=recorderStamp(ev.start_ms);
    const hourStart=Math.floor(ev.start_ms/1000)-Number(stamp.slice(14,16))*60-Number(stamp.slice(17));
    const key=hourStart+'/'+(byKind?ev.kind:'')+'/'+ev.cam;
    if(!groups.has(key))groups.set(key,[]);
    groups.get(key).push(ev);
  }
  return groups;
}
function activityGroup(key,[latest,...earlier],open) {
  const row=eventRow(latest);
  if(!earlier.length)return row;
  const count=earlier.length;
  return `<div class="activityGroup">${row}
    <details data-group="${esc(key)}" ${open?'open':''}>
      <summary>${t(count+' more in the same hour',count+' más en la misma hora')}${icon('chevron-down',15)}</summary>
      <div>${earlier.map(ev=>`<button type="button" data-do="event:${ev.id}"
        title="${camName(cam(ev.cam))} · ${esc(recorderLabel(ev.start_ms,{dateStyle:'medium',timeStyle:'medium'}))}">
        ${icon('play',13)}${timeOf(ev.start_ms,true)}${isLocked(ev)?icon('lock',12):''}</button>`).join('')}</div>
    </details></div>`;
}
// Keep open groups and keyboard focus across background updates, including
// when a new event moves a group to the top of the list.
function eventViewState(el) {
  const opened=new Set($$('details[open]',el).map(node=>node.dataset.group));
  const active=el.contains(document.activeElement)?document.activeElement:null;
  const action=active?.dataset.do, group=active?.closest('details')?.dataset.group;
  return {opened,restore(){
    if(!active)return;
    const button=action && $$('[data-do]',el).find(node=>node.dataset.do===action);
    const summary=group && $$('details',el).find(node=>node.dataset.group===group)?.querySelector('summary');
    (button||summary)?.focus({preventScroll:true});
  }};
}
function renderActivity() {
  const el=$('#activity');
  if(!el)return;
  const previousTop=$('.eventList',el)?.scrollTop||0;
  const filtered=ui.activityFilter!=='all';
  const signature=JSON.stringify([lang,ui.activityFilter,recorderZone(),timeFormat(),
    events.map(ev=>[ev.id,ev.cam,ev.kind,ev.ai,ev.start_ms,ev.thumb,ev.frame_ms,isLocked(ev),ago(ev.start_ms)])]);
  if(el.eventSignature===signature)return;
  const {opened,restore}=eventViewState(el);
  const groups=[...eventGroups(events,true)].slice(0,12);
  el.innerHTML=`<div class="sideTitle">
    <h2>${icon('pulse',19)}${t('Recent activity','Actividad reciente')}</h2>
    ${btn('filter',t('Filter by camera','Filtrar por cámara'),'list-filter','icon'+(filtered?' blue':''),'',20)}
  </div>
    ${filtered?pill('clearSide',camName(cam(ui.activityFilter)),'x','btn small filter'):''}
    <div class="eventList">${groups.length?groups.map(([key,clips])=>activityGroup(key,clips,opened.has(key))).join(''):emptyEvents()}</div>
    <button class="viewAll" data-do="nav:events">${t('View all events','Ver todos los eventos')}${icon('arrow-right',16)}</button>`;
  $('.eventList',el).scrollTop=previousTop;
  restore();
  el.eventSignature=signature;
}
function eventsView() {
  const types=[['all',t('All events','Todos los eventos')],['locked',t('Protected','Protegidos')]];
  if(demo)types.push(...Object.entries(kinds()).map(([id,[label]])=>[id,label]));
  else types.push(['person',t('People','Personas')],['vehicle',t('Vehicles','Vehículos')],
    ['animal',t('Animals','Animales')],['match',t('Possible matches','Posibles coincidencias')],
    ['described',t('With description','Con descripción')]);
  const exportLabel=t('Export clip','Exportar clip');
  const layout=pref('archive-layout')==='list'?'list':'grid';
  const choice=pref('archive-grouped');
  const grouped=choice===null?events.length>=30:choice==='true';
  const modes=[['grid',t('Grid','Cuadrícula')],['list',t('List','Lista')]];
  $('main').innerHTML=`<div class="toolbar eventsToolbar">
    <h1>${pages().events[0]}</h1>
    <div class="row eventActions">
      <div class="segment eventDisplay" role="group" aria-label="${t('Event layout','Vista de eventos')}">
        ${modes.map(([mode,label])=>`<button type="button" data-archive-mode="${mode}" aria-label="${label}" title="${label}"
           aria-pressed="${mode===layout}" class="${mode===layout?'picked':''}">
           ${mode==='grid'?icon('layout-grid'):'<i class="rowsIcon" aria-hidden="true"></i>'}</button>`).join('')}
      </div>
      ${cams().length?btn('export',exportLabel,'download','btn primary','<span>'+exportLabel+'</span>'):''}
    </div></div>
    <div class="row filters archiveFilters" role="group" aria-label="${t('Filter events','Filtrar eventos')}">
      ${cameraSelect('camFilter',ui.camFilter)}
      <select id="typeFilter" aria-label="${pages().events[0]}">${optionsHtml(types,ui.typeFilter)}</select>
      <input type="date" aria-label="${t('Date','Fecha')}" id="eventDay" max="${dateOf(now())}" value="${ui.eventDay}">
      ${btn('clearEvents',t('Clear filters','Limpiar filtros'),'rotate-ccw','btn square')}
      <button type="button" class="btn archiveGrouping" aria-pressed="${grouped}">
        ${icon('eventStack',17)}${t('Group by camera & hour','Agrupar por cámara y hora')}
      </button>
    </div>
    <section class="archive" data-view="${layout}"></section>`;
  const grouping=$('.archiveGrouping');
  grouping.onclick=()=>{
    const enabled=String(grouping.getAttribute('aria-pressed')!=='true');
    grouping.setAttribute('aria-pressed',enabled);
    pref('archive-grouped',enabled);
    renderEventList();
  };
  const switches=$$('[data-archive-mode]');
  for(const button of switches)button.onclick=()=>{
    const mode=button.dataset.archiveMode;
    $('.archive').dataset.view=mode;
    pref('archive-layout',mode);
    for(const item of switches){
      item.classList.toggle('picked',item===button);
      item.setAttribute('aria-pressed',String(item===button));
    }
  };
  for(const el of $$('.archiveFilters input,.archiveFilters select'))el.onchange=()=>{ui[el.id]=el.value;refresh();};
  renderEventList();
}
// One mark per minute with activity. A quiet interval stays blank instead of
// implying that a recording was missing or that motion lasted the whole hour.
function activityMinutes(clips) {
  const minutes=new Set(clips.map(ev=>Number(recorderStamp(ev.start_ms).slice(14,16))));
  const marks=[...minutes].map(minute=>`M${minute*4+2} 1v10`).join('');
  return `<span class="activityMinutes" title="${t('Minutes with activity','Minutos con actividad')}" aria-hidden="true">
    <svg viewBox="0 0 240 12" preserveAspectRatio="none" width="100%" height="12">
      <path d="M1 6H240" stroke="var(--edge)" stroke-dasharray="2 2" stroke-width="5"/>
      <path d="${marks}" stroke="currentColor" stroke-width="2"/>
    </svg>
    <span><span>:00</span><span>:15</span><span>:30</span><span>:45</span><span>:59</span></span>
  </span>`;
}
function archiveGroup(key,clips,open) {
  const latest=clips[0], first=clips[clips.length-1], count=clips.length;
  const locked=clips.filter(isLocked).length;
  const preview=clips.find(thumb);
  const seconds=timeOf(first.start_ms)===timeOf(latest.start_ms);
  const range=count===1?timeOf(first.start_ms,true):timeOf(first.start_ms,seconds)+' – '+timeOf(latest.start_ms,seconds);
  return `<details class="archiveGroup" data-group="${esc(key)}" ${open?'open':''}>
    <summary>
      <span class="groupPreview">${preview?`<img loading="lazy" decoding="async" src="${thumb(preview)}" alt="">`:icon('video-off',20)}</span>
      <span class="groupCaption"><strong>${camName(cam(latest.cam))}</strong><small>${range}</small></span>
      ${activityMinutes(clips)}
      ${locked?`<span class="groupLocked" title="${t('Protected','Protegidos')}">${icon('lock',14)}${locked}</span>`:''}
      <span class="groupCount">${count} ${count===1?t('event','evento'):t('events','eventos')}</span>
      ${icon('chevron-down',17)}
    </summary>
    <div class="clipStrip"></div>
  </details>`;
}
function renderEventList() {
  const archive=$('.archive');
  if(!archive)return;
  const today=dateOf(now()),grouped=$('.archiveGrouping').getAttribute('aria-pressed')==='true';
  // Keep focus, image loads and scroll position intact on unchanged background polls.
  const signature=JSON.stringify([today,grouped,recorderZone(),state.settings?.time_format,
    events.map(ev=>[ev.id,ev.cam,ev.kind,ev.ai,ev.start_ms,ev.dur,ev.thumb,ev.frame_ms,isLocked(ev)])]);
  if(archive.eventSignature===signature)return;
  const {opened,restore}=eventViewState(archive);
  const days=new Map(),groups=new Map();
  for(const ev of events){
    const key=dateOf(ev.start_ms);
    if(!days.has(key))days.set(key,[]);
    days.get(key).push(ev);
  }
  const limit=events.length>=500?`<p class="archiveLimit">${t(
    'Showing the last 500 events. Choose a date to see earlier ones.',
    'Se muestran los últimos 500 eventos. Elige una fecha para ver los anteriores.')}</p>`:'';
  archive.innerHTML=events.length?limit+[...days].map(([date,clips])=>{
    const label=date===today?t('Today','Hoy'):recorderLabel(clips[0].start_ms,{dateStyle:'long'});
    const dayGroups=grouped?eventGroups(clips):null;
    if(grouped)for(const [key,items] of dayGroups)groups.set(key,items);
    return `<section class="archiveDay">
      <h2><time datetime="${date}">${label}</time><span>${clips.length}</span></h2>
      ${grouped?[...dayGroups].map(([key,items])=>archiveGroup(key,items,opened.has(key))).join(''):
        `<div class="clipStrip">${clips.map(ev=>eventRow(ev,true)).join('')}</div>`}
    </section>`;
  }).join(''):emptyEvents();
  // Large archives only need the individual player buttons for expanded groups.
  for(const details of $$('.archiveGroup',archive)){
    const fill=()=>{
      const strip=$('.clipStrip',details);
      if(details.open && !strip.childElementCount)
        strip.innerHTML=groups.get(details.dataset.group).map(ev=>eventRow(ev,true)).join('');
    };
    details.ontoggle=fill;
    if(details.open)fill();
  }
  restore();
  archive.eventSignature=signature;
}
let openedEvent;
function eventDetail(ev) {
  if(!ev)return;
  openedEvent=ev;
  const locked=isLocked(ev), c=cam(ev.cam);
  const [kind,sym]=aiEventTitle(ev);
  const photo=thumb(ev);
  const evidence=`<div class="eventEvidence" ${photo?'':'hidden'}>
    <button type="button" aria-pressed="false">
      ${photo?`<img src="${photo}" alt="">`:''}
      <span>${t('Alert photo','Foto del aviso')}</span><span>${t('Back to video','Volver al video')}</span>
    </button>
    <small>${t('Comparing with the video…','Comparando con el video…')}</small>
    <button class="btn" id="findPhoto" type="button" hidden>${t('Find photo','Buscar foto')}</button>
    <button class="btn" id="freezeMoment" type="button" hidden>${icon('pause',14)}
      ${t('Pause on match','Pausar en la coincidencia')}</button>
    <button class="btn" id="showMoment" type="button" hidden>${icon('play',14)}
      ${t('Replay moment','Repetir momento')}</button></div>`;
  const expiry=locked?recorderLabel(ev.protected_until_ms):'';
  popup(camName(c),`<div class="row spread detailLine ${ev.kind}"><strong>${icon(sym)}${kind}</strong>
    <span>${dayLabel(ev.start_ms)} · ${timeOf(ev.start_ms,true)} · ${Math.round(ev.dur)} s</span></div>
    <div class="preview eventMovie">${demo?`<img src="${photo}" alt="">`:
      `<video controls autoplay muted playsinline></video>${photo?`<img class="still" src="${photo}" alt="${t('Alert photo','Foto del aviso')}">`:''}`}</div>
    <div class="eventPlayback">
      ${demo?'':`<div class="eventTransport">${jumpButton(true,true)}<label class="eventSpeed">${t('Speed','Velocidad')}
        <select id="eventSpeed" disabled aria-label="${t('Clip playback speed','Velocidad del video')}">${reviewOptions()}</select>
      </label>${jumpButton(false,true)}</div><span id="eventClock" class="eventClock" hidden></span>`}
      <div class="hint" id="clipHint">${demo?t('Sample image · Simulated event','Imagen de muestra · Evento simulado'):t('Opening video…','Abriendo video…')}</div>
    </div>
    ${demo?'':evidence}
    ${demo?'':'<div id="aiDetail">'+aiEventDetail(ev)+'</div>'}
    ${state?.viewer?'':`<div class="hint">${locked?t('Protected until ','Protegido hasta ')+expiry:t('Protect available footage against automatic cleanup for 60 days.','Protege el video disponible de la limpieza automática por 60 días.')}</div>`}
    <div class="actions">
      ${state?.viewer?'':pill('hold',locked?t('Unlock','Desbloquear'):t('Protect 60 days','Proteger 60 días'),locked?'lock-open':'lock')}
      ${demo?btn('snapshot:'+c.id,t('Save snapshot','Guardar captura'),'camera','btn square'):`<a class="btn eventDownload" hidden download>${icon('download',16)}${t('Save MP4','Guardar MP4')}</a>`}
      ${pill('jump',t('See all at this time','Ver todas a esta hora'),'history','btn primary')}
    </div>`,true);
  if(!demo)openEventVideo(ev,$('video',modal));
}
async function lockEvent(ev) {
  if(!ev)return;
  const protect=!isLocked(ev);
  if(!protect&&!confirm(t('Remove protection? Normal cleanup will apply.','¿Quitar la protección? Se aplicará la limpieza normal.')))return;
  ev.protected_until_ms=demo?(protect?now()+60*day:0):
    (await api('events/'+ev.id,{protected:protect},'PATCH')).protected_until_ms;
  if(modal.open)eventDetail(ev);
  await refresh();
  if(!modal.open)toast(protect?t('Protected for 60 days','Protegido por 60 días'):t('Protection removed','Protección eliminada'));
}
function renderHealth() {
  const el=$('#health');
  if(!el)return;
  const {system,ok}=state.health, s=state.storage;
  if(state.viewer){
    el.innerHTML=`<div class="system linkedInfo"><strong>${icon('monitor',18)} ${t('Linked screen','Pantalla vinculada')}</strong>
      <p>${t('Live view, activity and recordings','En vivo, actividad y grabaciones')}</p>
      ${pill('settings',t('Settings','Ajustes'),'settings')}</div>`;
    return;
  }
  const ratio=s.total?100*(s.total-s.free)/s.total:0;
  const stat=(label,value)=>{
    const percent=value==null?null:Math.min(100,Math.max(0,Math.round(value)));
    return `<span><i class="gauge" aria-hidden="true" style="--usage:${percent??0}%"></i>${label} <b>${percent==null?'—':percent+'%'}</b></span>`;
  };
  el.innerHTML=`<button class="system" data-do="nav:storage">
    <span class="row spread"><strong>${icon('server',18)}${t('My recorder','Mi grabador')}</strong>
      <span class="status">${dot(ok?'green':'red')}${ok?t('All good','Todo bien'):t('Check','Revisar')}</span></span>
    <span class="recorderClock row spread" title="${esc(recorderZone())}"><span>${icon('clock-3',15)}${esc(recorderZone().split('/').pop().replaceAll('_',' '))}</span><time>${timeOf(now(),true)}</time></span>
    <span class="row spread disk"><span>${t('Storage','Almacenamiento')}</span><span>${s.available?bytes(s.total-s.free)+' / '+bytes(s.total):'—'}</span></span>
    <span class="meter"><i style="width:${ratio}%"></i></span>
    <span class="row stats">${stat('CPU',system.cpu)}<i class="sep"></i>
    ${stat('RAM',system.mem_total?system.mem_used/system.mem_total*100:null)}</span></button>`;
}
const saved=()=>demo?t('Updated for this demo','Actualizado para esta demo'):t('Saved','Guardado');
function camerasView() {
  const cameraCard=c=>{
    const name=camName(c);
    const ok=c.recording||c.status==='online'&&!c.recording_enabled;
    const previous=!c.live.snapshot&&events.find(ev=>ev.cam===c.id&&ev.thumb);
    const image=c.live.snapshot?snap(c):previous&&thumb(previous);
    const streamCount=c.streams?.profiles?.length>1?liveProfiles(c).length+t(' streams',' flujos'):
      c.live.sub?t('Dual stream','Doble flujo'):t('Main stream','Flujo principal');
    const spec=(label,stream)=>`<small class="streamSpec"><span>${label}</span>${esc(describeStream(stream))}</small>`;
    return `<section class="card cameraItem">
      <button type="button" data-do="watch:${c.id}" class="camImage" aria-label="${t('Live view','En vivo')} · ${name}">
        <span class="noPreview">${icon('cctv',27)}${t('Preview unavailable','Vista previa no disponible')}</span>
        ${image?`<img loading="lazy" decoding="async" src="${image}" alt="${name}">`:''}
        ${previous?`<span class="previewTime">${t('Event','Evento')} · ${dayLabel(previous.start_ms)} · ${timeOf(previous.start_ms)}</span>`:''}
        <span class="openCamera">${icon('radio',19)}${t('Live view','En vivo')}</span>
      </button>
      <div class="camInfo">
        <div class="camHeading"><h2>${name}</h2>
          <span class="camState">${dot(ok?'green':'red')}${cameraStatus(c)}</span></div>
        ${!demo?`<small class="camHost">${esc(c.host)}${c.streams?.source?' · '+esc(c.streams.source.toUpperCase()):''}</small>`:''}
        <div class="camFeatures"><span>${icon('video',15)}${streamCount}</span>
          <span>${icon('activity',15)}${c.motion.enabled?t('Motion on','Movimiento activo'):t('Motion off','Movimiento apagado')}</span>
        </div>
        ${spec(t('Recording','Grabación'),c.streams?.main||c)}
        ${c.streams?.sub?spec(t('Secondary','Secundario'),c.streams.sub):
          `<small class="streamSpec"><span>${t('Secondary','Secundario')}</span>${hasSub(c)?t('Enabled','Activo'):t('Off','Desactivado')}</small>`}
        <div class="row camActions">
          ${pill('edit:'+c.id,t('Configure','Configurar'),'settings-2')}
          ${!demo?pill('streams:'+c.id,t('Change streams','Cambiar flujos'),'radio','btn streamSettings'):''}
          ${btn('more:'+c.id,t('Options','Opciones'),'ellipsis','btn square')}
        </div>
      </div>
    </section>`;
  };
  $('main').innerHTML=`<div class="toolbar cameraToolbar"><h1>${pages().cameras[0]}</h1>
    ${cams().length?`<div class="row">${orderButton()}${btn('inventory',t('Export camera inventory as CSV','Exportar inventario de cámaras en CSV'),'download','btn exportInventory','<span>'+t('Export CSV','Exportar CSV')+'</span>')}${addCam()}</div>`:''}</div>
    ${!cams().length?welcome():`<div class="cameraList">${layoutCameras().map(cameraCard).join('')}</div>`}`;
  for(const image of $$('.camImage img')){
    image.onerror=()=>{image.nextElementSibling?.classList.contains('previewTime')&&image.nextElementSibling.remove();image.remove();};
  }
}
function sampleCameraForm() {
  const name=t('Add camera','Añadir cámara');
  popup(name,`<form id="newCam" class="form">
    <label>${t('Camera name','Nombre de la cámara')}<input required name="name" maxlength="60" placeholder="${samples().drive}"></label>
    <p>${t('Choose a sample scene. ONVIF discovery and RTSP are available after signing into the recorder.','Elige una escena de muestra. La búsqueda ONVIF y RTSP están disponibles al iniciar sesión en el grabador.')}</p>
    <label>${t('Demo scene','Escena de muestra')}<select name="sample">${optionsHtml(Object.entries(samples()),'drive')}</select></label>
    <div class="actions">${pill('close',t('Cancel','Cancelar'))}<button class="btn primary">${name}</button></div></form>`);
  $('#newCam').onsubmit=e=>{
    e.preventDefault();
    const data=Object.fromEntries(new FormData(e.target));
    if(!data.name.trim())return;
    cams().push(sampleCam(data.sample,'sample'+Date.now(),data.name.trim()));
    modal.close();
    ui.mode='grid';ui.seek=ui.end=null;ui.playing=false;
    refresh(true);toast(saved());
  };
}
function zoneRects(zones) {
  return zones.map(z=>`<i class="zone" style="left:${100*z.x}%;top:${100*z.y}%;width:${100*z.w}%;height:${100*z.h}%"></i>`).join('');
}
function editCamera(c) {
  const m=c.motion;
  const zones=[...m.zones];
  const toggle=(label,key,on)=>`<label class="row spread">${label}<input type="checkbox" name="${key}" ${on?'checked':''}></label>`;
  popup(t('Camera settings','Ajustes de cámara'),`<form class="form" id="edit">
    <label>${t('Name','Nombre')}<input name="name" required maxlength="60" value="${camName(c)}"></label>
    ${toggle(t('Continuous recording','Grabación continua'),'recording',c.recording_enabled)}
    ${toggle(t('Include audio when available','Incluir audio si está disponible'),'audio',c.audio)}
    ${toggle(t('Motion detection','Detección de movimiento'),'motion_enabled',m.enabled)}
    <p>${t('Pausing recording keeps live view available. Motion can still save thumbnails.','Pausar la grabación mantiene la vista en vivo. El detector puede seguir guardando miniaturas.')}</p>
    <label>${t('Sensitivity','Sensibilidad')}<input type="range" name="sensitivity" value="${m.sensitivity}"></label>
    <div class="columns">
      <label>${t('Min. motion (s)','Movimiento mín. (s)')}<input name="min_duration" type="number" min="1" max="60" value="${m.min_duration}" required></label>
      <label>${t('Cooldown (s)','Espera (s)')}<input name="cooldown" type="number" min="0" max="600" value="${m.cooldown}" required></label>
    </div>
    <div class="row spread"><b>${t('Exclusion zones','Zonas de exclusión')}</b>${pill('undo',t('Undo','Deshacer'),'rotate-ccw','link')}</div>
    <p>${t('Drag to ignore motion in up to 12 areas. Recordings stay visible.','Arrastra para ignorar movimiento en hasta 12 áreas. La grabación sigue visible.')}</p>
    <div class="zoneEditor">${c.live.snapshot?`<img draggable="false" src="${snap(c)}" alt="">`:t('Waiting for snapshot','Esperando captura')}<div id="rects">${zoneRects(zones)}</div></div>
    <div class="actions">${pill('close',t('Cancel','Cancelar'))}<button class="btn primary">${t('Save changes','Guardar cambios')}</button></div></form>`);
  const area=$('.zoneEditor'),form=$('#edit');
  let start, current;
  const position=e=>{
    const r=area.getBoundingClientRect(), bound=v=>Math.min(1,Math.max(0,v));
    return [bound((e.clientX-r.left)/r.width),bound((e.clientY-r.top)/r.height)];
  };
  const draw=()=>$('#rects').innerHTML=zoneRects(current?[...zones,current]:zones);
  $('[data-do="undo"]',form).onclick=()=>{zones.pop();draw();};
  area.onpointerdown=e=>{
    if(!c.live.snapshot || zones.length>=12 || e.button!==0)return;
    start=position(e); area.setPointerCapture(e.pointerId);
  };
  area.onpointermove=e=>{
    if(!start)return;
    const [x,y]=position(e);
    current={x:Math.min(x,start[0]),y:Math.min(y,start[1]),w:Math.abs(x-start[0]),h:Math.abs(y-start[1])}; draw();
  };
  area.onpointerup=()=>{
    if(current && current.w>.015 && current.h>.015)zones.push(current);
    start=current=null;draw();
  };
  area.onpointercancel=()=>{start=current=null;draw();};
  form.onsubmit=async e=>{
    e.preventDefault();
    const data=Object.fromEntries(new FormData(form));
    if(!data.name.trim())return;
    for(const k of ['recording','motion_enabled','audio'])data[k]=form.elements[k].checked;
    data.zones=zones;
    try {
      if(demo){
        c.name=data.name;c.audio=data.audio;c.recording=c.recording_enabled=data.recording;
        Object.assign(m,{enabled:data.motion_enabled,sensitivity:data.sensitivity,min_duration:data.min_duration,cooldown:data.cooldown,zones});
      }else await api('cameras/'+c.id,data,'PATCH');
      modal.close();toast(saved());refresh(true);
    }catch(err){toast(err.message);}
  };
}
