'use strict';
// Each activation owns its own query results. Leaving this dialog discards
// its input fields and prevents late replies from changing the next setup.
function streamRate(stream) {
  const rate=stream.bitrate_bps||stream.bitrate_limit_bps;
  if(!rate)return '';
  const unit=rate>=1000000?(rate/1000000).toFixed(1)+' Mb/s':Math.ceil(rate/1000)+' kb/s';
  return (stream.bitrate_bps?'':'≤ ')+unit;
}
function describeStream(stream) {
  if(!stream)return '';
  const codec=({h264:'H.264',hevc:'H.265'})[stream.video_codec]||stream.video_codec?.toUpperCase();
  return [stream.width+' × '+stream.height,codec,stream.fps?stream.fps+' fps':'',streamRate(stream)].filter(Boolean).join(' · ');
}

function setupError(error) {
  return ({
    discovery_unavailable:t('The discovery service is unavailable. Check the discovery service or choose Manual setup.','El servicio de búsqueda no está disponible. Revisa el servicio o usa Configuración manual.'),
    discovery_timeout:t('Discovery timed out. Retry or choose Manual setup.','Se agotó el tiempo de búsqueda. Vuelve a buscar o elige Configuración manual.'),
    expired:t('Could not refresh the camera details. Try again or select the camera again.','No se pudieron renovar los datos. Reintenta o vuelve a seleccionar la cámara.'),
    device_changed:t('The same camera could not be confirmed. Check its address, then retry or select it again.','No se pudo confirmar que sea la misma cámara. Comprueba su dirección y reintenta o vuelve a elegirla.'),
    timeout:t('The camera did not respond in time. Check the connection and try again.','La cámara tardó demasiado. Verifica la conexión e inténtalo otra vez.'),
    credentials:t('Check the camera username and password. Use the login from the camera app.','Revisa el usuario y la contraseña de la cámara. Usa los datos que muestra su app.'),
    different_camera:t('Use the same camera address for every stream. Enter the login in the separate fields.','Usa la misma dirección de cámara para todos los flujos. Escribe el usuario y la contraseña en los campos aparte.'),
    invalid_url:t('Check the local IPv4 address or RTSP URL.','Verifica la dirección IPv4 local o la dirección RTSP.'),
    busy:t('Two cameras are being checked. Try again shortly.','Ya hay dos cámaras en prueba. Inténtalo en unos segundos.'),
    no_profiles:t('No video profiles were reported. Try a stream URL in Manual setup.','No se encontraron perfiles de video. Prueba un enlace en Configuración manual.'),
    unsupported:t('This ONVIF service did not return usable streams. Try manual RTSP.','El servicio ONVIF no devolvió flujos compatibles. Prueba RTSP manual.'),
    duplicate:t('This camera is already configured. Open Streams to change it.','Esta cámara ya está configurada. Entra en Flujos para cambiarla.'),
    invalid_selection:t('Choose two different streams or disable the secondary one.','Elige dos flujos diferentes o desactiva el secundario.')
  })[error.code] || t('Could not read video. Check the address, RTSP settings and available camera connections.','No se pudo leer el video. Revisa la dirección, los ajustes RTSP y las conexiones disponibles de la cámara.');
}

function addCamera(existing=null) {
  if(demo)return sampleCameraForm();
  const title=existing?t('Change streams','Cambiar flujos'):t('Add camera','Añadir cámara');
  const modes=[['discover','radio',t('Discover','Buscar')],['rtsp','cable',t('Manual setup','Configuración manual')]];
  popup(title,`<section id="setup">
    <div class="sources">${modes.map(([key,sym,label])=>`<button type="button" data-source="${key}">${icon(sym,17)}${label}</button>`).join('')}</div>
    <div id="setupPane"></div>
  </section>`,true);
  const root=$('#setup'),pane=$('#setupPane');
  const active=()=>root.isConnected&&modal.open;
  let revision=0,available=[];
  const close=pill('close',t('Cancel','Cancelar'));
  const auth=(prefix='')=>`<div class="columns credentials">
    <label>${t('Camera username','Usuario de la cámara')}<input name="${prefix}username" autocomplete="off" autocapitalize="none" spellcheck="false"></label>
    <label>${t('Camera password','Contraseña de la cámara')}<input name="${prefix}password" type="password" autocomplete="new-password"></label>
  </div>`;
  const camField=(name='')=>`<label>${t('Camera name','Nombre de la cámara')}<input required name="name" maxlength="60" value="${esc(existing?.name||name)}" placeholder="${samples().drive}"></label>`;
  const audio=existing?`<p class="setupNote">${t('Your recordings, event history, zones and audio preference will be kept. Changing the recording stream briefly reconnects the recorder.','Se conservarán las grabaciones, eventos, zonas y el ajuste de audio. El grabador se reconectará brevemente si cambias el flujo de grabación.')}</p>`:
    `<label class="row spread">${t('Record audio when available','Grabar audio cuando esté disponible')}<input type="checkbox" name="audio" checked></label>`;
  const tab=key=>{
    revision++;
    modal.scrollTop=0;
    for(const btn of $$('.sources button',root))btn.setAttribute('aria-pressed',String(key===btn.dataset.source));
  };
  const manual=()=>{tab('rtsp');sourceForm(null,existing?.host||'',existing?.streams?.source==='aqara'?'aqara':'rtsp');};
  const showList=()=>available.length?showDevices():search();
  $('[data-source=discover]',root).onclick=showList;
  $('[data-source=rtsp]',root).onclick=manual;

  async function search(){
    tab('discover');
    const request=revision;
    pane.innerHTML=`<div class="waiting" role="status"><i class="spinner"></i>${t('Looking for cameras on your network…','Buscando cámaras en tu red…')}<small>ONVIF · RTSP · Bonjour</small></div>`;
    let error='';
    try{
      const result=await api('cameras/discover',{});
      if(!active()||revision!==request)return;
      available=result.devices;
    }catch(err){
      if(!active()||revision!==request)return;
      available=[];error=setupError(err);
    }
    showDevices(error);
  }
  const deviceName=d=>{
    const base=d.name||d.model||t('Camera','Cámara');
    if(available.filter(c=>(c.name||c.model)===base).length<2)return base;
    const number=available.indexOf(d)+1;
    return base.replaceAll('_',' ')+' · '+String(number).padStart(2,'0');
  };
  // Refresh only on a user submission. A stale ticket is never converted
  // into a manual address or tried against the next camera in the list.
  async function readProfiles(mode,values,device,form,renew=false){
    const here=()=>active()&&pane.contains(form);
    const msg=$('.result',form);
    const discovered=device&&mode!=='rtsp';
    const read=()=>api('cameras/profiles',{...values,host:values.host?.trim(),source:mode,
      device:mode==='onvif'?(device?.onvif_ticket||device?.ticket):device?.ticket});
    if(!renew){
      try{return await read();}
      catch(err){if(err.code!=='expired'||!discovered)throw err;}
    }
    if(!here())return;
    msg.className='result';
    msg.textContent=t('Refreshing camera and stream details…','Actualizando la cámara y sus flujos…');
    if(discovered){
      const {devices}=await api('cameras/discover',{});
      if(!here())return;
      const matches=devices.filter(d=>device.device_ref&&d.device_ref===device.device_ref&&
        d.host===device.host&&d.source===device.source);
      const fresh=matches[0];
      if(matches.length!==1||!fresh.ticket||(mode==='onvif'&&fresh.source!=='onvif'&&!fresh.onvif_ticket))
        throw Object.assign(Error(),{code:'device_changed'});
      if(fresh.existing_id&&fresh.existing_id!==existing?.id)
        throw Object.assign(Error(),{code:'duplicate'});
      Object.assign(device,fresh);
      available=devices.map(d=>d===fresh?device:d);
    }
    return read();
  }
  function showDevices(error='') {
    tab('discover');
    const total=available.length;
    const added=available.filter(d=>d.existing_id).length;
    pane.innerHTML=`<div class="row spread found"><strong>${t('Local devices','Dispositivos locales')} <span class="deviceCount">${total}</span></strong>
      <button id="searchAgain" class="link">${icon('refresh-cw',15)}${t('Search again','Volver a buscar')}</button></div>
      ${total>5?`<input type="search" id="filterDevices" placeholder="${t('Filter by name, address or protocol','Filtra por nombre, dirección o protocolo')}" aria-label="${t('Filter devices','Filtrar dispositivos')}">`:''}
      <div class="deviceList">${available.map((device,i)=>{
        const used=device.existing_id && device.existing_id!==existing?.id;
        const label=deviceName(device);
        const protocol=device.source==='onvif'?'ONVIF':'RTSP';
        const secondary=[device.host,device.model&&device.model!==device.name&&device.model!==protocol?device.model:''].filter(Boolean).join(' · ');
        return `<button class="device" data-device="${i}" ${used?'disabled':''}>
          <span class="deviceSym">${icon(used?'circle-check':'cctv',21)}</span>
          <span class="deviceText"><strong>${esc(label)}</strong><small>${esc(secondary)}</small></span>
          ${used?`<span class="deviceAdded">${t('Added','Añadida')}</span>`:`<span class="proto">${protocol}</span>${icon('chevron-right',16)}`}</button>`;
      }).join('')}</div>
      <p id="noMatches" hidden>${t('No matching devices','Sin coincidencias')}</p>
      ${total?`<p class="setupHint">${icon('info',16)}<span>${added?t(added+' of '+total+' already added. ',added+' de '+total+' ya añadidos. '):''}${t('Select a device to verify video with its own camera login.','Elige un dispositivo para verificar el video con sus datos de acceso.')}</span></p>`:
      `<div class="setupEmpty">${icon('cctv',32)}<b>${t('No cameras found','No se encontraron cámaras')}</b>
        <p>${error||t('Check that the cameras and recorder share a local network and that discovery is enabled.','Comprueba que el grabador y las cámaras estén en la misma red local y que la detección esté activa.')}</p></div>`}
      <div class="manualLink"><button type="button" class="link">${icon('plus',16)}${t('Connect with a stream URL','Conectar con un enlace de video')}</button></div>`;
    offerRefresh();
    $('#searchAgain',root).onclick=search;
    const items=$$('[data-device]',root);
    for(const item of items)item.onclick=()=>sourceForm(available[Number(item.dataset.device)]);
    const filter=$('#filterDevices',root);
    if(filter)filter.oninput=()=>{
      const term=filter.value.trim().toLowerCase();
      for(const item of items)item.hidden=!item.textContent.toLowerCase().includes(term);
      $('#noMatches',root).hidden=items.some(item=>!item.hidden);
    };
    $('.manualLink button',root).onclick=manual;
  }

  // Refresh saved profiles without sending credentials or edits from the form.
  function offerRefresh(){
    const streams=existing?.streams;
    if(!(streams?.can_refresh ?? (streams?.source==='aqara'&&(streams.profiles?.length||0)<4)))return;
    pane.insertAdjacentHTML('afterbegin',`<div class="row spread selectedDevice"><div class="deviceText">
      <strong>${camName(existing)}</strong><small>${esc(existing.host)}</small></div>
      <button type="button" class="link" id="findMore">${icon('refresh-cw',15)}${t('Refresh streams','Actualizar flujos')}</button></div>
      <p id="findMoreResult" role="status">${t('Check available streams with the saved login. Recording stays on its current stream.','Consulta los flujos disponibles con la cuenta guardada. La grabación sigue con el flujo actual.')}</p>`);
    const button=$('#findMore',root),result=$('#findMoreResult',root);
    button.onclick=async()=>{
      button.disabled=true;
      result.textContent=t('Checking available streams…','Comprobando flujos disponibles…');
      try{
        const response=await api('cameras/'+existing.id+'/refresh-profiles',{});
        if(!active()||!pane.contains(button))return;
        result.textContent=t('Live streams available','Flujos disponibles en vivo')+' · '+response.count+
          (response.missed?t(' · Unavailable',' · No disponibles')+' · '+response.missed:'');
        await refresh(true);
      }catch(error){result.textContent=setupError(error);}
      finally{button.disabled=false;}
    };
  }

  function sourceForm(device,host='',mode=device?.source||'rtsp'){
    const step=++revision,manual=mode==='rtsp',aqara=mode==='aqara';
    modal.scrollTop=0;
    const prefix=device?`rtsp://${device.host}:${device.port||(device.source==='aqara'?8554:554)}/`:'';
    const choices=[
      ...(device?.source==='onvif'||device?.onvif_ticket?[['onvif',t('ONVIF profiles','Perfiles ONVIF')]]:[]),
      ['rtsp',t('RTSP or RTSPS URL','Enlace RTSP o RTSPS')],
      ...(!device||device.source==='aqara'?[['aqara',t('Four RTSP channels · Aqara G5 Pro','Cuatro canales RTSP · Aqara G5 Pro')]]:[])
    ];
    const selected=device?`<div class="row spread selectedDevice"><div class="deviceText"><strong>${esc(deviceName(device))}</strong><small>${esc(device.host)} · ${aqara?'RTSP':mode.toUpperCase()}</small></div>
      <button type="button" class="link" id="changeDevice">${t('Change','Cambiar')}</button></div>`:'';
    const protocol=choices.length>1?`<label>${t('Connection','Conexión')}<select id="connectionType">${optionsHtml(choices,mode)}</select></label>`:'';
    const intro=aqara?`<p>${t('Enable RTSP LAN Preview in Aqara Home. Use the RTSP login shown for this camera. VeoVeo checks channels 1–4 on port 8554.','Activa RTSP LAN Preview en Aqara Home y usa los datos RTSP de esta cámara. VeoVeo verifica los canales 1 al 4 en el puerto 8554.')}</p>
        ${device?'':`<label>${t('Channel URL or local IP address','Enlace del canal o IP local')}<input name="host" required autocomplete="off" placeholder="rtsp://…:8554/ch1" value="${esc(host)}"></label>`}`:
      manual?`<p>${device?t('Check the port and complete the stream path shown by your camera.','Comprueba el puerto y completa la ruta de video indicada por la cámara.'):t('Paste the stream URL provided by the camera. Add the login in the separate fields below.','Pega el enlace de video de la cámara. Escribe los datos de acceso en los campos de abajo.')}</p>
        ${camField(device?deviceName(device):'')}
        <label>${t('Main stream','Flujo principal')}<input type="url" required name="url_main" placeholder="rtsp://…" autocomplete="off" value="${esc(prefix)}"></label>
        <div class="streamGuide">
          <label>${t('Secondary stream (optional)','Flujo secundario (opcional)')}<input type="url" name="url_sub" placeholder="${esc(prefix)||'rtsp://…'}" autocomplete="off" aria-describedby="subHint"></label>
          <p id="subHint">${t('Use a lower resolution for motion detection and snapshots. Leave blank to reuse the main stream without a second connection.',
            'Usa una resolución menor para detectar movimiento y generar miniaturas. Déjalo en blanco para usar el flujo principal sin abrir otra conexión.')}</p>
        </div>
        <button type="button" class="link" id="moreUrls">${icon('plus',16)}${t('Add live stream','Añadir flujo en vivo')}</button>`:'';
    const test=manual?t('Test connection','Probar conexión'):t('Detect streams','Detectar flujos');
    pane.innerHTML=`<form id="newCam" class="form">${selected}${protocol}${intro}${auth()}${manual?audio:''}
      <div class="result" role="status"></div><div class="actions">${close}<button class="btn primary">${test}</button></div></form>`;
    if(device)$('#changeDevice',root).onclick=showList;
    else offerRefresh();
    if(choices.length>1)$('#connectionType',root).onchange=e=>sourceForm(device,host,e.target.value);
    const form=$('#newCam',root), submit=$('.primary',form), msg=$('.result',form);
    if(manual){
      const add=$('#moreUrls',form);
      add.onclick=()=>{
        const extra=$$('[name=extra]',form).length;
        if(extra>=14)return;
        add.insertAdjacentHTML('beforebegin',`<label>${t('Additional live stream','Flujo adicional en vivo')} ${extra+1}
          <input type="url" name="extra" autocomplete="off" placeholder="${esc(prefix)||'rtsp://…'}"></label>`);
        $('[name=extra]',add.previousElementSibling).focus();
        if(extra>=13)add.hidden=true;
      };
    }
    let validated=false;
    form.oninput=()=>{validated=false;submit.textContent=test;msg.textContent='';};
    form.onsubmit=async e=>{
      e.preventDefault();
      const values=Object.fromEntries(new FormData(form));
      if(aqara && !device){
        const value=values.host.trim();
        const link=value.match(/^rtsp:\/\/([0-9.]+):8554\/ch[1-4]$/i);
        values.host=link?link[1]:value;
      }
      if(manual)values.extra=new FormData(form).getAll('extra').map(url=>url.trim()).filter(Boolean);
      if(manual&&!values.name.trim())return form.elements.name.focus();
      if(manual && validated)return save(form,{...values,audio:form.elements.audio?.checked},device);
      submit.disabled=true;
      $$('input,select,#moreUrls',form).forEach(el=>el.disabled=true);
      msg.className='result';msg.textContent='';
      submit.innerHTML=icon('refresh-cw',16)+t('Checking…','Comprobando…');
      if(aqara||values.extra?.length) msg.textContent=t('Reading one channel at a time. This can take up to 45 seconds.','Leyendo un canal a la vez. Puede tardar hasta 45 segundos.');
      try{
        if(manual&&!values.extra.length){
          const verified=await api('cameras/test',values);
          if(!active()||revision!==step)return;
          validated=true;
          msg.textContent='✓ '+[verified.info,verified.sub_info].filter(Boolean).map(describeStream).join(' / ');
        }else{
          const result=await readProfiles(mode,values,device,form);
          if(result&&active()&&revision===step)chooseProfiles(result,values,device);
        }
      }catch(error){
        msg.className='result error';msg.textContent=setupError(error);
      }finally{
        submit.disabled=false;
        $$('input,select,#moreUrls',form).forEach(el=>el.disabled=false);
        submit.textContent=validated?title:test;
      }
    };
  }

  function chooseProfiles(result,credentials,device,review=null){
    const profiles=result.profiles;
    let ticket=result.ticket,positions=profiles.map((_,i)=>i);
    const selection=()=>({ticket,main:positions[main],sub:sub===null?null:positions[sub]});
    const compatible=profiles.map((p,index)=>({...p,index})).filter(p=>['h264','hevc','h265',''].includes(p.video_codec||''));
    const recommended=compatible.length?compatible:profiles.map((p,index)=>({...p,index}));
    let main=recommended[0].index,sub=recommended.length>1?recommended[recommended.length-1].index:null;
    if(result.source==='rtsp'){
      const requested=profiles.findIndex(s=>s.name==='RTSP 1');
      if(requested>=0)main=requested;
      const secondary=profiles.findIndex(s=>s.name==='RTSP 2');
      sub=credentials.url_sub&&secondary>=0&&secondary!==main?secondary:null;
    }else if(existing?.host===result.host && existing.streams?.source===result.source){
      // Reopening the same camera should not silently enable a second connection
      // or move it to a different channel when the list has been reordered.
      const previous=role=>{
        const saved=existing.streams.profiles?.find(p=>p.id===role);
        if(!saved?.name)return null;
        const matches=recommended.filter(p=>p.name===saved.name && p.width===saved.width &&
          p.height===saved.height && p.video_codec===saved.video_codec);
        return matches.length===1?matches[0].index:null;
      };
      main=previous('main')??main;
      sub=existing.streams.sub?(previous('sub')??sub):null;
      if(sub===main)sub=null;
    }
    const labels=[t('Recording','Grabación'),t('Secondary','Secundario')];
    pane.innerHTML=`<form id="chooseStreams" class="form">
      <div class="row spread found"><strong>${t('Streams','Flujos')} · ${profiles.length}</strong><small>${esc(result.host)}</small></div>
      <div class="streamGuide">
        <label class="row spread">${t('Secondary stream (optional)','Flujo secundario (opcional)')}<input type="checkbox" name="dual" aria-describedby="subHint" ${profiles.length<2?'disabled':''}></label>
        <p id="subHint" aria-live="polite"></p>
      </div>
      <div class="profiles"><div class="profileHead"><span>${t('Resolution and format','Resolución y formato')}</span><span>${labels[0]}</span><span>${labels[1]}</span></div>
      ${profiles.map((s,i)=>`<div class="profileRow">
        <div><strong>${s.width} × ${s.height}</strong><small>${esc([s.name, (s.video_codec||'').toUpperCase(), s.fps?s.fps+' fps':'',streamRate(s)].filter(Boolean).join(' · '))}</small></div>
        ${labels.map((label,k)=>`<button type="button" class="roleBtn" data-index="${i}" data-which="${k}" aria-label="${label} · ${esc(s.name)} · ${s.height}p">${icon('check',15)}</button>`).join('')}</div>`).join('')}</div>
      <p class="recordingHint">${result.missed?t(result.missed+' channels unavailable. ',result.missed+' canales sin respuesta. '):''}${t('Live view uses recording quality by default. You can switch streams there without changing your recordings.','La vista en vivo usa la calidad de grabación por defecto. Allí puedes cambiar de flujo sin afectar las grabaciones.')}</p>
      ${camField(credentials.name||(device?deviceName(device):t('Camera','Cámara')))}
      ${result.source==='onvif'?`<details><summary>${t('Different RTSP login','Otros datos de acceso RTSP')}</summary>${auth('rtsp_')}</details>`:''}
      ${audio}<div class="result" role="status"></div><div class="actions">
      <button type="button" class="btn" id="backSource">${t('Back','Atrás')}</button>
      <button class="btn primary">${existing?t('Verify & update','Verificar y actualizar'):t('Verify & add','Verificar y añadir')}</button></div></form>`;
    modal.scrollTop=0;
    const form=$('#chooseStreams',pane),dual=form.elements.dual;
    if(form.elements.audio && result.source==='rtsp')form.elements.audio.checked=!!credentials.audio;
    if(review){
      form.elements.name.value=review.fields.name;
      if(form.elements.audio)form.elements.audio.checked=review.audio;
      for(const key of ['rtsp_username','rtsp_password']){
        if(form.elements[key]&&review.fields[key]){
          form.elements[key].value=review.fields[key];
          $('details',form).open=true;
        }
      }
      if(review.main>=0)main=review.main;
      if(review.sub===null)sub=null;
      else if(review.sub>=0&&review.sub!==main)sub=review.sub;
      else if(sub===main)sub=null;
      $('.result',form).textContent=t('The available streams changed. Review your choices before saving.',
        'Los flujos disponibles cambiaron. Revisa tu selección antes de guardar.');
    }
    let lastSub=sub;
    const sync=()=>{
      dual.checked=sub!==null;
      if(dual.checked)lastSub=sub;
      $('.profiles',form).classList.toggle('singleStream',!dual.checked);
      const resolution=profileResolution(profiles[sub??main]);
      $('#subHint',form).textContent=dual.checked
        ?t(`Motion detection and snapshots use a second connection at ${resolution}. Auto can use this stream for video-only previews.`,
           `La detección de movimiento y las miniaturas usan otra conexión a ${resolution}. La calidad automática puede usar este flujo para vistas sin audio.`)
        :t(`Motion detection and snapshots share the ${resolution} recording stream.`,
           `La detección de movimiento y las miniaturas usan el flujo de grabación a ${resolution}.`)+
          (dual.disabled?t(' Only one stream is available.',' Solo hay un flujo disponible.'):
            t(' A lower resolution can reduce processing and requires another connection.',
              ' Una resolución menor puede reducir la carga del grabador y requiere otra conexión.'));
      for(const b of $$('.roleBtn',form)){
        const index=Number(b.dataset.index),isSub=b.dataset.which==='1';
        b.setAttribute('aria-pressed',String(index===(isSub?sub:main)));
        b.disabled=isSub&&index===main;
      }
    };
    for(const b of $$('.roleBtn',form))b.onclick=()=>{
      const index=Number(b.dataset.index);
      if(b.dataset.which==='1')sub=index;
      else {if(sub===index)sub=main;main=index;}
      sync();
    };
    dual.onchange=()=>{
      sub=dual.checked && lastSub!==main ? lastSub : null;
      if(dual.checked && sub===null)sub=profiles.findLastIndex((s,i)=>i!==main);
      sync();
    };
    sync();
    $('#backSource',root).onclick=()=>sourceForm(device,result.host,result.source);
    form.onsubmit=e=>{
      e.preventDefault();
      const fields=Object.fromEntries(new FormData(form));
      if(!fields.name.trim())return form.elements.name.focus();
      const different=fields.rtsp_username||fields.rtsp_password;
      const data={name:fields.name.trim(),...selection(),
        username:different?fields.rtsp_username:credentials.username,
        password:different?fields.rtsp_password:credentials.password,
        audio:form.elements.audio?.checked};
      return save(form,data,device,async()=>{
        const fresh=await readProfiles(result.source,credentials,device,form,true);
        if(!fresh||!active()||!pane.contains(form))return;
        if(fresh.source!==result.source||fresh.host!==result.host)
          throw Object.assign(Error(),{code:'device_changed'});
        // Never apply old array positions to a new catalog. Stream URLs
        // stay on the recorder. Match the opaque references and format.
        const indices=profiles.map(old=>fresh.profiles.findIndex(s=>
          old.profile_ref&&s.profile_ref===old.profile_ref&&s.width===old.width&&
          s.height===old.height&&s.video_codec===old.video_codec&&s.audio_codec===old.audio_codec&&s.name===old.name));
        ticket=fresh.ticket;
        positions=indices;
        if(indices.length!==fresh.profiles.length||indices.includes(-1)||new Set(indices).size!==indices.length){
          chooseProfiles(fresh,credentials,device,{...selection(),fields,audio:data.audio});
          return;
        }
        return {...data,...selection()};
      });
    };
  }

  async function save(form,data,device,renew) {
    const submit=$('.primary',form),msg=$('.result',form),label=submit.textContent;
    if(submit.disabled)return;
    const locked=$$('button:not(:disabled),input:not(:disabled),select:not(:disabled)',root);
    locked.forEach(el=>el.disabled=true);submit.textContent=t('Verifying…','Verificando…');
    msg.className='result';msg.textContent='';
    try{
      const path=existing?'cameras/'+existing.id+'/streams':'cameras';
      let response;
      try{response=await api(path,data);}
      catch(error){
        // Only this explicit server rejection precedes validation and a
        // database write. Never replay a timeout or an ambiguous failure.
        if(error.code!=='expired'||!renew||!active()||!pane.contains(form))throw error;
        const updated=await renew();
        if(!updated||!active()||!pane.contains(form))return;
        response=await api(path,updated);
      }
      if(active()&&device&&!existing&&available.some(d=>!d.existing_id&&d!==device)){
        locked.forEach(el=>el.disabled=false);
        search();
      }else if(active())modal.close();
      ui.primary=response.id;
      ui.mode='grid';ui.seek=ui.end=null;ui.playing=false;
      await refresh(true);if(!active())toast(saved());
    }catch(error){
      msg.className='result error';
      msg.textContent=(error.stream==='sub'?t('Secondary stream · ','Flujo secundario · '):'')+setupError(error);
    }finally{
      locked.forEach(el=>el.disabled=false);submit.textContent=label;
    }
  }
  if(existing&&['aqara','rtsp'].includes(existing.streams?.source))manual();else search();
}
