'use strict';
const optionsHtml = (items,value) => items.map(([key,title])=>`<option value="${esc(key)}" ${key===value?'selected':''}>${title}</option>`).join('');
const cameraSelect = (id,value,all=true) => `<select id="${id}" aria-label="${pages().cameras[0]}">${optionsHtml([
  ...(all?[['all',t('All cameras','Todas las cámaras')]]:[]),...cams().map(c=>[c.id,camName(c)])
],value)}</select>`;
function welcome() {
  return `<div class="welcome card"><span class="welcomeLens">${icon('cctv',39)}</span>
    <h2>${t('Connect your first camera','Conecta tu primera cámara')}</h2>
    <p>${t('Discover cameras on your local network or connect a stream with its RTSP URL.','Busca cámaras en la red local o conecta un flujo con su enlace RTSP.')}</p>
    ${addCam()}${demo?'':'<a href="?demo" class="link">'+t('Explore the demo','Explorar la demo')+'</a>'}</div>`;
}
function eventRow(ev,archive=false) {
  const [kind,sym]=kinds()[ev.kind],locked=isLocked(ev);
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
          <span class="when"><small>${timeOf(ev.start_ms,true)}</small></span>
        </span>
      </button>
      ${btn('lock:'+ev.id,action,locked?'lock':'lock-open','icon eventLock'+(locked?' blue':''),'',17)}
    </div>`;
  }
  return `<div class="event ${ev.kind}">
    <button class="eventBody" data-do="event:${ev.id}" title="${esc(date)}">
      <span class="thumb">${img?`<img loading="lazy" decoding="async" src="${img}" alt="">`:icon('video-off')}
        <span class="activityPlay">${icon('play',13)}</span>
        ${locked?`<span class="activityLock">${icon('lock',12)}</span>`:''}
      </span>
      <span class="eventText"><strong>${icon(sym,15)}${kind}</strong>
        <small>${camName(cam(ev.cam))}</small></span>
      <span class="when"><time>${timeOf(ev.start_ms)}</time><small>${ago(ev.start_ms)}</small></span>
    </button>
  </div>`;
}
const emptyEvents = () => `<div class="empty">${icon('history',26)}${t('No events found','Sin eventos')}</div>`;
function renderActivity() {
  const el=$('#activity');
  if(!el)return;
  const previousTop=$('.eventList',el)?.scrollTop||0;
  const filtered=ui.activityFilter!=='all';
  el.innerHTML=`<div class="sideTitle">
    <h2>${icon('pulse',19)}${t('Recent activity','Actividad reciente')}</h2>
    ${btn('filter',t('Filter by camera','Filtrar por cámara'),'list-filter','icon'+(filtered?' blue':''),'',20)}
  </div>
    ${filtered?pill('clearSide',camName(cam(ui.activityFilter)),'x','btn small filter'):''}
    <div class="eventList">${events.length?events.slice(0,12).map(e=>eventRow(e)).join(''):emptyEvents()}</div>
    <button class="viewAll" data-do="nav:events">${t('View all events','Ver todos los eventos')}${icon('arrow-right',16)}</button>`;
  $('.eventList',el).scrollTop=previousTop;
}
function eventsView() {
  const types=[['all',t('All events','Todos los eventos')],['locked',t('Protected','Protegidos')]];
  if(demo)types.push(...Object.entries(kinds()).map(([id,[label]])=>[id,label]));
  const exportLabel=t('Export clip','Exportar clip');
  const layout=pref('archive-layout')==='list'?'list':'grid';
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
    </div>
    <section class="archive" data-view="${layout}"></section>`;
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
function renderEventList() {
  const archive=$('.archive');
  if(!archive)return;
  const today=dateOf(now());
  // Keep focus, image loads and scroll position intact on unchanged background polls.
  const signature=JSON.stringify([today,recorderZone(),state.settings?.time_format,
    events.map(ev=>[ev.id,ev.cam,ev.kind,ev.start_ms,ev.dur,ev.thumb,isLocked(ev)])]);
  if(archive.eventSignature===signature)return;
  const days=new Map();
  for(const ev of events){
    const key=dateOf(ev.start_ms);
    if(!days.has(key))days.set(key,[]);
    days.get(key).push(ev);
  }
  archive.innerHTML=events.length?[...days].map(([date,clips])=>{
    const label=date===today?t('Today','Hoy'):recorderLabel(clips[0].start_ms,{dateStyle:'long'});
    return `<section class="archiveDay">
      <h2><time datetime="${date}">${label}</time><span>${clips.length}</span></h2>
      <div class="clipStrip">${clips.map(ev=>eventRow(ev,true)).join('')}</div>
    </section>`;
  }).join('')+(events.length===500?'<p>'+t('Showing the latest 500. Filter by date to see earlier events.','Últimos 500. Elige una fecha para ver eventos anteriores.')+'</p>':''):emptyEvents();
  archive.eventSignature=signature;
}
let openedEvent;
function eventDetail(ev) {
  if(!ev)return;
  openedEvent=ev;
  const locked=isLocked(ev), c=cam(ev.cam);
  const [kind,sym]=kinds()[ev.kind];
  const href=clip(c.id,ev.start_ms,Math.min(900000,(ev.dur+5)*1000));
  const expiry=locked?recorderLabel(ev.protected_until_ms):'';
  popup(camName(c),`<div class="row spread detailLine ${ev.kind}"><strong>${icon(sym)}${kind}</strong>
    <span>${dayLabel(ev.start_ms)} · ${timeOf(ev.start_ms,true)} · ${Math.round(ev.dur)} s</span></div>
    <div class="preview">${demo?`<img src="${thumb(ev)}" alt="">`:`<video controls autoplay muted playsinline src="${href}" poster="${thumb(ev)}"></video>`}</div>
    <div class="hint" id="clipHint">${demo?t('Sample image · Simulated event','Imagen de muestra · Evento simulado'):''}</div>
    <div class="hint">${locked?t('Protected until ','Protegido hasta ')+expiry:t('Protect available footage against automatic cleanup for 60 days.','Protege el video disponible de la limpieza automática por 60 días.')}</div>
    <div class="actions">
      ${pill('hold',locked?t('Unlock','Desbloquear'):t('Protect 60 days','Proteger 60 días'),locked?'lock-open':'lock')}
      ${demo?btn('snapshot:'+c.id,t('Save snapshot','Guardar captura'),'camera','btn square'):`<a class="btn eventDownload" href="${href}&download=1" download>${icon('download',16)}${t('Save MP4','Guardar MP4')}</a>`}
      ${pill('jump',t('Open timeline','Ver línea de tiempo'),'history','btn primary')}
    </div>`,true);
  if(!demo)$('video',modal).onerror=()=>{
    $('#clipHint',modal).textContent=t('The clip is unavailable. A recent recording may still be processing.','El clip no está disponible. Si es reciente, podría estar procesándose.');
  };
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
  const ratio=s.total?100*(s.total-s.free)/s.total:0;
  const stat=(label,value)=>{
    const percent=value==null?null:Math.min(100,Math.max(0,Math.round(value)));
    return `<span><i class="gauge" aria-hidden="true" style="--usage:${percent??0}%"></i>${label} <b>${percent==null?'—':percent+'%'}</b></span>`;
  };
  el.innerHTML=`<button class="system" data-do="nav:storage">
    <span class="row spread"><strong>${icon('server',18)}${t('Recorder','Grabador')}</strong>
      <span class="status">${dot(ok?'green':'red')}${ok?t('Healthy','Normal'):t('Check','Revisar')}</span></span>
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
    const streamCount=c.streams?.profiles?.length>1?liveProfiles(c).length+t(' streams',' flujos'):
      c.live.sub?t('Dual stream','Doble flujo'):t('Main stream','Flujo principal');
    const spec=(label,stream)=>`<small class="streamSpec"><span>${label}</span>${esc(describeStream(stream))}</small>`;
    return `<section class="card cameraItem">
      <button type="button" data-do="watch:${c.id}" class="camImage" aria-label="${t('Live view','En vivo')} · ${name}">
        ${c.live.snapshot?`<img loading="lazy" decoding="async" src="${snap(c)}" alt="${name}">`:icon('cctv',40)}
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
        ${c.streams?.sub?spec(t('Secondary','Secundario'),c.streams.sub):''}
        <div class="row camActions">
          ${pill('edit:'+c.id,t('Configure','Configurar'),'settings-2')}
          ${!demo?pill('streams:'+c.id,t('Change streams','Cambiar flujos'),'radio','btn streamSettings'):''}
          ${btn('more:'+c.id,t('Options','Opciones'),'ellipsis','btn square')}
        </div>
      </div>
    </section>`;
  };
  $('main').innerHTML=`<div class="toolbar cameraToolbar"><h1>${pages().cameras[0]}</h1>
    ${cams().length?`<div class="row">${btn('inventory',t('Export camera inventory as CSV','Exportar inventario de cámaras en CSV'),'download','btn exportInventory','<span>'+t('Export CSV','Exportar CSV')+'</span>')}${addCam()}</div>`:''}</div>
    ${!cams().length?welcome():`<div class="cameraList">${cams().map(cameraCard).join('')}</div>`}`;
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
