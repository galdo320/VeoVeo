'use strict';
function cameraStatus(c) {
  if(c.enabled===false)return t('Disabled','Desactivada');
  if(c.recording)return t('Recording','Grabando');
  if(c.worker_state==='blocked'||state.storage?.available===false&&c.recording_enabled)return t('Storage unavailable','Almacenamiento no disponible');
  if(c.status==='starting'||c.worker_state==='starting'&&c.status==='online')return t('Connecting','Conectando');
  if(c.status==='offline')return t('Offline','Sin conexión');
  if(c.status==='reconnecting'||c.worker_state==='reconnecting')return t('Reconnecting','Reconectando');
  if(c.recording_enabled)return t('Recording interrupted','Grabación interrumpida');
  return t('Online','En línea');
}
// Recording and network availability are different states. Use the same
// indicator in Quick view, Cameras, the live tile and diagnostics.
function cameraStatusDot(c) {
  if(c.enabled===false)return dot('off');
  if(c.recording)return dot('red');
  if(c.recording_enabled||c.status!=='online'||['starting','reconnecting','blocked'].includes(c.worker_state))
    return dot('attention');
  return dot('green');
}
function alarmLabel(kind) {
  return ({
    offline:t('Camera offline','Cámara sin conexión'),
    recording:t('Recording interrupted','Grabación interrumpida'),
    repeated:t('Repeated reconnects','Reconexiones repetidas'),
    storage:t('Check storage','Revisar almacenamiento')
  })[kind]||'';
}
function refreshMonitor() {
  const banner=$('#alarms'), alerts=state.alerts||[];
  if(banner){
    banner.hidden=!alerts.length;
    const top=alerts[0];
    if(top){
      const label=alarmLabel(top.kind)+(top.cam?' · '+top.name:'')+' · '+timeOf(top.since_ms,true);
      banner.innerHTML=icon('activity',16)+'<span>'+esc(label)+(alerts.length>1?' +'+(alerts.length-1):'')+'</span>'+icon('chevron-right',15);
    }
  }
  const panel=$('#diagnostics');
  if(panel&&modal.open)drawDiagnostics(panel);
}
function showAlarms(){
  popup(t('Recorder alerts','Alertas del grabador'),'<div class="form">'+(state.alerts||[]).map(a=>
    '<button class="btn" data-do="'+(a.cam?'diagnose:'+esc(a.cam):'nav:storage')+'">'+
    esc(alarmLabel(a.kind)+(a.cam?' · '+a.name:'')+' · '+timeOf(a.since_ms,true))+'</button>').join('')+
    pill('preferences',t('Alert settings','Ajustes de alertas'),'settings')+'</div>');
}
function timeFormatPicker(){
  return `<label>${t('Time format','Formato de hora')}<select name="time_format">${optionsHtml([['12','12 h · 2:30 PM'],['24','24 h · 14:30']],timeFormat())}</select></label>`;
}
function openPreferences(){
  const s=state.settings;
  const toggle=(id,text)=>'<label class="row spread">'+text+'<input type="checkbox" name="'+id+'" '+(s[id]?'checked':'')+'></label>';
  const zones=new Set([s.host_zone,s.display_zone,'UTC','America/Puerto_Rico',...(Intl.supportedValuesOf?.('timeZone')||[])]);
  popup(t('Clock and alerts','Reloj y alertas'),`<form id="preferences" class="form">
    <div class="recorderClock row spread"><span>${icon('clock-3',18)}${esc(recorderZone())}</span><time>${timeOf(now(),true)}</time></div>
    ${timeFormatPicker()}
    <label>${t('Time zone','Zona horaria')}<select name="display_zone">${optionsHtml([['',t('Same as recorder','La del grabador')+(s.host_zone?' · '+esc(s.host_zone):'')],...[...zones].filter(Boolean).sort().map(z=>[z,esc(z.replaceAll('_',' '))])],s.display_zone||'')}</select></label>
    <p>${t('Applies to all viewers. Recording timestamps stay unchanged.','Se aplica a todos los usuarios. Las marcas de grabación se conservan.')}</p>
    ${toggle('allow_fallback',t('Try another stream if manual quality fails','Probar otro flujo si falla la calidad manual'))}
    <fieldset><legend>${t('Recorder alerts','Alertas del grabador')}</legend>
    ${['recording','offline','repeated','storage'].map(k=>toggle('alert_'+k,alarmLabel(k))).join('')}
    <label>${t('Alert after (seconds)','Alertar después de (segundos)')}<input name="alert_delay" type="number" required min="5" max="3600" value="${s.alert_delay||30}"></label></fieldset>
    <p>${t('Alerts appear here and in the system log. Three reconnects within 10 minutes trigger the repeated reconnects alert.','Las alertas aparecen aquí y en el registro. Tres reconexiones en 10 minutos activan el aviso de reconexiones repetidas.')}</p>
    <div class="actions">${pill('settings',t('Back','Atrás'))}<button class="btn primary">${t('Save changes','Guardar cambios')}</button></div>
  </form>`);
  $('#preferences').onsubmit=async e=>{
    e.preventDefault();
    const form=e.target, data=Object.fromEntries(new FormData(form));
    for(const input of $$('input[type=checkbox]',form))data[input.name]=input.checked;
    data.alert_delay=Number(data.alert_delay);
    try{
      state.settings=await api('settings',data,'PATCH');
      modal.close();
      if(ui.page==='live'&&$('#timeline')){timelineControls();paintTracks();}
      await refresh(ui.page!=='live');
      toast(saved());
    }catch(err){toast(err.message);}
  };
}
function rtcAdvice(ice){
  if(ice?.code==='publisher_unavailable')return t('Check the main stream and try WebRTC via the recorder when its live preview is ready.',
    'Comprueba el flujo principal y prueba WebRTC con el grabador cuando esté lista la vista previa.');
  if(ice?.code==='media_unavailable')return t('Verify the main H.264 stream and camera audio under Change streams, then retry WebRTC.',
    'Verifica el flujo H.264 principal y el audio de la cámara en Cambiar flujos y vuelve a intentar WebRTC.');
  if(ice?.code==='signaling_failed')return t('Check that the recorder can reach its WebRTC bridge, then retry WebRTC.',
    'Comprueba la conexión del grabador con su puente WebRTC y vuelve a intentar WebRTC.');
  if(ice?.tailnet){
    if(ice.selected||['connected','completed'].includes(ice.state))
      return t('WebRTC connected over Tailscale. Retry with one camera or a lower live quality. Recording quality stays the same.',
        'WebRTC se conectó por Tailscale. Prueba con una sola cámara o baja la calidad en vivo. La calidad de grabación se mantiene.');
    return t('Check that Tailscale is connected and your tailnet allows UDP 8189 to the VeoVeo device. Then retry WebRTC.',
      'Comprueba que Tailscale esté conectado y que tu red de Tailscale permita UDP 8189 hacia el dispositivo VeoVeo. Luego reintenta WebRTC.');
  }
  if(ice?.remote!=null&&!ice.selected&&!['connected','completed'].includes(ice.state)){
    if(!ice.remote)return t('The bridge offered no network path. Check its LAN address in the recorder settings.',
      'El puente no ofreció una ruta de red. Verifica su dirección local en la configuración del grabador.');
    if(ice.requests>0&&ice.responses===0)return t('No ICE replies. Check that this device is on the recorder’s LAN and that UDP 8189 is allowed there.',
      'No hubo respuesta ICE. Comprueba que el dispositivo esté en la red local del grabador y que se permita UDP 8189 allí.');
    if(ice.responses>0)return t('The bridge replied but no path was selected. Retry WebRTC in another browser on the same LAN.',
      'El puente respondió pero no se seleccionó una ruta. Prueba WebRTC en otro navegador de la misma red local.');
    if(ice.local===0)return t('No local candidate reported. Check this browser’s local network access, then retry WebRTC.',
      'El navegador no informó candidatos locales. Verifica su acceso a la red local y vuelve a intentar WebRTC.');
  }
  return t('Check the local WebRTC bridge, UDP 8189 and the H.264 profile if you need lower latency.',
    'Si necesitas menor demora, verifica el puente WebRTC local, UDP 8189 y el perfil H.264.');
}
function rtcRows(ice,row,previous=false){
  if(!ice)return '';
  const source=ice.source==='recorder'?t('Recorder relay','Retransmisión del grabador'):
    ice.source==='tap'?t('Shared live feed','Señal en vivo compartida'):
    ice.source==='camera'?t('Direct camera','Cámara directa'):'';
  const counts=(...values)=>values.map(v=>v??'—').join(' / ');
  const v=ice.video;
  return '<h3>'+(previous?t('WebRTC · Last failure','WebRTC · Último fallo'):t('WebRTC · Current','WebRTC · Actual'))+'</h3>'+
    (ice.tailnet?row(t('Private network','Red privada'),'Tailscale'):'')+
    (source?row(t('Source','Origen'),source):'')+
    (ice.code?row(t('Bridge error','Error del puente'),ice.code):'')+
    (v?row(t('Video packets · received / lost','Paquetes de video · recibidos / perdidos'),counts(v.packetsReceived,v.packetsLost))+
      row(t('Frames · received / decoded / dropped','Cuadros · recibidos / decodificados / descartados'),counts(v.framesReceived,v.framesDecoded,v.framesDropped))+
      row(t('Decoded fps / keyframes','FPS decodificados / cuadros clave'),counts(v.fps,v.keyFramesDecoded))+
      row(t('Requests · NACK / PLI','Solicitudes · NACK / PLI'),counts(v.nackCount,v.pliCount))+
      row(t('Freezes / RTP jitter','Congelaciones / variación RTP'),counts(v.freezeCount,v.jitterMs==null?null:v.jitterMs+' ms')):'')+
    row(t('ICE state · Gathering','Estado ICE · Recopilación'),[ice.state||'—',ice.gathering||'—'].join(' · '))+
    row(t('Candidates · Local / remote','Candidatos · Locales / remotos'),counts(ice.local,ice.remote))+
    row(t('ICE pairs · Selected','Pares ICE · Seleccionado'),(ice.pairs??'—')+' · '+
      (ice.selected==null?'—':ice.selected?t('Yes','Sí'):'No'))+
    row(t('ICE requests / replies','Solicitudes / respuestas ICE'),counts(ice.requests,ice.responses));
}
// Use current camera and player signals. A historical error alone never
// changes the recorder's status or triggers a recording restart.
function cameraAdvice(c,p,failure,audioTrack){
  const notes=[], h=c.diagnostics||{}, storage=state.storage||{};
  const age=ms=>ms?Math.max(0,(now()-ms)/1000):null;
  const warn=(title,detail,kind='warn')=>notes.push({title,detail,kind});
  const active=p?.ready&&!p.error;
  const fresh=p?.frameAt!=null&&performance.now()-p.frameAt<4500;
  const lastFailure=failure&&age(failure.stamp)<120;
  const offline=['offline','reconnecting'].includes(c.status);
  if(!c.enabled){
    warn(t('Camera disabled','Cámara desactivada'),t('Open Camera settings and enable this camera.','Abre Ajustes de cámara y activa esta cámara.'));
  }else if(offline){
    warn(t('Connection interrupted','Conexión interrumpida'),
      t('Check power and the network cable or Wi-Fi. If the address or login changed, open Change streams.',
        'Revisa la corriente y el cable de red o wifi. Si cambió la dirección o el acceso, abre Cambiar flujos.'));
  }else if(c.status==='starting'&&!active){
    warn(t('Connecting to the camera','Conectando con la cámara'),
      t('Waiting for the first video frame.','Esperando el primer cuadro de video.'),'info');
  }
  if(c.recording_enabled&&c.enabled){
    if(!storage.available||c.worker_state==='blocked'||['blocked','stale'].includes(storage.status)){
      warn(t('Recording storage unavailable','Almacenamiento no disponible'),
        t('Open Storage and verify the recording volume is mounted, writable and has free space.',
          'En Almacenamiento, verifica que el volumen esté montado y tenga espacio y permiso de escritura.'));
    }else if(!offline&&c.status!=='starting'&&!c.recording){
      warn(t('Recording interrupted','Grabación interrumpida'),
        t('Check the recording folder and free space in Storage. If they are available, check the main stream in Cameras.',
          'Revisa la carpeta y el espacio en Almacenamiento. Si están disponibles, verifica el flujo principal en Cámaras.'));
    }else if(c.recording&&age(c.last_recording_ms)>Math.max(40,(state.settings.segment_seconds||60)*2.5)
      &&age(h.started_ms)>Math.max(40,(state.settings.segment_seconds||60)*2.5)){
      warn(t('New recordings are delayed','Nuevas grabaciones atrasadas'),
        t('Check free space and the system log, then play the last two minutes to confirm the latest file.',
          'Revisa el espacio y el registro del sistema. Reproduce los dos minutos más recientes para comprobar el último archivo.'));
    }
  }else if(c.enabled){
    warn(t('Live view only','Solo vista en vivo'),t('Enable recording in Camera settings to keep new footage.',
      'Activa la grabación en Ajustes de cámara si quieres conservar video nuevo.'),'info');
  }
  if(!offline&&p&&(p.error||(!document.hidden&&p.ready&&p.frameAt&&!fresh&&performance.now()-p.frameAt>9500))){
    warn(t('Viewer stalled','Visor detenido'),(c.recording?t('Recording continues. ','La grabación sigue. '):'')+
      t('Retry the player or choose a lighter live stream. This leaves recording quality unchanged.',
        'Reintenta o elige un flujo más ligero en el visor. La calidad de grabación se mantiene.'));
  }else if(active&&fresh&&lastFailure){
    const rtc=failure.engine==='WebRTC';
    warn(rtc?t('Playing on HLS','Reproduciendo por HLS'):t('Playback recovered','Reproducción recuperada'),
      rtc?rtcAdvice(failure.ice):
      t('The player recovered automatically. If this repeats, try another live quality or check the connection.',
        'El visor se recuperó automáticamente. Si vuelve a ocurrir, prueba otra calidad o revisa la conexión.'),'info');
  }
  if(c.enabled&&!offline){
    if(!c.audio)warn(t('Camera audio is off','Audio desactivado'),
      t('To include sound, enable audio in Camera settings. This also affects new recordings.',
        'Para incluir sonido, activa el audio en Ajustes de cámara. Esto también afecta las nuevas grabaciones.'),'info');
    else if(c.recording&&h.valid&&h.rtp_monitor&&h.rtp_audio?.packets>0&&h.rtp_video?.packets>0&&
      Number.isSafeInteger(h.rtp_audio_idle_ms)&&h.rtp_audio_idle_ms>=12000)
      warn(t('Audio stopped reaching the recorder','Dejó de llegar audio al grabador'),
        t('Video is still recording. Check the latest recording with sound and the audio setting on the camera.',
          'El video se sigue grabando. Escucha la grabación más reciente y revisa el audio en la cámara.'));
    else if(p&&p.quality!=='main')warn(t('Secondary stream','Flujo secundario'),
      t('Choose Main in the quality menu for camera audio.','Elige Principal en el menú de calidad para escuchar la cámara.'),'info');
    else if(active&&p.media.querySelector('.audioResume'))warn(t('Sound needs a tap','Toca para activar el sonido'),
      t('Close this panel and tap Restore sound on the video.','Cierra este panel y toca Recuperar audio sobre el video.'),'info');
    else if(active&&p.audioProblem)warn(t('Waiting for sound','Esperando sonido'),
      t('The picture stays on while the viewer retries the audio.',
        'La imagen sigue visible mientras el visor intenta recuperar el sonido.'));
    else if(active&&!audioTrack&&!c.audio_codec)warn(t('No audio track detected','No se detectó audio'),
      t('Check the camera microphone, enable audio on its main stream and verify it under Change streams.',
        'Revisa el micrófono, activa el audio del flujo principal y compruébalo en Cambiar flujos.'));
    else if(active&&p.video.muted&&audioTrack)warn(t('Player muted','Visor silenciado'),
      t('Tap the speaker on this camera to listen.','Toca el altavoz de esta cámara para escuchar.'),'info');
  }
  if(!notes.length&&active&&fresh&&c.recording)warn(t('Live video and recording active','Video en vivo y grabación activos'),
    t('Recent video frames are reaching this viewer.','El visor está recibiendo video reciente.'),'ok');
  return notes;
}
function adviceMarkup(notes){
  if(!notes.length)return '';
  return '<div class="advice">'+notes.map(n=>'<div class="adviceItem '+n.kind+'">'+
    icon(n.kind==='ok'?'circle-check':n.kind==='warn'?'activity':'info',17)+
    '<div><b>'+esc(n.title)+'</b><p>'+esc(n.detail)+'</p></div></div>').join('')+'</div>';
}

function recordingReport(result) {
  const sample=result.sample;
  const stamp=ms=>ms?recorderLabel(ms,{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',second:'2-digit'}):'—';
  const row=(label,value)=>'<div class="diagLine"><span>'+esc(label)+'</span><strong>'+esc(String(value))+'</strong></div>';
  const summary=g=>g.count?g.count+' · '+(g.total_ms/1000).toFixed(1)+' s':'0';
  const rows=[row(t('Indexed files · past 24 h','Archivos indexados · últimas 24 h'),result.segments),
    row(t('First file in period','Primer archivo del periodo'),stamp(result.start_ms)),
    row(t('Indexed through','El índice llega hasta'),stamp(result.end_ms)),
    row(t('Gaps between files ≥ 3 s','Huecos entre archivos ≥ 3 s'),summary(result.gaps)),
    row(t('Recorder interruptions','Interrupciones del grabador'),summary(result.recorder_gaps))];
  if(result.corrected_files>0)
    rows.push(row(t('Files with corrected playback times','Archivos con tiempos de reproducción corregidos'),result.corrected_files));
  if(result.gaps.count){
    const duration=ms=>(ms/1000).toFixed(1)+' s';
    rows.push(row(t('Last gap','Último hueco'),stamp(result.gaps.last_start_ms)+
      (Number.isFinite(result.gaps.last_duration_ms)?' · '+duration(result.gaps.last_duration_ms):'')));
    if(Number.isFinite(result.overlap_before_last_gap_ms))
      rows.push(row(t('Overlap of the previous two files','Solapamiento de los dos archivos anteriores'),
        duration(result.overlap_before_last_gap_ms)));
    if(Number.isFinite(result.overlap_after_last_gap_ms))
      rows.push(row(t('Overlap of the next two files','Solapamiento de los dos archivos siguientes'),
        duration(result.overlap_after_last_gap_ms)));
  }
  if(result.ahead_ms>5000)rows.push(row(t('Time ahead of recorder clock','Adelanto sobre el reloj del grabador'),(result.ahead_ms/1000).toFixed(1)+' s'));
  if(sample.status==='ok'){
    rows.push(row(t('Latest file · sample','Último archivo · muestra'),sample.width+' × '+sample.height+' · '+String(sample.video_codec).toUpperCase()),
      row(t('Decoded frames','Cuadros decodificados'),sample.video_frames),
      row(t('Audio packets','Paquetes de audio'),sample.audio_codec?String(sample.audio_codec).toUpperCase()+' · '+sample.audio_packets:t('No track','Sin pista')));
  }else{
    const message={
      empty:t('Waiting for the first complete file','Esperando el primer archivo completo'),
      timeout:t('Read timed out. Try again.','La lectura tardó demasiado. Reintenta.'),
      busy:t('Another check is running','Hay otra comprobación en curso'),
      invalid:t('Could not decode video','No se pudo decodificar el video')
    };
    rows.push(row(t('Latest file','Último archivo'),message[sample.status]||t('Could not read file','No se pudo leer el archivo')));
  }
  return '<div class="diagCols"><section>'+rows.slice(0,3).join('')+'</section><section>'+rows.slice(3).join('')+'</section></div>'+
    '<small>'+esc(t('Only the latest closed file is sampled. Gaps are calculated from the index.',
      'Solo se prueba una muestra del último archivo cerrado. Los huecos se calculan con el índice.'))+'</small>';
}

function receptionRows(health,row) {
  if(!health?.rtp_monitor)return '';
  const video=health.rtp_video, audio=health.rtp_audio;
  const count=n=>Number.isSafeInteger(n)&&n>=0;
  const totals=[
    [t('Incomplete final pictures · total','Últimas imágenes incompletas · total'),health.incomplete_tails],
    [t('Video sequences recovered · total','Secuencias de video recuperadas · total'),health.video_resyncs],
    [t('Video clock changes · total','Cambios en el reloj del video · total'),health.video_clock_changes]
  ].filter(([,n])=>count(n)&&n>0).map(([name,n])=>row(name,n)).join('');
  if(!count(video?.packets)||!video.packets)return totals;
  return [
    [t('Video packets received','Paquetes de video recibidos'),video.packets],
    [t('Video packets missing · this connection','Paquetes de video que faltaron · esta conexión'),video.missing],
    [t('Video packets put back in order','Paquetes de video que se pudieron reordenar'),video.reordered],
    [t('Video packets received too late','Paquetes de video que llegaron tarde'),video.late],
    [t('Repeated video packets','Paquetes de video repetidos'),video.duplicates],
    [t('Incomplete keyframes detected','Cuadros clave incompletos detectados'),video.incomplete_idr],
    [t('Audio packets received','Paquetes de audio recibidos'),audio?.packets],
    [t('Missing audio packets · this connection','Paquetes de audio que faltaron · esta conexión'),audio?.missing]
  ].filter(([,value])=>count(value)).map(([name,value])=>row(name,value)).join('')+totals;
}

function inputReport(result){
  const messages={
    busy:t('A comparison is active or just finished. Try again shortly.','Hay una comparación activa o reciente. Inténtalo en un momento.'),
    stopped:t('Recorder needs priority. Wait for stable recording.','El grabador tiene prioridad. Espera a que se estabilice.'),
    unaligned:t('The samples could not be aligned. Try again.','No se pudieron alinear las muestras. Reintenta.'),
    equal:t('The overlapping video samples match.','Las muestras de video coinciden en el tramo común.'),
    different:t('The overlapping video samples differ.','Las muestras de video difieren en el tramo común.')
  };
  const title=messages[result.status]||t('Comparison unavailable. Use the local admin panel with an active H.264 recorder.',
    'Comparación no disponible. Usa el panel local de administración con una grabación H.264 activa.');
  if(!Number.isInteger(result.matches))return esc(title);
  const row=(label,value)=>'<div class="diagLine"><span>'+esc(label)+'</span><strong>'+esc(String(value))+'</strong></div>';
  const extra=Number.isInteger(result.video_rtp_missing);
  const detail=extra?
    row(t('Missing RTP · video probe','RTP faltantes · prueba de video'),result.video_rtp_missing)+
    row(t('Shorter IDR slices · probe','Partes IDR más cortas · prueba'),result.camera_shorter)+
    row(t('Shorter IDR slices · recorder','Partes IDR más cortas · grabador'),result.recorder_shorter)+
    row(t('Of these, matching both ends','De ellas, con ambos extremos iguales'),result.same_ends)+
    row(t('Inconclusive IDR intervals','Intervalos IDR sin conclusión'),result.unpaired):'';
  return '<b>'+esc(title)+'</b><div class="diagCols"><section>'+
    row(t('Matching H.264 slices','Partes H.264 idénticas'),result.matches)+
    row(t('Matching IDR slices','Partes IDR idénticas'),result.idrs)+
    row(t('Missing input RTP · recorder','RTP faltantes · grabador'),result.rtp_missing)+'</section><section>'+
    row(t('Only in camera sample','Solo en muestra de cámara'),result.camera_only)+
    row(t('Only in recorder sample','Solo en muestra del grabador'),result.recorder_only)+
    row(t('Test duration','Duración de la prueba'),result.seconds+' s')+'</section></div>'+detail+'<small>'+
    (extra?esc(t('The probe requests video only. The recorder also counts audio gaps. Shorter slices share a start. Matching ends suggest missing data in the middle. ',
      'La prueba solicita solo video. El grabador también cuenta saltos de audio. Las partes más cortas comparten el inicio. Si coincide el final, podrían faltar datos en el medio. ')):'')+
    esc(t('Two independent connections to the same camera. Matching data can still contain damaged video.',
      'Dos conexiones distintas a la misma cámara. Ambas pueden recibir el mismo video dañado.'))+'</small>';
}

function openDiagnostics(id) {
  popup(t('Diagnostics','Diagnóstico'),'<div class="form">'+cameraSelect('diagnosticCam',id,false)+
    '<details id="wallMetrics" hidden><summary>'+t('All live cameras','Todas las cámaras en vivo')+
    '</summary><div id="liveReport"></div><small>'+t('Buffer times only cover this viewer. They exclude the camera and recorder.',
      'La espera mide solo este visor. No incluye la cámara ni el grabador.')+'</small></details>'+
    '<button type="button" class="btn" hidden id="retryRTC">'+icon('refresh-cw')+
    t('Retry WebRTC','Reintentar WebRTC')+'</button>'+
    '<button type="button" class="btn" hidden id="retryRecorderRTC">'+icon('refresh-cw')+
    t('Try WebRTC via recorder','Probar WebRTC con el grabador')+'</button>'+
    (demo?'':'<button type="button" id="checkRecording" class="btn">'+icon('hard-drive')+t('Check recording','Comprobar grabación')+
      '</button><section id="recordReport" aria-live="polite" hidden></section>'+
      '<button type="button" id="compareInput" class="btn">'+icon('activity')+t('Compare RTSP','Comparar RTSP')+'</button>'+
      '<small>'+esc(t('Opens a second camera connection for 60 seconds. Use only if the camera supports another viewer.',
        'Abre otra conexión a la cámara durante 60 segundos. Úsalo si la cámara admite otro visor.'))+'</small>'+
      '<section id="inputReport" aria-live="polite" hidden></section>')+
    '<section id="diagnostics"></section></div>',true);
  const retry=viaRecorder=>{
    const current=players.find(p=>p.c.id===$('#diagnosticCam').value);
    if(!current||current.delivery==='rtc'||!rtcEligible(current))return;
    rtcBackoff.delete(current.c.id);
    modal.close();
    replaceFeed(current,'main',viaRecorder?{passes:{},tries:0,holdUntil:0,recorderOnce:true}:undefined);
  };
  $('#retryRTC').onclick=()=>retry(false);
  $('#retryRecorderRTC').onclick=()=>retry(true);
  const picker=$('#diagnosticCam'),check=$('#checkRecording'),report=$('#recordReport');
  const compare=$('#compareInput'),input=$('#inputReport');
  let request=0,comparison=0;
  if(compare)compare.onclick=async()=>{
    const current=++comparison;
    compare.disabled=true;
    input.hidden=false;
    input.textContent=t('Comparing camera and recorder…','Comparando cámara y grabador…');
    try{
      const result=await api('cameras/'+encodeURIComponent(picker.value)+'/compare',{});
      if(current===comparison&&input.isConnected)input.innerHTML=inputReport(result);
    }catch{
      if(current===comparison&&input.isConnected)input.innerHTML=inputReport({});
    }finally{compare.disabled=false;}
  };
  if(check)check.onclick=async()=>{
    const current=++request;
    check.disabled=true;
    report.hidden=false;
    report.textContent=t('Checking the latest recording…','Comprobando la última grabación…');
    try{
      const result=await api('recording-check?cam='+encodeURIComponent(picker.value));
      if(current===request&&report.isConnected)report.innerHTML=recordingReport(result);
    }catch{
      if(current===request)report.textContent=t('Recording check unavailable. Try again.','No se pudo comprobar la grabación. Reintenta.');
    }finally{if(current===request)check.disabled=false;}
  };
  picker.onchange=()=>{
    request++;
    comparison++;
    if(input){input.hidden=true;input.replaceChildren();}
    if(check){check.disabled=false;report.hidden=true;report.replaceChildren();}
    drawDiagnostics($('#diagnostics'));
  };
  drawDiagnostics($('#diagnostics'));
}
function drawDiagnostics(panel) {
  const c=cam($('#diagnosticCam').value);
  if(!c)return;
  const health=c.diagnostics||{},active=players.find(p=>p.c.id===c.id&&p.base===null);
  const sample=recentFeed.get(c.id),last=active&&(sample?.quality!==active.quality||sample?.delivery!==active.delivery)?null:sample;
  const failure=liveFailures.get(c.id);
  const rtcFailure=rtcFailures.get(c.id);
  $('#retryRTC').hidden=!(active&&active.delivery!=='rtc'&&rtcEligible(active));
  $('#retryRecorderRTC').hidden=$('#retryRTC').hidden||!c.live?.picture||!rtcFailure;
  const delivery=active?.delivery||last?.delivery;
  const playlist=c.playlists?.[delivery||active?.quality||last?.quality];
  const chosen=liveProfiles(c).find(item=>item.id===(active?.quality||last?.quality));
  const unit=(n,suffix)=>n&&isFinite(n)?Number(n).toLocaleString(locale(),{maximumFractionDigits:2})+' '+suffix:'—';
  const age=stamp=>{
    if(!stamp)return '—';
    const sec=Math.max(0,Math.floor((now()-stamp)/1000));
    return sec<60?sec+' s':Math.floor(sec/3600)+'h '+pad(Math.floor(sec/60)%60)+'m '+pad(sec%60)+'s';
  };
  const row=(a,b)=>'<div class="diagLine"><span>'+esc(a)+'</span><strong>'+esc(b)+'</strong></div>';
  const wall=$('#wallMetrics');
  if(wall){
    const tiles=players.filter(p=>p.base===null&&!p.dead);
    wall.hidden=tiles.length<2;
    if(wall.open){
      const stamp=performance.now();
      $('#liveReport').innerHTML=tiles.map(p=>{
        const v=p.video;
        if(!p.ready||p.error||!v?.videoHeight)return row(camName(p.c),t('Connecting…','Conectando…'));
        const stats=[v.videoWidth+' × '+v.videoHeight,p.engine,p.ice?.video?.fps!=null?p.ice.video.fps+' fps':null,
          p.audioCodec,Number.isFinite(p.audioPackets)?p.audioPackets+' '+t('audio packets','paquetes de audio'):null,
          Number.isFinite(p.signalDb)?p.signalDb.toFixed(1)+' dBFS':null,
          p.frameAt!=null?t('Last frame ','Último cuadro ')+Math.max(0,(stamp-p.frameAt)/1000).toFixed(1)+' s':null,
          p.firstMs!=null?t('First frame ','Primer cuadro ')+p.firstMs+' ms':null,
          p.recentBufferMs!=null?t('Buffer ','Espera ')+p.recentBufferMs+' ms':null,
          p.rtcRecoveryMs!=null?t('Recovery ','Recuperación ')+p.rtcRecoveryMs+' ms':null,
          p.recovery?.bufferSwitches?t('Delay corrections ','Ajustes de demora ')+p.recovery.bufferSwitches:null];
        return row(camName(p.c),stats.filter(Boolean).join(' · '));
      }).join('');
    }
  }
  const rate=state.storage?.per_camera?.find(v=>v.id===c.id)?.bitrate;
  const surface=active||last;
  const when=active?active.frameAt:last?.stamp;
  const ranges=active?.video?.buffered;
  const lag=ranges?.length?ranges.end(ranges.length-1)-active.video.currentTime:active?null:last?.buffer;
  // Report only audio the browser actually observes, independently of the
  // camera's configured codec. Muted players can still receive AAC segments.
  const media=active?.video;
  const audioTrack=active?.hasAudioTrack||active?.audioCodec||active?.audioAt||media?.audioTracks?.length||media?.webkitAudioDecodedByteCount;
  const audioState=!media||active.error?'—':active.audioProblem?t('Waiting for sound','Esperando sonido'):!audioTrack?
    (active.quality!=='main'||!c.audio?t('Off','Desactivado'):t('No track detected','Sin pista detectada')):
    [media.muted?t('Muted','Silenciado'):t('Enabled','Activado'),
      /^mp4a[.]40[.]2$/i.test(active.audioCodec)?'AAC-LC':active.audioCodec].filter(Boolean).join(' · ');
  const audioAhead=active?.audioEnd!=null&&!active.error?Math.max(0,active.audioEnd-media.currentTime):null;
  panel.innerHTML=`<div class="diagHeader">${cameraStatusDot(c)}${cameraStatus(c)}</div>
    ${adviceMarkup(cameraAdvice(c,active,failure,audioTrack))}
    <div class="diagCols"><section><h3>${t('Recorder','Grabador')}</h3>
    ${row(t('Configured stream','Flujo configurado'),describeStream(c.streams?.main||c))}
    ${health.rtp_monitor&&typeof health.drain_writer==='boolean'?row(t('Recording mode','Modo de grabación'),
      health.drain_writer?t('Extra protection on disconnect','Protección adicional al desconectarse'):t('Standard','Estándar')):''}
    ${health.arrival_clock?row(t('Recording clock','Reloj de grabación'),t('Recorder · packet arrival','Grabador · llegada de paquetes')):''}
    ${receptionRows(health,row)}
    ${health.rtp_monitor?row(t('Missing input RTP packets · total','Paquetes RTP faltantes en la entrada · total'),health.rtp_missing??0):''}
    ${health.rtp_monitor&&health.rtp_last_missing_ms?row(t('Last input RTP gap','Último salto RTP en la entrada'),
      dayLabel(health.rtp_last_missing_ms)+' · '+timeOf(health.rtp_last_missing_ms,true)):''}
    ${health.rtp_monitor&&health.input_blocked_ms?row(t('Input queue last filled','Última vez que se llenó la cola de entrada'),
      dayLabel(health.input_blocked_ms)+' · '+timeOf(health.input_blocked_ms,true)):''}
    ${row(t('Write rate','Tasa de escritura'),unit(health.bitrate_bps/1e6,'Mb/s'))}
    ${row(t('Average bitrate','Bitrate promedio'),unit(rate/1e6,'Mb/s'))}
    ${row(t('Frame rate','Cuadros por segundo'),unit(health.fps,'fps'))}
    ${row(t('Last frame','Último cuadro'),age(health.last_frame_ms))}
    ${row(t('Last write','Última escritura'),age(health.last_write_ms))}
    ${row(t('Last complete fragment','Último fragmento completo'),age(health.last_validated_ms))}
    ${row(t('Last indexed video','Último video indexado'),age(c.last_recording_ms))}
    ${row(t('Connected for','Tiempo conectado'),age(health.started_ms))}
    ${row(t('Reconnects · total','Reconexiones · total'),health.reconnects??'—')}
    ${health.last_reconnect_ms?row(t('Last reconnect attempt','Último intento de reconexión'),
      dayLabel(health.last_reconnect_ms)+' · '+timeOf(health.last_reconnect_ms,true)):''}
    ${health.last_recovery_ms?row(t('Time to resume recording','Tiempo para volver a grabar'),unit(health.last_recovery_ms,'ms')):''}
    ${row(t('Last recorder error','Último error del grabador'),health.last_error||c.detail||'—')}
    </section><section><h3>${t('Live view · This device','En vivo · Este dispositivo')}</h3>
    ${row(t('Stream','Flujo'),chosen?describeStream(chosen):'—')}
    ${row(t('Player','Reproductor'),surface?.engine||'—')}
    ${media?.videoHeight&&active.ready?row(t('Displayed video','Video mostrado'),media.videoWidth+' × '+media.videoHeight):''}
    ${row(t('Live format','Formato en vivo'),delivery==='rtc'?'WebRTC · H.264':delivery==='picture'?'MPEG-TS':delivery?'fMP4':'—')}
    ${row(t('Audio','Audio'),audioState)}
    ${audioAhead==null?'':row(t('Audio buffered','Audio en búfer'),audioAhead.toFixed(2)+' s')}
    ${media?.webkitAudioDecodedByteCount>0?row(t('Decoded audio','Audio decodificado'),bytes(media.webkitAudioDecodedByteCount)):''}
    ${delivery==='rtc'?row(t('Received audio packets','Paquetes de audio recibidos'),active?.audioPackets??'—')+
      row(t('Incoming audio level','Nivel de audio recibido'),active?.signalDb===-Infinity?t('Silent','Silencio'):
        Number.isFinite(active?.signalDb)?active.signalDb.toFixed(1)+' dBFS':'—')+
      row(t('Network round trip','Ida y vuelta de red'),active?.rttMs!=null?active.rttMs+' ms':'—')+
      row(t('Recent video buffer','Espera reciente del video'),active?.recentBufferMs!=null?active.recentBufferMs+' ms':'—')+
      (active?.presentationMs!=null?row(t('Reception to display','De recepción a pantalla'),active.presentationMs+' ms'):'')+
      (active?.recovery?.bufferSwitches?row(t('Delay corrections','Ajustes de demora'),active.recovery.bufferSwitches):'')+
      row(t('Average jitter buffer','Espera media en búfer'),active?.jitterMs!=null?active.jitterMs+' ms':'—'):`
    ${row(t('Latest HLS segment','Último segmento HLS'),unit(playlist?.segment_s,'s'))}
    ${row(t('Playlist age','Edad de la lista HLS'),playlist?.age_s!=null?playlist.age_s.toFixed(1)+' s':'—')}
    ${row(t('HLS delay · estimate','Demora HLS · estimado'),active&&!active.ready?'—':unit(last?.latency,'ms'))}
    ${row(t('Buffered ahead','Video en búfer'),Number.isFinite(lag)?Math.max(0,lag).toFixed(2)+' s':'—')}
    `}
    ${row(t('First frame','Primer cuadro'),unit(surface?.firstMs,'ms'))}
    ${surface?.rtcRecoveryMs?row(t('Last WebRTC recovery','Última recuperación WebRTC'),unit(surface.rtcRecoveryMs,'ms')):''}
    ${row(t('Last displayed frame','Último cuadro mostrado'),when?Math.max(0,(performance.now()-when)/1000).toFixed(1)+' s':'—')}
    ${row(t('Retries','Reintentos'),surface?.attempt??'—')}
    ${row(t('Recovery','Recuperación'),active?.error||health.state==='reconnecting'?t('Retrying','Reintentando'):t('Automatic','Automática'))}
    ${row(t('Preview','Vista previa'),c.motion.worker==='static'?t('Unchanged for 2 min','Sin cambios por 2 min'):(active?.error?t('Stream unavailable','Flujo no disponible'):c.motion.worker||'—'))}
    ${row(t('Last playback error','Último error de reproducción'),failure?[timeOf(failure.stamp,true),qualityName(failure.quality),failure.engine,failure.reason].filter(Boolean).join(' · '):'—')}
    ${rtcFailure&&rtcFailure!==failure?row(t('Last WebRTC error','Último error de WebRTC'),timeOf(rtcFailure.stamp,true)+' · '+rtcFailure.reason):''}
    ${rtcRows(active?.ice,row)}
    ${rtcRows(rtcFailure?.ice,row,true)}
    </section></div>
    <p>${t('Buffer time measures video ready to play. It excludes delays inside the camera. Live measurements come from the latest view on this device.','El búfer indica el video listo para reproducir. Excluye la demora interna de la cámara. Las mediciones provienen de la última vista en este dispositivo.')}</p>`;
}
function findRecording(){
  const when=ui.seek??now();
  popup(t('Find recording','Buscar grabación'),`<form class="form" id="findRecording">
    <label>${t('Camera','Cámara')}${cameraSelect('findCam',ui.primary,false)}</label>
    <label>${esc(recorderZone())}<input name="stamp" type="datetime-local" step="1" required value="${recorderStamp(when)}" max="${recorderStamp(now())}"></label>
    <output></output><div class="actions">${pill('nextVideo',t('Next recording','Próxima grabación'),'chevron-right')}
    <button class="btn primary">${t('Go to time','Ir a la hora')}</button></div></form>`);
  const form=$('#findRecording');
  form.oninput=()=>{
    const ts=recorderTime(form.stamp.value,when);
    $('output',form).textContent=Number.isFinite(ts)?dayLabel(ts)+' · '+timeOf(ts,true):'—';
  };
  form.oninput();
  form.onsubmit=e=>{
    e.preventDefault();
    const ts=recorderTime(form.stamp.value,when);
    if(!Number.isFinite(ts))return toast(t('Choose a valid time','Elige una hora válida'));
    ui.primary=form.findCam.value;
    modal.close();goTo(ts);
  };
}
async function nextRecording(){
  const form=$('#findRecording');
  const ts=recorderTime(form.stamp.value,ui.seek??now());
  if(!Number.isFinite(ts))return;
  const id=form.findCam.value;
  const target=demo?Math.max(state.storage.oldest_ms,ts):(await api('next?'+new URLSearchParams({cam:id,start:ts}))).start_ms;
  if(!target||target>=now()){
    $('output',form).textContent=t('No later recording found','No se encontraron grabaciones posteriores');
    return;
  }
  ui.primary=id;modal.close();goTo(target,true);
}
async function holdRecording(id){
  const protect=!tracks[id]?.holds?.some(([a,b])=>a<=ui.seek&&ui.seek<b);
  if(!protect&&!confirm(t('Remove protection from this segment?','¿Quitar la protección del segmento?')))return;
  const result=await api('cameras/'+id+'/hold',{protected:protect,start_ms:ui.seek});
  await updateTimeline();
  toast((protect?t('Protected for 60 days','Protegido por 60 días'):t('Protection removed','Protección eliminada'))+
    ' · '+timeOf(result.start_ms,true)+' – '+timeOf(result.end_ms,true));
}
