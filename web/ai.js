'use strict';

// Only known object classes can select a style, icon or filter. Recorder text
// (including model output) is always treated as plain text.
const aiObjects = () => ({
  person:['person',t('Person','Persona')],car:['vehicle',t('Car','Carro')],
  truck:['vehicle',t('Truck','Camión')],bus:['vehicle',t('Bus','Autobús')],
  motorcycle:['vehicle',t('Motorcycle','Motocicleta')],bicycle:['vehicle',t('Bicycle','Bicicleta')],
  dog:['pet',t('Dog','Perro')],cat:['pet',t('Cat','Gato')],bird:['pet',t('Bird','Ave')],
  horse:['pet',t('Horse','Caballo')],sheep:['pet',t('Sheep','Oveja')],
  cow:['pet',t('Cow','Vaca')],bear:['pet',t('Bear','Oso')]
});
function classifyEvent(event) {
  const ai=event.ai;
  if(!ai)return {...event,kind:'motion'};
  const objects=aiObjects();
  const labels=Array.isArray(ai.labels)?[...new Set(ai.labels.filter(l=>typeof l==='string'&&Object.hasOwn(objects,l)))]:[];
  const people=Array.isArray(ai.people)?ai.people.filter(n=>typeof n==='string'&&n.trim()):[];
  if(people.length&&!labels.includes('person'))labels.unshift('person');
  const description=typeof ai.description==='string'?ai.description.trim():'';
  return {...event,ai:{labels,people,description},kind:labels.includes('person')?'person':objects[labels[0]]?.[0]||'motion'};
}
function aiEventTitle(ev) {
  const [kind,sym]=kinds()[ev.kind];
  if(!ev.ai?.labels.length)return [kind,sym];
  const labels=ev.ai.labels;
  return [aiObjects()[ev.kind==='person'?'person':labels[0]][1]+(labels.length>1?' +'+(labels.length-1):''),sym];
}
function aiMatch(ev) {
  return ev.ai?.people.length?t('Possible match · ','Posible coincidencia · ')+ev.ai.people.join(', '):'';
}
function aiCaption(ev) {
  if(!ev.ai?.people.length&&!ev.ai?.description)return '';
  const label=ev.ai.people.length?t('Possibly ','Quizás ')+ev.ai.people.join(', '):'Gemma · '+ev.ai.description;
  return '<small class="aiCaption" title="'+esc(label)+'" dir="auto">'+esc(label)+'</small>';
}
function aiEventDetail(ev) {
  const ai=ev.ai;
  if(!ai||(!ai.labels.length&&!ai.description))return '';
  const objects=aiObjects();
  return `<section class="aiResult">
    <div class="aiTags">${ai.labels.map(tag=>'<span>'+objects[tag][1]+'</span>').join('')}</div>
    ${ai.people.length?`<strong dir="auto">${esc(aiMatch(ev))}</strong>`:''}
    ${ai.description?`<p dir="auto"><b>Gemma</b> · ${esc(ai.description)}</p>`:''}
    <small>${t('AI can make mistakes. Check the video before relying on a detection or match.',
      'La IA puede equivocarse. Revisa el video antes de confiar en una detección o coincidencia.')}</small>
  </section>`;
}
function refreshAIDetail(){
  const fresh=events.find(ev=>ev.id===openedEvent?.id);
  if(!fresh||JSON.stringify(fresh.ai)===JSON.stringify(openedEvent?.ai))return;
  // Late analysis must not remount or seek the clip being watched.
  openedEvent.ai=fresh.ai;
  openedEvent.kind=fresh.kind;
  const [kind,sym]=aiEventTitle(fresh);
  $('.detailLine',modal).className='row spread detailLine '+fresh.kind;
  $('.detailLine strong',modal).innerHTML=icon(sym)+kind;
  $('#aiDetail',modal).innerHTML=aiEventDetail(fresh);
}
function clearAIAlert(){
  $('#aiAlert')?.remove();
}
function showAIAlert(previous){
  if(document.hidden||pref('ai-alerts')!=='true')return;
  const changes=events.filter(ev=>{
    if(!ev.ai||now()-ev.start_ms>120000)return false;
    const before=previous.find(item=>item.id===ev.id)?.ai;
    return ev.ai.people.length?!before?.people.length:
      ev.ai.labels.length?!before?.labels.length:ev.ai.description&&!before?.description;
  });
  // Prefer newly available face matches. Never persist names or invoke push.
  const ev=changes.find(event=>event.ai.people.length)||changes[0];
  if(!ev)return;
  clearAIAlert();
  const notice=document.createElement('div');
  notice.id='aiAlert';
  notice.setAttribute('role','status');
  document.body.append(notice);
  const text=aiMatch(ev)||(ev.ai.labels.length?aiEventTitle(ev)[0]:t('New description','Nueva descripción'));
  notice.textContent=[cam(ev.cam)?.name,text,changes.length>1?'+'+(changes.length-1):''].filter(Boolean).join(' · ');
  setTimeout(()=>notice.remove(),5000);
}
document.addEventListener('visibilitychange',()=>{if(document.hidden)clearAIAlert();});

// Resize and re-encode to strip metadata before sending only pixels to the
// same-origin recorder. Never send the file name or the selected original.
async function faceJPEG(file) {
  if(!file||!['image/jpeg','image/png','image/webp'].includes(file.type)||file.size>12*1024*1024)throw Error();
  const image=new Image(), url=URL.createObjectURL(file);
  try {
    image.src=url;
    await image.decode();
    if(!image.naturalWidth||!image.naturalHeight)throw Error();
    const scale=Math.min(1,1024/Math.max(image.naturalWidth,image.naturalHeight));
    const canvas=document.createElement('canvas');
    canvas.width=Math.round(image.naturalWidth*scale);
    canvas.height=Math.round(image.naturalHeight*scale);
    canvas.getContext('2d').drawImage(image,0,0,canvas.width,canvas.height);
    for(const quality of [.9,.75,.6]) {
      const encoded=canvas.toDataURL('image/jpeg',quality).split(',')[1];
      if(encoded&&encoded.length*3/4<=640*1024)return encoded;
    }
    throw Error();
  } finally {URL.revokeObjectURL(url);}
}

function openLocalAI() {
  if(demo)return;
  const toggle=(name,label,hint)=>`<label class="row spread">
    <span>${label}<small id="ai-${name}-hint">${hint}</small></span>
    <input type="checkbox" role="switch" name="${name}" aria-label="${label}" aria-describedby="ai-${name}-hint" disabled>
  </label>`;
  const download=(key,label)=>`<div class="aiAsset" data-part="${key}">
    <span role="status"></span>
    <button type="button" class="btn" disabled>${icon('download',16)}${label}</button>
  </div>`;
  popup(t('Local AI','IA local'),`<section id="localAI" class="form">
    <div class="updateBanner">
      <span>${icon('scan-line',24)}</span>
      <div>
        <strong role="status">${t('Checking recorder…','Consultando el grabador…')}</strong>
        <small></small>
        <div id="aiCaptions" hidden>
          <span role="status"></span><span class="aiElapsed"></span>
          <div class="aiTotals"></div>
        </div>
      </div>
    </div>
    <p id="aiAccess" hidden></p>
    <p>${t('Only new motion events are analyzed. Download the models, then switch on detection. The recorder verifies the files and processes images locally. No restart needed.',
      'Solo se analizan eventos de movimiento nuevos. Descarga los modelos y activa la detección. El grabador verifica los archivos y procesa las imágenes localmente. No hace falta reiniciar.')}</p>
    <div class="aiGroup">
      ${toggle('enabled',t('Object detection','Detección de objetos'),
        t('VeoVeo uses YOLOX-Nano to detect people, moving vehicles and animals. The download includes face models (up to 103 MB total).',
          'VeoVeo usa YOLOX-Nano para detectar personas, vehículos en movimiento y animales. La descarga incluye modelos de rostros (hasta 103 MB en total).'))}
      ${download('vision',t('Download vision models','Descargar modelos de visión'))}
    </div>
    <div class="aiGroup">
      ${toggle('gemma',t('Event descriptions','Descripciones de eventos'),
        t('Gemma 4 E2B needs object detection and 6 GiB of available memory. Spanish captions may be delayed or incorrect.',
          'Gemma 4 E2B requiere detección de objetos y 6 GiB de memoria disponible. Las descripciones pueden tardar o contener errores.'))}
      ${download('gemma',t('Download Gemma · 3.91 GB','Descargar Gemma · 3,91 GB'))}
    </div>
    <div class="aiGroup">
      ${toggle('faces',t('Face matching','Reconocimiento facial'),
        t('Compare faces with registered people only. Matches are estimates. Requires object detection.',
          'Compara rostros solo con las personas registradas. Las coincidencias son estimaciones. Requiere detección de objetos.'))}
      <div id="aiPeople"></div>
      <details id="aiEnrollment" hidden>
        <summary>${icon('plus',16)}${t('Register a person','Registrar una persona')}</summary>
        <form id="aiEnroll" class="form" method="post" autocomplete="off">
          <label>${t('Name','Nombre')}<input name="alias" spellcheck="false" required maxlength="40"></label>
          <label>${t('Photo with one clear, front-facing face','Foto con un solo rostro de frente y bien enfocado')}
            <input type="file" name="photo" accept="image/jpeg,image/png,image/webp" required>
          </label>
          <p>${t('JPEG, PNG or WebP up to 12 MB. People who can view events may see this name. The recorder keeps an encrypted face template. You can delete it here.',
            'JPEG, PNG o WebP de hasta 12 MB. Quienes vean los eventos podrán ver este nombre. El grabador guarda una plantilla facial cifrada. Puedes eliminarla aquí.')}</p>
          <label class="row spread">${t('This person agrees to local face recognition.',
            'Esta persona acepta el reconocimiento facial local.')}<input type="checkbox" name="consent" required></label>
          <button class="btn primary">${t('Save person','Guardar persona')}</button>
        </form>
      </details>
    </div>
    ${toggle('alerts',t('Alerts on this device','Avisos en este dispositivo'),
      t('Show detections and possible matches while Live view is open.',
        'Muestra detecciones y posibles coincidencias mientras tengas abierta la vista en vivo.'))}
    <div class="aiFeedback" role="status"></div>
    <button class="link" data-do="settings">${icon('arrow-left',16)}${t('Back to Settings','Volver a Ajustes')}</button>
  </section>`,true);
  modal.scrollTop=0;
  const root=$('#localAI'), form=$('#aiEnroll'), panel=$('#aiEnrollment'), people=$('#aiPeople');
  const active=()=>root.isConnected&&modal.open&&authenticated;
  const control=name=>$('[name="'+name+'"]',root);
  const alerts=control('alerts'), feedback=$('.aiFeedback',root);
  alerts.disabled=false;
  alerts.checked=pref('ai-alerts')==='true';
  alerts.onchange=()=>{
    pref('ai-alerts',String(alerts.checked));
    if(!alerts.checked)clearAIAlert();
  };
  const localOnly=t('Open VeoVeo on your local network to change AI settings.',
    'Abre VeoVeo en tu red local para cambiar los ajustes de IA.');
  const errors={
    no_face:t('No face detected. Try a closer photo.','No se detectó un rostro. Prueba una foto más cercana.'),
    many_faces:t('Choose a photo of one person.','Elige una foto de una sola persona.'),
    quality:t('Choose a sharper, well-lit photo.','Elige una foto más nítida y bien iluminada.'),
    duplicate:t('This person is already registered.','Esta persona ya está registrada.'),
    consent:t('Consent is required.','Se requiere consentimiento.'),
    busy:t('The recorder is busy. Try again shortly.','El grabador está ocupado. Inténtalo en un momento.'),
    unavailable:t('The local model is unavailable. Check its status.','El modelo local no está disponible. Revisa su estado.'),
    invalid:t('Check the name and photo.','Revisa el nombre y la foto.'),
    photo:t('Use a JPEG, PNG or WebP up to 12 MB.','Usa un JPEG, PNG o WebP de hasta 12 MB.'),
    local:localOnly
  };
  const phases={
    off:t('AI off','IA desactivada'),waiting:t('Waiting for activity','Esperando actividad'),
    running:t('Object detection on','Detección de objetos activa'),paused:t('Paused to prioritize recording','En pausa para dar prioridad a la grabación'),
    error:t('Analysis error','Error de análisis')
  };
  const captionStates={
    idle:t('Waiting for an event','Esperando un evento'),
    queued:t('Waiting to start','En espera'),
    running:t('Describing an event','Describiendo un evento'),
    paused:t('Paused','En pausa'),
    completed:t('Last description saved','Última descripción guardada'),
    cancelled:t('Last attempt cancelled','Último intento cancelado'),
    error:t('Last attempt failed','Falló el último intento')
  };
  const captionReasons={
    cpu:t('High CPU usage','Uso alto de CPU'),
    write:t('Delayed video write','Demora al guardar video'),
    recording:t('Recording check failed','Falló la verificación de grabación'),
    memory:t('Low available memory','Poca memoria disponible'),
    timeout:t('Time limit reached','Tiempo agotado'),
    inference:t('Model error','Error del modelo'),
    storage:t('Could not save description','No se pudo guardar la descripción'),
    output:t('Invalid description','Descripción no válida'),
    other:t('Unknown cause','Causa desconocida')
  };
  const captions=$('#aiCaptions',root);
  function duration(ms){
    const sec=Math.floor(ms/1000);
    return sec>=60?Math.floor(sec/60)+' min '+pad(sec%60)+' s':sec+' s';
  }
  function displayCaptions(s){
    const state=s.caption_state;
    captions.hidden=!(s.enabled&&s.gemma&&s.status!=='off'&&s.gemma_status==='ready'&&
      Object.hasOwn(captionStates,state))||(s.status==='error'&&state==='running');
    if(captions.hidden)return;
    const reason=Object.hasOwn(captionReasons,s.caption_reason)?captionReasons[s.caption_reason]:'';
    const statusText=['Gemma',captionStates[state],reason].filter(Boolean).join(' · ');
    const label=$('[role=status]',captions);
    // Announce changes of state, not the timer on every refresh.
    if(label.textContent!==statusText)label.textContent=statusText;
    $('.aiElapsed',captions).textContent=!['idle','queued'].includes(state)&&s.caption_ms>0?
      ' · '+duration(s.caption_ms):'';
    const totals=[t('Saved this session','Guardadas en esta sesión'),(s.caption_count||0).toLocaleString(locale())];
    if(s.caption_pending)totals.push(s.caption_pending+t(' queued',' en cola'));
    if(state!=='completed'&&s.caption_last_ms>0)
      totals.push(t('Last description took ','La última descripción tardó ')+duration(s.caption_last_ms));
    $('.aiTotals',captions).textContent=totals.join(' · ');
  }
  const parts={
    missing:t('Not downloaded','Sin descargar'),
    downloading:t('Downloading and verifying…','Descargando y verificando…'),
    ready:t('Ready','Listo'),
    error:t('Download or verification failed. Check storage and connection.','Falló la descarga o la verificación. Revisa el espacio y la conexión.'),
    unsupported:t('Unavailable on this recorder','No disponible en este grabador')
  };
  let status, serial=0, poll, busy=false, lastPeople;
  const canManage=({local}={})=>local===true;
  function report(text='',error=false){
    feedback.classList.toggle('error',error);
    feedback.textContent=text;
  }
  function display(){
    if(!status)return;
    const s=status, local=canManage(s), writable=local&&!busy;
    const title=$('.updateBanner strong',root), access=$('#aiAccess');
    const phase=phases[s.status]||phases.error;
    if(title.textContent!==phase)title.textContent=phase;
    $('.updateBanner',root).className='updateBanner'+(s.status==='running'?' success':s.status==='error'?' problem':'');
    $('.updateBanner small',root).textContent=t('Images analyzed','Imágenes analizadas')+' · '+(s.analyzed||0).toLocaleString(locale())+
      (s.last_ms?'   ·   '+t('Last image','Última imagen')+' '+recorderLabel(s.last_ms,{dateStyle:'short',timeStyle:'medium'}):'');
    displayCaptions(s);
    access.hidden=local;
    access.textContent=local?'':localOnly;
    for(const part of $$('.aiAsset',root)){
      const value=s[part.dataset.part+'_status'], caption=$('span',part), button=$('button',part);
      const label=parts[value]||parts.unsupported;
      if(caption.textContent!==label)caption.textContent=label;
      part.classList.toggle('aiReady',value==='ready');
      button.hidden=!local||!['missing','error'].includes(value);
      button.disabled=!writable||[s.vision_status,s.gemma_status].includes('downloading');
    }
    for(const key of ['enabled','faces','gemma']){
      const input=control(key);
      input.checked=s[key]===true;
      input.disabled=!writable||(!input.checked&&(s.vision_status!=='ready'||
        (key!=='enabled'&&!s.enabled)||(key==='gemma'&&s.gemma_status!=='ready')));
    }
    panel.hidden=!(local&&s.enabled&&s.faces&&s.vision_status==='ready');
    if(panel.hidden){form.reset();panel.open=false;}
    for(const el of form.elements)el.disabled=!writable;
    const peopleKey=JSON.stringify([local,s.people]);
    if(peopleKey!==lastPeople){
      lastPeople=peopleKey;
      people.innerHTML=(s.people||[]).map(person=>`<div class="row spread"><bdi>${esc(person.name)}</bdi>
        ${local?`<button type="button" class="icon" data-forget="${esc(person.id)}" aria-label="${esc(t('Forget ','Olvidar a ')+person.name)}">${icon('trash-2',18)}</button>`:''}</div>`).join('');
    }
    for(const button of $$('button',people))button.disabled=!writable;
  }
  async function request(payload){
    if(!active()||busy||(payload&&!canManage(status)))return;
    const revision=++serial;
    clearTimeout(poll);
    if(payload){
      busy=true;
      report(t('Saving…','Guardando…'));
      display();
    }
    try {
      const next=await api('ai',payload);
      if(!active()||revision!==serial)return;
      status=next;
      if(!payload)display();
      else {
        if(payload.action==='enroll'){form.reset();panel.open=false;}
        if(payload.action==='forget'){clearAIAlert();refresh();}
        report(payload.action==='download'?t('Download requested','Descarga solicitada'):saved());
      }
    }catch(err){
      if(!active()||revision!==serial)return;
      if(payload)report(errors[err.code]||t('Could not save. Check your connection and try again.',
        'No se pudo guardar. Revisa la conexión e inténtalo de nuevo.'),true);
      else {
        $('.updateBanner strong',root).textContent=t('Cannot reach AI settings. Retrying…','Ajustes de IA no disponibles. Reintentando…');
        captions.hidden=true;
        for(const el of $$('input:not([name=alerts]),[data-forget],.aiAsset button,form button',root))el.disabled=true;
        return;
      }
    }finally{
      if(active()&&revision===serial){
        busy=false;
        if(payload)display();
        poll=setTimeout(()=>request(),[status?.vision_status,status?.gemma_status].includes('downloading')?2000:6000);
      }
    }
  }
  for(const part of $$('.aiAsset',root))$('button',part).onclick=()=>request({action:'download',component:part.dataset.part});
  for(const key of ['enabled','faces','gemma'])control(key).onchange=()=>{
    const enabled=control('enabled').checked;
    request({action:'settings',enabled,faces:enabled&&control('faces').checked,gemma:enabled&&control('gemma').checked});
  };
  people.onclick=e=>{
    const button=e.target.closest('[data-forget]');
    if(!button)return;
    if(confirm(t('Delete this face template and remove its matches from events?',
      '¿Eliminar esta plantilla facial y quitar sus coincidencias de los eventos?')))
      request({action:'forget',id:button.dataset.forget});
  };
  // Consent belongs only to the chosen person and photo.
  form.elements.alias.oninput=form.elements.photo.onchange=()=>{form.elements.consent.checked=false;};
  form.onsubmit=async e=>{
    e.preventDefault();
    if(busy||panel.hidden||!form.reportValidity())return;
    const {alias,photo,consent}=form.elements;
    if(!alias.value.trim())return report(errors.invalid,true);
    const file=photo.files[0], name=alias.value.trim();
    let image;
    try{image=await faceJPEG(file);}
    catch{return report(errors.photo,true);}
    if(!active()||panel.hidden||file!==photo.files[0]||name!==alias.value.trim()||!consent.checked)return;
    request({action:'enroll',name,image,consent:true});
  };
  request();
}
