'use strict';

const storageUnits={MB:1e6,GB:1e9,TB:1e12};
const storageNumber=(n,digits=1)=>Number(n).toLocaleString(locale(),{maximumFractionDigits:digits});
function budgetBytes(n) {
  if(n==null||!Number.isFinite(n))return '—';
  if(n===0)return '0 MB';
  if(n<1e5)return '< 0.1 MB';
  const unit=n>=1e12?'TB':n>=1e9?'GB':'MB';
  return storageNumber(n/storageUnits[unit],2)+' '+unit;
}
function budgetDays(days) {
  if(!Number.isFinite(days))return '—';
  return days<1?storageNumber(days*24)+' h':storageNumber(days)+t(' days',' días');
}
const budgetValue=(cap,pool)=>cap?Math.floor(cap.value*(cap.unit==='%'?pool/100:storageUnits[cap.unit])):null;
function budgetInput(id,name,cap,required=false) {
  return `<div class="budgetField" data-limit="${id}">
    <label>${name}<input type="number" inputmode="decimal" name="limit_${id}" min="0" step="any" placeholder="${required?'500':t('No limit','Sin límite')}" value="${esc(cap?.value??'')}" ${required?'required':''}></label>
    <select name="unit_${id}" aria-label="${name} · ${t('Unit','Unidad')}">${optionsHtml(['MB','GB','TB','%'].map(u=>[u,u]),cap?.unit||'GB')}</select>
  </div>`;
}
function storageView() {
  const s=state.settings;
  $('main').innerHTML=`<div class="toolbar storageHeading"><h1>${pages().storage[0]}</h1><span id="volumeState" role="status"></span></div>
    <div class="storageLayout">
      <section id="usage" class="card pad"></section>
      <form class="card pad form" id="retention">
        <h2>${t('Automatic cleanup','Limpieza automática')}</h2>
        <label class="pathSelect">${t('Recording folder','Carpeta de grabación')}<select name="root" ${cams().length||state.storage.segments?'disabled':''}>${optionsHtml((s.roots?.length?s.roots:[s.root]).map((r,i)=>[r,esc(r.length<=22?r:(i+1)+' · …'+r.slice(-16))]),s.root)}</select></label>
        <label>${t('Retention policy','Política de retención')}<select name="retention_mode">${optionsHtml([
          ['free',t('Maintain free space','Mantener espacio libre')],
          ['capacity',t('Recording size limit','Límite de grabaciones')],
          ['days',t('Keep a fixed number of days','Conservar por días')],
          ['combined',t('Size limit and days','Límite y días')],
          ['never',t('Manual cleanup only','Solo limpieza manual')]],s.retention_mode)}</select></label>
        <div id="globalLimit">
          ${budgetInput('global',t('Total recording limit','Límite total de grabaciones'),s.retention_limit,true)}
          <div class="budgetExamples">${[[500,'GB'],[2,'TB'],[10,'TB'],[20,'TB'],[80,'%']].map(([n,u])=>
            `<button type="button" data-cap="${n}" data-unit="${u}">${n} ${u}</button>`).join('')}</div>
        </div>
        <label id="days">${t('Days to keep','Días a conservar')}<input type="number" min="1" max="3650" name="retention_days" value="${s.retention_days}" required></label>
        <label id="free">${t('Minimum free space (GiB)','Espacio libre mínimo (GiB)')}<input type="number" min="1" max="100000" name="retention_free_gb" value="${s.retention_free_gb}" required></label>
        ${cams().length?`<details id="cameraBudgets" ${Object.keys(s.camera_limits||{}).length?'open':''}>
          <summary>${t('Per-camera limits','Límites por cámara')}</summary>
          <p>${t('Leave blank to share the total budget.','Deja el campo vacío para compartir el espacio total.')}</p>
          ${cams().map(c=>budgetInput(c.id,camName(c),s.camera_limits?.[c.id])).join('')}
        </details>`:''}
        <p id="percentHint">${t('Percentages use free space plus existing recordings, minus the reserve.','Los porcentajes usan el espacio libre más las grabaciones existentes, menos la reserva.')}</p>
        <div id="budgetPreview" role="status"></div>
        <p id="retentionHint"></p>
        <button class="btn primary">${t('Save changes','Guardar cambios')}</button>
      </form>
      <section class="card pad" id="usageByCamera"></section>
    </div>`;
  const form=$('#retention');
  function readLimit(el){
    const value=Number($('input',el).value),unit=$('select',el).value;
    return value?{value,unit}:null;
  }
  function readPolicy() {
    const data=Object.fromEntries(new FormData(form));
    const policy={retention_mode:data.retention_mode};
    for(const key of ['retention_days','retention_free_gb'])if(key in data)policy[key]=Number(data[key]);
    if(data.root)policy.root=data.root;
    if(!$('#globalLimit').hidden)policy.retention_limit=readLimit($('#globalLimit'));
    if($('#cameraBudgets')&&!$('#cameraBudgets').hidden){
      policy.camera_limits={};
      for(const el of $$('#cameraBudgets .budgetField')){
        const cap=readLimit(el);
        if(cap)policy.camera_limits[el.dataset.limit]=cap;
      }
    }
    return policy;
  }
  function preview() {
    const mode=form.retention_mode.value,capMode=['combined','capacity'].includes(mode);
    for(const [id,visible] of Object.entries({days:['days','combined'].includes(mode),free:mode==='free'||capMode,globalLimit:capMode,cameraBudgets:mode!=='never'})){
      const el=$('#'+id);
      if(!el)continue;
      el.hidden=!visible;
      for(const input of $$('input,select',el))input.disabled=!visible;
    }
    form.retention_free_gb.min=capMode?0:1;
    let percent=false;
    for(const field of $$('.budgetField',form)){
      const input=$('input',field),unit=$('select',field).value;
      if(input.disabled)continue;
      const relative=unit==='%';
      percent=percent||relative;
      input.min=relative?'0.01':1e6/storageUnits[unit];
      input.max=relative?100:1e18/storageUnits[unit];
    }
    $('#percentHint').hidden=!percent;
    const policy=readPolicy(),vol=state.storage;
    const reserve=(policy.retention_free_gb||0)*GiB;
    const pool=Math.max(0,Math.min(vol.total,vol.free+vol.recordings)-reserve);
    const cap=budgetValue(policy.retention_limit,pool);
    let available=Math.min(pool,cap??pool);
    let days=vol.per_day?Math.min(policy.retention_days??Infinity,available/vol.per_day):null;
    for(const row of vol.per_camera||[]){
      if(days!=null&&row.per_day&&policy.camera_limits?.[row.id])
        days=Math.min(days,budgetValue(policy.camera_limits[row.id],pool)/row.per_day);
    }
    const warn=capMode&&cap!=null&&vol.recordings>available;
    const box=$('#budgetPreview');
    box.hidden=mode==='never'||!vol.total;
    box.classList.toggle('overBudget',warn);
    box.innerHTML=`<span>${t('Estimated history','Historial estimado')}</span><b>${budgetDays(days)}</b>
      <small>${budgetBytes(available)} ${t('usable for video','disponibles para video')}</small>
      ${warn?`<small>${t('Existing recordings exceed this budget. Saving can remove footage.','Las grabaciones actuales superan este límite. Guardar puede eliminar video.')}</small>`:''}`;
    $('#retentionHint').textContent=mode==='never'?t('Automatic cleanup and camera limits are off. A full volume will stop recording.','La limpieza automática y los límites están desactivados. Un disco lleno detendrá la grabación.'):
      t('The oldest eligible clips are removed first. Active and protected recordings can exceed the limit.','Se eliminan primero los clips aptos más antiguos. Las grabaciones activas y protegidas pueden superar el límite.');
  }
  form.oninput=form.onchange=preview;
  for(const btn of $$('.budgetExamples button'))btn.onclick=()=>{
    $('#globalLimit input').value=btn.dataset.cap;
    $('#globalLimit select').value=btn.dataset.unit;
    preview();
  };
  form.addEventListener('invalid',e=>{const group=e.target.closest('details');if(group)group.open=true;},true);
  form.onsubmit=async e=>{
    e.preventDefault();
    const data=readPolicy();
    if(!demo && !confirm(t('Apply this policy? Cleanup may permanently delete old recordings.','¿Aplicar la política? La limpieza puede borrar grabaciones antiguas permanentemente.')))return;
    const save=$('.primary',form);
    save.disabled=true;
    try {
      if(demo)Object.assign(s,data);
      else await api('settings',data,'PATCH');
      toast(saved());await refresh(true);
    }catch(err){toast(err.message);}
    finally{save.disabled=false;}
  };
  storageStats();
  preview();
}
function storageStats() {
  if(!$('#usage'))return;
  const s=state.storage,cfg=state.settings;
  if(demo){
    s.status='ok';
    s.reserve_bytes=['days','never'].includes(cfg.retention_mode)?0:cfg.retention_free_gb*GiB;
    s.pool=Math.max(0,s.free+s.recordings-s.reserve_bytes);
    s.limit_bytes=['combined','capacity'].includes(cfg.retention_mode)?budgetValue(cfg.retention_limit,s.pool):null;
    s.days=Math.min((s.limit_bytes??s.pool)/s.per_day,['days','combined'].includes(cfg.retention_mode)?cfg.retention_days:Infinity);
    s.newest_ms=now()-60000;
    s.per_camera=cams().map(c=>({id:c.id,recordings:s.recordings/cams().length,per_day:s.per_day/cams().length,
      bitrate:8*s.per_day/(86400*cams().length),limit_bytes:budgetValue(cfg.camera_limits?.[c.id],s.pool)}));
  }
  const labels={
    ok:t('Available','Disponible'),unverified:t('Checking volume','Verificando volumen'),
    offline:t('Storage unavailable','Almacenamiento no disponible'),read_only:t('Read-only volume','Volumen de solo lectura'),
    full:t('Volume full','Volumen lleno'),low:t('Check free space','Revisa el espacio libre'),
    blocked:t('Cleanup limited','Limpieza limitada'),stale:t('Check storage service','Revisa el servicio de almacenamiento')
  };
  const status=s.status||'unverified';
  $('#volumeState').innerHTML=dot(status==='ok'?'green':status==='unverified'?'':'red')+esc(labels[status]);
  const when=ms=>ms&&ms<8640000000000000?recorderLabel(ms)+' · '+timeOf(ms):'—';
  const pct=(n,limit)=>limit?Math.min(100,100*n/limit):0;
  const stats=(label,value)=>`<div><span>${label}</span><strong>${value}</strong></div>`;
  const next=s.cleanup_ms<=now()?t('Due now','Pendiente'):when(s.cleanup_ms);
  const tone=(key)=>`<i class="dot ${key}"></i>`;
  const budget=s.limit_bytes;
  const cap=budget==null?t('No size limit','Sin límite de tamaño'):budgetBytes(budget);
  $('#usage').innerHTML=`<div class="row spread"><h2>${t('Volume usage','Uso del volumen')}</h2><span class="diskPath">${esc(s.root)}</span></div>
    <div class="volumeFigures"><b>${s.total?budgetBytes(s.free):'—'}</b> ${t('free of','libres de')} ${s.total?budgetBytes(s.total):'—'}</div>
    <div class="volumeMeter" aria-hidden="true"><i class="videoPart" style="width:${pct(s.recordings,s.total)}%"></i>
      <i class="otherPart" style="width:${pct(s.other,s.total)}%"></i><i class="reservePart" style="width:${pct(Math.min(s.free,s.reserve_bytes),s.total)}%"></i></div>
    <div class="usageKey">
      ${stats(tone('videoPart')+t('Recordings','Grabaciones'),budgetBytes(s.recordings))}
      ${stats(tone('otherPart')+t('Other files','Otros archivos'),budgetBytes(s.other))}
      ${stats(tone('reservePart')+t('Reserve','Reserva'),s.reserve_bytes?bytes(s.reserve_bytes):'—')}
    </div>
    <div class="volumeDetails">
      ${stats(t('Recording limit','Límite de grabaciones'),cap)}
      ${stats(t('Estimated history','Historial estimado'),budgetDays(s.days))}
      ${stats(t('Daily estimate','Estimado diario'),s.per_day?budgetBytes(s.per_day):'—')}
      ${stats(t('Next cleanup estimate','Próxima limpieza estimada'),s.cleanup_ms?next:'—')}
      ${stats(t('Oldest recording','Primera grabación'),when(s.oldest_ms))}
      ${stats(t('Latest recording','Última grabación'),when(s.newest_ms))}
    </div>
    ${budget!=null?`<div class="budgetProgress"><span class="meter"><i style="width:${pct(s.recordings,budget)}%"></i></span><small>${budget?storageNumber(100*s.recordings/budget)+'%':t('No space','Sin espacio')}</small></div>`:''}
    ${s.forecast_partial?`<p>${t('Waiting for recorded segments from some cameras. Estimates are partial.','Faltan segmentos de algunas cámaras. El estimado es parcial.')}</p>`:''}
    ${status==='blocked'?`<p>${t('A target remains unmet. Check protected clips, recent video and available space.','Queda un límite pendiente. Revisa clips protegidos, video reciente y espacio disponible.')}</p>`:''}
    ${demo?`<p>${t('Simulated usage. No storage is connected.','Uso simulado. No hay almacenamiento conectado.')}</p>`:''}`;
  const rows=s.per_camera||[];
  const usage=$('#usageByCamera');
  usage.hidden=!rows.length;
  usage.innerHTML=`<h2>${t('Camera usage','Consumo por cámara')}</h2>
    ${rows.map(row=>{
      const c=cam(row.id);
      return `<div class="diskCamera">
        <div><b>${c?camName(c):esc(row.id)+' · '+t('Removed','Eliminada')}</b>
          <small>${row.bitrate?storageNumber(row.bitrate/1e6,2)+' Mbps':'—'} · ${row.per_day?budgetBytes(row.per_day)+t('/day','/día'):'—'}</small></div>
        <div><b>${budgetBytes(row.recordings)}</b><small>${row.limit_bytes!=null?t('Limit ','Límite ')+budgetBytes(row.limit_bytes):t('Shared','Compartido')}</small></div>
        <div class="meter"><i style="width:${pct(row.recordings,row.limit_bytes??s.recordings)}%"></i></div></div>`;
    }).join('')}
    <small>${t('Forecasts use recorded bytes and video duration over the last 24 hours.','Los estimados usan bytes grabados y duración del video de las últimas 24 horas.')}</small>`;
}
