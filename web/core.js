'use strict';
const $ = (selector, node = document) => node.querySelector(selector);
const $$ = (selector, node = document) => [...node.querySelectorAll(selector)];
const app = $('#app'), modal = $('#modal'), menu = $('#menu');
// The first Monterey system WebKit predates native HTML dialogs. Limit the
// compatibility path to this one element, keeping the same close events.
if(!Object.hasOwn)Object.defineProperty(Object,'hasOwn',{
  value:(value,key)=>Object.prototype.hasOwnProperty.call(value,key),configurable:true,writable:true});
if(modal?.tagName==='DIALOG'&&typeof modal.showModal!=='function'){
  let prior=null;
  modal.dataset.fallback='true';
  modal.setAttribute('role','dialog');
  modal.setAttribute('aria-modal','true');
  modal.tabIndex=-1;
  const controls=()=>$$('button:not(:disabled),input:not(:disabled),select:not(:disabled),textarea:not(:disabled),a[href],[tabindex="0"]',modal)
    .filter(el=>el.getClientRects().length);
  modal.showModal=()=>{
    if(!modal.open)prior=document.activeElement;
    modal.open=true;
    modal.setAttribute('open','');
    app.setAttribute('aria-hidden','true');
    (controls()[0]||modal).focus();
  };
  modal.close=()=>{
    if(!modal.open)return;
    modal.open=false;
    modal.removeAttribute('open');
    app.removeAttribute('aria-hidden');
    if(prior?.isConnected)prior.focus();
    prior=null;
    modal.dispatchEvent(new Event('close'));
  };
  document.addEventListener('keydown',e=>{
    if(!modal.open)return;
    if(e.key==='Escape'){
      e.stopImmediatePropagation();e.preventDefault();modal.close();return;
    }
    if(e.key!=='Tab')return;
    const list=controls(),i=list.indexOf(document.activeElement);
    const next=i<0?0:(i+(e.shiftKey?-1:1)+list.length)%list.length;
    e.preventDefault();(list[next]||modal).focus();
  },true);
}
const demo = !!window.demoImages || location.protocol === 'file:' || new URLSearchParams(location.search).has('demo');
const hour = 3600000, day = 24 * hour, GiB = 1024 ** 3;
const pref = (key, value) => {
  try {
    if (value === undefined) return localStorage.getItem('veoveo.' + key);
    localStorage.setItem('veoveo.' + key, value);
  } catch {}
};
let lang = (pref('lang') || navigator.language || 'en').startsWith('es') ? 'es' : 'en';
const t = (en, es) => lang === 'en' ? en : es;
const locale = () => t('en-US','es-PR');
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => (
  {'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
const icon = (name, size = 18) => `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths[name]}</svg>`;
const btn = (action, label, symbol, css = 'icon', text = '', size = 18) =>
  `<button type="button" class="${css}" data-do="${esc(action)}" title="${esc(label)}" aria-label="${esc(label)}">${symbol ? icon(symbol, size) : ''}${text}</button>`;
const pill = (action, name, symbol, css='btn') => btn(action, name, symbol, css, esc(name));
const dot = (color = 'green') => `<i class="dot ${color}"></i>`;
const pad = v => String(v).padStart(2, '0');
const dateOf = ms => recorderStamp(ms).slice(0,10);
function timeOf(ms, sec=false) {
  const stamp=recorderStamp(ms).slice(11,sec?19:16);
  if(timeFormat()==='24')return stamp;
  const hours=Number(stamp.slice(0,2));
  return (hours%12||12)+stamp.slice(2)+(hours>=12?' PM':' AM');
}
const dayLabel = ms => dateOf(ms) === dateOf(now()) ? t('Today','Hoy') :
  recorderLabel(ms,{month:'short',day:'numeric'});
const ago = ms => {
  const n = Math.floor((now()-ms)/60000);
  if (n < 1) return t('Just now', 'Ahora');
  if (n < 60) return t(n+' min ago','Hace '+n+' min');
  if (n < 1440) return t(Math.floor(n/60)+' hr ago','Hace '+Math.floor(n/60)+' h');
  return dayLabel(ms);
};
const bytes = b => b == null ? '—' : b >= GiB * 1024 ? (b/GiB/1024).toFixed(1)+' TiB' :
  b >= GiB ? (b/GiB).toFixed(1)+' GiB' : (b*1024/GiB).toFixed(0)+' MiB';
const pages = () => ({
  live: [t('Live view','En vivo'),'liveScreen'],
  events: [t('Activity','Actividad'),'eventStack'],
  cameras: [t('Cameras','Cámaras'),'cctv'],
  storage: [t('Storage','Espacio'),'hard-drive']
});
const kinds = () => ({
  person: [t('Person','Persona'),'user'],
  vehicle: [t('Vehicle','Vehículo'),'car'],
  pet: [t('Pet','Mascota'),'paw-print'],
  motion: [t('Motion','Movimiento'),'activity']
});
const samples = () => ({
  entrance:t('Front door','Entrada'), drive:t('Driveway','Marquesina'),
  patio:t('Backyard','Patio'), side:t('Side gate','Portón lateral')
});
const photo = id => window.demoImages?.[id] || 'demo/'+id+'.jpg';
let needsSetup=false, recoveryAvailable=false, passkeySite=false, dsmConsole="";
let state, events = [], allSamples = [], offset = 0, failed = false, authenticated = false;
const ui = {
  page:'live', mode:'grid', primary:'', hideSide:false, wall:false,
  boxes:true, zones:false, span:hour, end:null, seek:null, playing:false, speed:1,
  camFilter:'all', typeFilter:'all', eventDay:'', activityFilter:'all', sound:''
};
const now = () => demo||!offset ? Date.now() : Math.round(performance.now()+offset);
const cams = () => state?.cameras || [];
const cam = id => cams().find(c=>c.id === id);
const camName = c => c ? esc(c.name || samples()[c.sample]) : '—';
const isLocked = ev => ev.protected_until_ms > now();
const thumb = ev => demo ? photo(cam(ev.cam)?.sample) :
  ev.thumb ? '/api/thumb/'+ev.id+'.jpg?'+new URLSearchParams({
    v:ev.frame_ms||ev.start_ms,cam:ev.cam,start:ev.start_ms
  }) : '';
const snap = c => demo ? photo(c.sample) : '/api/snapshot/'+c.id+'.jpg?t='+Date.now();
const clip = (id, ms, duration = 180000, download = false) =>
  '/api/clip.mp4?' + new URLSearchParams({cam:id,start:Math.round(ms),dur:Math.round(duration),clock:'review',...(download ? {download:1} : {})});

function sampleCam(sample, id=sample, name='') {
  return {id,name,sample,status:'online',recording:true,recording_enabled:true,audio:true,
    width:2688,height:1520,video_codec:'h264',audio_codec:'aac',host:'Demo',
    live:{main:true,sub:true,snapshot:true},
    motion:{enabled:true,sensitivity:50,min_duration:2,cooldown:30,zones:[],worker:'running'}};
}
function seedDemo() {
  const cameras = Object.keys(samples()).map(key=>sampleCam(key));
  const base = now();
  const pattern = ['entrance','drive','patio','side','entrance','patio','drive','entrance','side','patio','drive','side','drive','entrance','side','patio','side','entrance','drive','entrance','side','drive','patio','entrance','patio','side','drive','entrance'];
  const minutes = [1,4,8,13,17,21,23,28,32,33,37,40,43,45,48,49,51,54,56,57,58,59,79,145,387,822,1350,1790];
  allSamples = pattern.map((id,i) => ({cam:id,id:i+1,kind:i===4||i===5 ? 'motion' :
    ({entrance:'person',drive:'vehicle',patio:'pet',side:'motion'})[id],
    start_ms:base-minutes[i]*60000-(9*i%50)*1000,dur:8+(i*13)%35,thumb:true,
    protected_until_ms:i===3?base+59*day:0}));
  state = {cameras,version:'0.9.22',storage:{
    available:true,total:55.8*1024*GiB,free:43.2*1024*GiB,recordings:10.9*1024*GiB,other:1.7*1024*GiB,
    per_day:243*GiB,oldest_ms:base-45*day,root:'/recordings'},
    settings:{retention_mode:'free',retention_days:30,retention_free_gb:500,root:'/recordings',roots:['/recordings']},
    health:{ok:true,system:{cpu:18,mem_used:6.4*GiB,mem_total:20*GiB}}};
}
async function api(path, data, method = data ? 'POST' : 'GET') {
  if (demo) throw Error('Demo');
  const abort=new AbortController();
  const cameraRequest=path.startsWith('cameras/')&&!path.endsWith('/preview')||path==='cameras';
  // A lost renewal must leave time to retry within the 25 s viewer lease.
  // Camera setup and discovery still need their longer deadline.
  const renewal=path.endsWith('/webrtc')&&data?.action==='renew';
  const deadline=setTimeout(()=>abort.abort(),
    renewal?3000:cameraRequest?100000:path==='ai'&&data?.action==='enroll'?45000:15000);
  let response,result;
  try {
    response = await fetch('/api/'+path,{method,cache:'no-store',signal:abort.signal,mode:'same-origin',
    ...(data ? {headers:{'Content-Type':'application/json'},body:JSON.stringify(data)} : {})});
    if (response.status === 401 && path !== 'login' && path !== 'recover') {
      const wasSignedIn=authenticated;
      authenticated=false;
      state=null;
      events=[];
      openedEvent=null;
      clearAIAlert();
      if(modal.open) modal.close();
      if(path==='state'){
        const flags=await response.json().catch(()=>({}));
        needsSetup=flags.setup_required===true;
        recoveryAvailable=flags.recovery_available===true;
        passkeySite=flags.passkeys===true;
        dsmConsole=flags.dsm_console||'';
      }
      // A late 401 must not clear a file selection or credentials being typed.
      const active=needsSetup?'#firstRun':recoveryAvailable?'#login[data-dsm], #recover':'#login:not([data-dsm])';
      if(!$(active))loginView();
      if(wasSignedIn&&path!=='state')refresh(true);
      throw Error(t('Sign in to continue','Inicia sesión para continuar'));
    }
    if(path==='recovery-file'&&response.ok){
      if(response.status!==200||response.headers.get('Content-Type')?.split(';')[0]!=='text/plain')throw Error('Invalid file');
      return await response.blob();
    }
    result = await response.json();
  } finally {clearTimeout(deadline);}
  if (!response.ok || result.ok === false) throw Object.assign(Error(result.error||'Error'),result);
  return result;
}
let timer;
function toast(text) {
  const box=$('#toast');
  box.textContent=text;
  box.hidden=false;
  clearTimeout(timer);
  timer=setTimeout(()=>box.hidden=true,3600);
}
function releaseEventVideo() {
  const video=$('.eventMovie video',modal);
  if(!video)return;
  video.stopComparison?.();
  video.cancelReview?.();
  video.pause();
  releaseMedia(video);
}
function popup(title, body, wide=false) {
  menu.hidden=true;
  releaseEventVideo();
  modal.className=wide?'wide':'';
  modal.innerHTML=`<div class="modalTitle"><h2 id="modalTitle">${title}</h2>${btn('close',t('Close','Cerrar'),'x')}</div>${body}`;
  modal.showModal();
}
modal.addEventListener('close',()=>{
  if(!modal.open){
    releaseEventVideo();modal.innerHTML='';
    if(approvingOnEntry){
      approvingOnEntry=false;
      if(authenticated)refresh(true);
    }
  }
});
function dropdown(el, options) {
  const rect=el.getBoundingClientRect();
  menu.innerHTML=options.map(([action,label,symbol,on])=>
    btn(action,label,symbol,'menuItem'+(on?' selected':''),esc(label)+(on?icon('check',16):''),17)).join('');
  appearance.syncControls(menu);
  menu.hidden=false;
  menu.style.left=Math.max(10, Math.min(innerWidth-menu.offsetWidth-12,rect.right-menu.offsetWidth))+'px';
  menu.style.top=(rect.bottom+menu.offsetHeight+16<innerHeight?rect.bottom+6:Math.max(8,rect.top-menu.offsetHeight-6))+'px';
}
const brand = () => `<div class="brand"><img src="${appearance.logo()}" width="576" height="144" alt=""><span>VeoVeo</span></div>`;
const language = () => btn('language',t('Change language','Cambiar idioma'),'globe','language',lang.toUpperCase()+icon('chevron-down',14),17);
const themeTitle=()=>t('Appearance','Aspecto');
const themeChoices=()=>[
  ['light',t('Light','Claro'),'sun'],
  ['dark',t('Dark','Oscuro'),'moon'],
  ['system',t('System','Sistema'),'monitor']
];
const appearancePanel=(labels=false)=>`<div class="themePicker" role="group" aria-label="${themeTitle()}">
  ${themeChoices().map(([key,title,symbol])=>`<button type="button" data-do="appearance:${key}" title="${title}" aria-label="${title}"
    aria-pressed="${appearance.mode===key}">${icon(symbol,17)}${labels?title:''}</button>`).join('')}
</div>`;
const themeButton=()=>btn('themes',themeTitle(),'appearance','icon themeButton','',19);
const orderButton = () => !state?.viewer&&cams().length>1?btn('reorder',t('Reorder cameras','Reordenar cámaras'),'sortCameras',
  'btn reorderCameras','<span>'+t('Reorder','Reordenar')+'</span>'):'';
const addCam = () => state?.viewer?'':btn('add',t('Add camera','Añadir cámara'),'plus','btn primary add','<span>'+t('Add camera','Añadir cámara')+'</span>',18);
// Shortcuts never request additional camera streams or thumbnails.
function refreshShortcuts() {
  const group=$('#shortcuts');
  if(!group)return;
  const list=layoutCameras(), current=ui.page==='live'&&ui.mode==='single'?ui.primary:'';
  const favorites=savedLayouts.favorites.map((view,i)=>view.order.some(id=>cam(id))?
    btn('favorite:'+i,view.name,'bookmark','shortcut',`<span>${esc(view.name)}</span>`,16):'').join('');
  const cameras=list.map(c=>{
    const name=c.name||samples()[c.sample], status=cameraStatus(c);
    const selected=c.id===current?' current':'';
    return btn('quick:'+c.id,name+' · '+status,'video','shortcut'+selected,
        `<span>${esc(name)}</span>${cameraStatusDot(c)}`,17);
  }).join('');
  const html=(favorites?`<h3>${t('Saved layouts','Vistas guardadas')}</h3>${favorites}`:'')+
    (cameras?`<h3>${t('Quick view','Vista rápida')}</h3>${cameras}`:'');
  if(group._content===html)return;
  const target=group.contains(document.activeElement)&&document.activeElement.dataset.do;
  group.innerHTML=html;
  group._content=html;
  if(target)$$('button',group).find(b=>b.dataset.do===target)?.focus({preventScroll:true});
}
const sidebarLabel=collapsed=>collapsed?t('Expand sidebar','Expandir barra lateral'):t('Collapse sidebar','Contraer barra lateral');
function setSidebar(collapsed) {
  app.classList.toggle('compact',collapsed);
  const control=$('[data-do="sidebar"]');
  if(control){
    control.setAttribute('aria-expanded',String(!collapsed));
    control.title=sidebarLabel(collapsed);
    control.setAttribute('aria-label',control.title);
  }
}
const narrowSidebar=matchMedia('(max-width: 1259px)');
const sidebarState=()=>pref('sidebar')!=='open';
narrowSidebar.addEventListener('change',()=>{if($('header'))setSidebar(sidebarState());});
const playbackTitle=()=>ui.seek===null?(state?.settings?.home_name||t('My home','Mi casa')):t('Recordings','Grabaciones');
function refreshHomeTitle(){
  if(ui.page!=='live')return;
  const title=playbackTitle(), heading=$('.liveToolbar .homeTitle');
  if(document.title!=='VeoVeo · '+title)document.title='VeoVeo · '+title;
  if(!heading)return;
  const editable=ui.seek===null&&!state?.viewer;
  if(heading.dataset.name===title&&!!$('button',heading)===editable)return;
  heading.dataset.name=title;
  heading.title=title;
  const label=`<span dir="auto">${esc(title)}</span>`;
  heading.innerHTML=editable?btn('renameHome',t('Edit home name','Editar nombre de la casa')+' · '+title,
    '', 'editHome',label+icon('pencil',15)):label;
}
function syncPlaybackNav(){
  const past=ui.page==='live'&&ui.seek!==null;
  for(const button of $$('nav [data-do="nav:live"],nav [data-do="recordings"]')){
    const active=ui.page==='live'&&(button.dataset.do==='recordings')===past;
    button.classList.toggle('active',active);
    if(active)button.setAttribute('aria-current','page');
    else button.removeAttribute('aria-current');
  }
  refreshHomeTitle();
}
function shell() {
  document.documentElement.lang=lang;
  document.title='VeoVeo · '+pages()[ui.page][0];
  app.className=ui.wall?'wall':'';
  app.classList.toggle('linkedView',!!state?.viewer);
  app.innerHTML=`<header>
    <div class="brandRow">${brand()}${btn('sidebar',sidebarLabel(false),'panel-left','icon','',19)}</div>
    <nav class="mobileNav" aria-label="${t('Main navigation','Navegación principal')}">${Object.entries(pages()).filter(([key])=>!state?.viewer||['live','events'].includes(key)).map(([key,[name,sym]])=>
      btn('nav:'+key,name,sym,ui.page===key?'active':'',`<span>${name}</span>`,20)+(key==='events'?
      btn('recordings',t('Recordings','Grabaciones'),'history','',`<span>${t('Recordings','Grabaciones')}</span>`,20):'')).join('')}</nav>
    <div id="shortcuts"></div>
    <div class="utilities">
      ${demo?pill('demo','Demo','flask-conical','demo'):''}
      ${appearancePanel()}
      <div class="sidebarFooter">
        ${btn('settings',t('Settings','Ajustes'),'settings','icon sidebarSettings',`<span>${t('Settings','Ajustes')}</span>`,20)}
        ${themeButton()}${language()}
      </div>
    </div></header>
    <button id="alarms" data-do="alerts" role="status" hidden></button><div id="warning" role="alert" hidden></div>
    <div id="updateNotice" aria-live="polite" aria-atomic="true" hidden></div>
    ${recoveryReminder()}<main></main>`;
  refreshUpdateNotice();
  syncPlaybackNav();
  setSidebar(sidebarState());
  refreshShortcuts();
  requestAnimationFrame(appearance.checkContrast);
}
function loginView({recover=false,reset=false,updatedUser=''}={}) {
  if(videoWall)leaveVideoWall(false);
  disposePlayers();
  document.documentElement.lang=lang;
  if(needsSetup&&!demo)return firstRunView();
  if(recover&&recoveryAvailable&&!demo)return firstRunView(true);
  document.title='VeoVeo · '+t('Sign in','Iniciar sesión');
  app.className='auth';
  app.innerHTML=`<form id="login" class="card form" method="post" ${recoveryAvailable?'data-dsm':''}>${brand()}
    <h1>${t('Sign in','Iniciar sesión')}</h1>
    ${updatedUser?`<div class="result" role="status">${t('Account updated. Sign in again.','Cuenta actualizada. Vuelve a iniciar sesión.')}</div>`:''}
    ${reset?`<div class="result" role="status">${t('Account updated. Sign in and download your new recovery file. The old file no longer works.',
      'Cuenta actualizada. Inicia sesión y descarga el nuevo archivo de recuperación. El anterior ya no funciona.')}</div>`:''}
    ${passkeySite&&canUsePasskey()?`<button id="usePasskey" type="button" class="btn primary">${icon('shield-check',19)}${t('Sign in with a passkey','Entrar con passkey')}</button>`:''}
    <label>${t('Username','Usuario')}<input name="user" value="${recoveryAvailable?'':'admin'}" required autocomplete="username" autocapitalize="off" spellcheck="false"></label>
    <label>${t('Password','Contraseña')}<input name="password" type="password" required autocomplete="current-password"></label>
    <div class="error" role="alert"></div><button class="btn primary" type="submit">${t('Sign in','Entrar')}</button>
    ${!demo&&canLinkHere()?pill('linkHere',t('Use another device','Entrar con otro dispositivo'),'monitor'):''}
    ${recoveryAvailable?`<button id="forgotPassword" class="link" type="button">${t('Forgot password?','¿Olvidaste tu contraseña?')}</button>`:''}
    ${dsmConsole?`<button id="useDSM" class="link" type="button">${t('Recover through DSM','Recuperar mediante DSM')}</button>`:''}
    <div class="row spread"><a href="?demo" class="link">${t('Explore demo','Explorar la demo')}</a><div class="row">${themeButton()}${language()}</div></div></form>`;
  if($('#usePasskey'))$('#usePasskey').onclick=passkeyLogin;
  if($('#useDSM'))$('#useDSM').onclick=()=>dsmHelp(dsmConsole);
  if(recoveryAvailable)$('#forgotPassword').onclick=()=>loginView({recover:true});
  if(updatedUser){
    $('#login [name=user]').value=updatedUser;
    $('#login [name=password]').focus();
  }
  if(reset)$('#login [name=user]').focus();
  $('#login').onsubmit=async e=>{
    e.preventDefault();
    const form=e.target;
    if(form.hasAttribute('aria-busy'))return;
    form.setAttribute('aria-busy','true');
    const buttons=$$('button',form);
    buttons.forEach(button=>button.disabled=true);
    try {
      await api('login',Object.fromEntries(new FormData(form)));
      recoverySkipped=false;
      await refresh(true);
    } catch(err) {
      $('.error',form).textContent=t('Sign-in failed. Check your login or the connection.','No se pudo entrar. Revisa tus datos o la conexión.');
    } finally {
      buttons.forEach(button=>button.disabled=false);
      form.removeAttribute('aria-busy');
    }
  };
}
let requestId=0;
let approvingOnEntry=false;
async function refresh(full=false) {
  const request=++requestId;
  const previousEvent=events[0];
  const archive=ui.page==='events';
  const filter=archive?ui.camFilter:ui.activityFilter;
  const [start,end]=archive && ui.eventDay ? recorderDay(ui.eventDay) : [0,0];
  const locked=archive && ui.typeFilter==='locked';
  const query=new URLSearchParams({limit:archive?500:60,cam:filter,...(start?{start,end}:{}),...(locked?{protected:1}:{})});
  if(archive&&!demo&&!['all','locked'].includes(ui.typeFilter))query.set('label',ui.typeFilter);
  const signature=()=>JSON.stringify(cams().map(c=>ui.page==='storage'?[c.id,c.name]:ui.page==='live'?
    [c.id,c.name,c.audio,c.streams,c.motion.zones]:[c.id,c.name,c.status,c.recording,c.audio,c.live]));
  const old=signature();
  try {
    if(demo) {
      events=allSamples.filter(e=>cam(e.cam) && (filter==='all'||filter===e.cam) &&
        (!locked||isLocked(e)) && (!start||(e.start_ms>=start && e.start_ms<end)) &&
        (!archive || ['all','locked',e.kind].includes(ui.typeFilter)));
    } else {
      // Use the state request midpoint. A slow events query or a device clock
      // change must not shift the displayed time or playback position.
      const sent=performance.now();
      const fresh=await api('state');
      const sampled=(sent+performance.now())/2;
      if(request!==requestId)return;
      // The viewer only needs the authenticated state. Don't hold any
      // WebRTC offer or preview behind a slow activity query.
      const activity=ui.page==='live'?null:await api('events?'+query);
      if(request!==requestId)return;
      offset=fresh.now-sampled;
      state=fresh;
      if(fresh.viewer && !['events','live'].includes(ui.page))ui.page='live';
      recoveryAvailable=fresh.recovery_available===true;
      if(!recoveryAvailable||fresh.recovery_saved)$('#recoveryReminder')?.remove();
      if(activity)events=activity.map(classifyEvent);
      else if(!$('#grid'))events=[];
    }
    needsSetup=false;
    authenticated=true;
    const recover=failed;
    failed=false;
    if (!cam(ui.primary)) ui.primary=layoutCameras()[0]?.id||'';
    if(recover&&$('#warning'))$('#warning').hidden=true;
    // Scanning a code opens an approval sheet. Don't subscribe to cameras
    // in the background while it is open, even across polling or sign-in.
    // A link opened inside an existing live view keeps its players.
    if(!demo&&!state.viewer&&!modal.open&&scannedCode&&!$('main')){
      app.className='auth';
      app.innerHTML=brand();
      offerPendingScreen();
      approvingOnEntry=modal.open;
    }
    if(approvingOnEntry&&modal.open)return;
    const rebuild=full || old!==signature() || !$('main');
    if(rebuild) render();
    else if(ui.page==='live' && cams().length) {
      if(!demo)refreshFeeds();
      renderHealth(); updateTimeline();
    } else if(ui.page==='events') renderEventList();
    else if(ui.page==='storage') storageStats();
    if(!rebuild)refreshHomeTitle();
    if(!demo){
      if(full&&!state.viewer)offerPendingScreen();
      if(!rebuild)refreshUpdateNotice();
      refreshMonitor();refreshShortcuts();
    }
    if(ui.page==='live'&&cams().length){
      if(!demo){
        let activity;
        try { activity=await api('events?'+query); }
        catch {
          if(request!==requestId||!authenticated||ui.page!=='live')return;
          const warning=$('#warning');
          if(warning){
            failed=true;
            warning.hidden=false;
            warning.textContent=t('Recent activity unavailable. Retrying…','Actividad reciente no disponible. Reintentando…');
          }
          return;
        }
        if(request!==requestId||!authenticated||ui.page!=='live')return;
        const previous=events;
        events=activity.map(classifyEvent);
        if(!rebuild&&ui.seek===null&&!modal.open)showAIAlert(previous);
      }
      renderActivity();
      const latest=events[0];
      if(!demo && !rebuild && ui.seek===null && latest && latest.id!==previousEvent?.id && now()-latest.start_ms<120000){
        const tile=$('[data-cam="'+latest.cam+'"]');
        if(tile) {
          tile.classList.add('alert');
          setTimeout(()=>tile.classList.remove('alert'),3000);
        }
      }
    }
    if(!demo&&modal.open&&$('#aiDetail'))refreshAIDetail();
  } catch(err) {
    if(request!==requestId)return;
    if(approvingOnEntry&&modal.open)return;
    if(!authenticated) {
      if(!$('#login, #firstRun, #recover')) loginView();
      if(!err.message.startsWith(t('Sign in','Inicia'))) $('.error',app).textContent=t('Server unavailable','Servidor no disponible');
    } else {
      failed=true;
      if(!$('#warning')) shell();
      $('#warning').hidden=false;
      $('#warning').textContent=t('Connection lost. Showing the last known state. Retrying…','Sin conexión. Se muestra el último estado conocido. Reintentando…');
    }
    if(demo) throw err;
  }
}
function render() {
  if(approvingOnEntry&&modal.open)return;
  if(ui.page!=='live'||!cams().length){
    if(videoWall)leaveVideoWall(false);
    ui.wall=false;
  }
  disposePlayers();
  shell();
  $('nav .active')?.setAttribute('aria-current','page');
  ({live:liveView,events:eventsView,cameras:camerasView,storage:storageView})[ui.page]();
}
function showRecordings(){
  // Replace the old players in this turn. While a state request is pending
  // tick() could otherwise move the new cursor back to their time (or stop
  // playback if the previous selection had no footage).
  render();
  return refresh();
}
function navigate(page) {
  if(state?.viewer&&!['live','recordings','events'].includes(page))return;
  const past=page==='recordings';
  if(past)page='live';
  clearAIAlert();
  if(modal.open) modal.close();
  ui.page=page;
  ui.playing=false;
  ui.wall=false;
  ui.seek=ui.end=null;
  if(!past)ui.speed=1;
  if(past&&cams().length){
    ui.mode='grid';
    ui.seek=now()-120000;
    ui.end=now();
    ui.playing=true;
  }
  ui.sound='';
  if(page!=='live')disposePlayers();
  if(page==='events') {
    ui.camFilter=ui.activityFilter;
    ui.eventDay='';
    ui.typeFilter='all';
  }
  window.scrollTo(0,0);
  if(past&&ui.seek!==null)return showRecordings();
  refresh(true);
}
