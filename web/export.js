'use strict';

// A camera inventory is deliberately separate from a configuration backup.
// Allowlist the displayed fields, excluding network addresses, paths and logins.
function exportInventory() {
  const rows=[['Name','Source','Main width','Main height','Video codec','Main fps','Secondary width','Secondary height','Recording enabled','Motion enabled']];
  for(const c of cams()){
    const main=c.streams?.main||c,sub=c.streams?.sub;
    rows.push([c.name||samples()[c.sample],demo?'Demo':(c.streams?.source||'rtsp').toUpperCase(),
      main.width,main.height,main.video_codec,main.fps,sub?.width,sub?.height,!!c.recording_enabled,!!c.motion?.enabled]);
  }
  const cell=value=>{
    let text=String(value??'').replace(/[\r\n\t]/g,' ');
    if(/^\s*[=+\-@]/.test(text))text="'"+text;
    return '"'+text.replaceAll('"','""')+'"';
  };
  const csv=rows.map(row=>row.map(cell).join(',')).join('\r\n')+'\r\n';
  const a=document.createElement('a');
  a.href=URL.createObjectURL(new Blob(['\ufeff',csv],{type:'text/csv;charset=utf-8'}));
  a.download='VeoVeo-'+(demo?'demo-':'')+'cameras-'+dateOf(now())+'.csv';
  document.body.append(a);
  a.click();a.remove();
  setTimeout(()=>URL.revokeObjectURL(a.href),60000);
}

function exportDialog(id) {
  const first=cam(id)||cam(ui.camFilter)||primary();
  if(!first)return;
  const title=t('Export clip','Exportar clip');
  if(demo){
    popup(title,`<div class="form"><p>${t('The offline demo contains still images. The recorder exports up to 15 minutes of continuous video as an MP4.','La demo contiene fotos. El grabador exporta hasta 15 minutos de video continuo en MP4.')}</p>
      ${pill('snapshot:'+first.id,t('Save sample image','Guardar imagen de muestra'),'camera','btn primary')}</div>`);
    return;
  }
  popup(title,`<form class="form" id="exportClip">
    <label>${t('Camera','Cámara')}${cameraSelect('exportCam',first.id,false)}</label>
    <label>${t('Start time','Inicio')}<input type="datetime-local" name="start" step="1" required></label>
    <label>${t('Duration','Duración')}<select name="duration">${optionsHtml([
      ['10','10 s'],['30','30 s'],['60','1 min'],['300','5 min'],['600','10 min'],['900','15 min']
    ],'30')}</select></label>
    <output id="exportWhen"></output><p>${t('Recorder time','Hora del grabador')} · ${esc(recorderZone())}<br>${t('The clip ends at the first recording gap or the latest saved frame.','El clip termina en la primera interrupción o en el último cuadro guardado.')}</p>
    <div id="exportStatus" class="result" role="status"></div>
    <div class="actions">${pill('close',t('Close','Cerrar'))}
      <button class="btn primary" id="prepareClip">${icon('film',16)}${t('Prepare MP4','Preparar MP4')}</button>
      <a hidden download class="btn primary" id="downloadClip">${icon('download',16)}${t('Download MP4','Descargar MP4')}</a>
    </div></form>`);
  const form=$('#exportClip'),status=$('#exportStatus'),prepare=$('#prepareClip'),download=$('#downloadClip');
  const {start,duration,exportCam}=form.elements;
  let manual=false,preferred;
  function defaultTime(){
    const camera=cam(exportCam.value);
    const end=Math.min(now(),camera?.last_recording_ms||now());
    const when=ui.seek??(end-Number(duration.value)*1000);
    preferred=when;
    start.value=recorderStamp(when);
    updateLocalTime();
  }
  function updateLocalTime(){
    const ts=recorderTime(start.value,preferred);
    $('#exportWhen').textContent=Number.isFinite(ts)?dayLabel(ts)+' · '+timeOf(ts,true):'';
  }
  function reset(){
    updateLocalTime();
    status.textContent='';
    status.className='result';
    prepare.hidden=false;download.hidden=true;
    download.removeAttribute('href');
  }
  defaultTime();
  form.oninput=reset;
  start.oninput=()=>{manual=true;};
  exportCam.onchange=duration.onchange=()=>{if(!manual)defaultTime();reset();};
  form.onsubmit=async event=>{
    event.preventDefault();
    if(prepare.disabled||prepare.hidden)return;
    const from=recorderTime(start.value,preferred),to=from+1000*Number(duration.value);
    const cid=exportCam.value;
    if(!Number.isFinite(from)){
      status.className='result error';
      status.textContent=t('That time does not exist in the recorder’s time zone. Choose another time.','Esa hora no existe en la zona del grabador. Elige otra hora.');
      return;
    }
    reset();
    const controls=[prepare,start,duration,exportCam];
    controls.forEach(el=>el.disabled=true);
    status.textContent=t('Checking saved video…','Comprobando el video guardado…');
    try{
      const timeline=await api('timeline?'+new URLSearchParams({cam:cid,start:from,end:to}));
      if(!form.isConnected||!modal.open)return;
      const segment=timeline.segments.find(([a,b])=>a<to&&b>from);
      if(!segment)throw Error('empty');
      const a=Math.max(from,segment[0]),b=Math.min(to,segment[1]);
      if(b-a<1000)throw Error('empty');
      const href=clip(cid,a,b-a,true);
      const response=await fetch(href,{method:'HEAD',cache:'no-store'});
      if(!response.ok||!response.headers.get('Content-Type')?.includes('video/mp4'))throw Error('prepare');
      const size=Number(response.headers.get('Content-Length'));
      status.textContent=timeOf(a,true)+' – '+timeOf(b,true)+(size?' · '+bytes(size):'')+
        (a!==from||b!==to?t(' · Partial recording',' · Grabación parcial'):'');
      download.href=href;
      prepare.hidden=true;download.hidden=false;
    }catch(error){
      status.className='result error';
      status.textContent=error.message==='empty'
        ?t('No saved video in this interval. Try an earlier time or wait for the next segment.','Sin video guardado en ese intervalo. Prueba una hora anterior o espera el próximo segmento.')
        :t('Could not prepare the clip. Try a shorter duration.','No se pudo preparar el clip. Prueba una duración menor.');
    }finally{
      controls.forEach(el=>el.disabled=false);
    }
  };
}
