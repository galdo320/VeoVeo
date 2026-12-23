'use strict';

function openRemoteAccess(){
  if(demo)return;
  popup(t('Remote access','Acceso remoto'),`<section id="remoteAccess" class="form">
    <div class="updateBanner" role="status" aria-atomic="true"></div>
    <div class="remoteContent form"></div>
    <section class="remoteUpdates remoteGuide" aria-label="${t('Tailscale updates','Actualizaciones de Tailscale')}" hidden></section>
    <div class="remoteStop form" hidden></div>
    <button class="link" data-do="settings">${icon('arrow-left',16)}${t('Back to Settings','Volver a Ajustes')}</button>
  </section>`);
  modal.scrollTop=0;
  const root=$('#remoteAccess'),banner=$('.updateBanner',root),content=$('.remoteContent',root);
  const updates=$('.remoteUpdates',root),stop=$('.remoteStop',root);
  const active=()=>root.isConnected&&modal.open;
  const button=(action,text,primary=false)=>
    `<button type="button" class="btn${primary?' primary':''}" data-remote="${action}">${text}</button>`;
  const retry=button('retry',t('Try again','Reintentar'),true);
  const disconnect=button('disable',t('Turn off remote access','Desactivar acceso remoto'));
  const errorMessages={
    download:t('Check the recorder’s internet connection and try the download again.',
      'Verifica la conexión a internet del grabador e intenta descargar de nuevo.'),
    verify:t('VeoVeo could not verify the download. The component did not start.',
      'VeoVeo no pudo verificar la descarga. El componente no se inició.'),
    start:t('Tailscale could not start on this recorder. Try connecting again.',
      'Tailscale no pudo iniciarse en este grabador. Vuelve a intentar la conexión.'),
    timeout:t('The connection timed out. Try connecting again.',
      'Se agotó el tiempo de conexión. Intenta conectarte de nuevo.')
  };
  const tips=`<details class="remoteHelp"><summary>${t('Watch on iPhone','Ver en el iPhone')}${icon('chevron-down',16)}</summary>
    <p>${t('Connect Tailscale to the same private network on your iPhone. Open the address in Safari and sign in to VeoVeo.',
      'Conecta el iPhone a la misma red privada de Tailscale. Abre la dirección en Safari e inicia sesión en VeoVeo.')}</p>
    <p>${t('Choose the main stream with audio at 1520p if available. Tap a speaker to hear one camera at a time.',
      'Elige el flujo principal con audio a 1520p si está disponible. Toca el altavoz para escuchar una cámara a la vez.')}</p></details>`;
  let poll,revision=0;
  function show(title,symbol,body,tone=''){
    banner.className='updateBanner '+tone;
    banner.innerHTML=`<span>${symbol?icon(symbol,23):'<i class="spinner"></i>'}</span>
      <div><small>Tailscale</small><strong>${title}</strong></div>`;
    content.innerHTML=body;
    stop.hidden=true;
    stop.replaceChildren();
  }
  function component({state,enabled,library,update}){
    if(!enabled||!update||['remote','unsupported','off'].includes(state)){
      updates.hidden=true;
      updates.replaceChildren();
      return;
    }
    if(updates.hidden){
      updates.innerHTML=`<div class="row spread"><strong>${t('Tailscale updates','Actualizaciones de Tailscale')}</strong>
        <small class="remoteVersion"></small></div>
        <label class="row spread">${t('Automatic updates','Actualizaciones automáticas')}
          <input type="checkbox" role="switch" aria-describedby="remoteSchedule"></label>
        <p id="remoteSchedule"></p>
        <div class="remoteProgress" role="status" aria-atomic="true"></div>
        <small class="remoteChecked"></small>
        ${button('check',t('Check for updates','Buscar actualizaciones'))}`;
      updates.hidden=false;
      $('input',updates).onchange=e=>request(e.target.checked?'auto_on':'auto_off');
      $('button',updates).onclick=()=>request('check');
    }
    const {automatic,latest,checked}=update;
    const version=latest?'tsnet '+latest:'tsnet';
    const labels={
      idle:t('Ready to check','Todo listo para buscar'),
      checking:t('Checking for updates…','Buscando actualizaciones…'),
      current:t('Up to date','Al día'),
      pending:t(version+' is ready. Waiting for two minutes without remote activity.',
        version+' está listo. Se instalará tras dos minutos sin actividad remota.'),
      installing:t('Installing '+version+'…','Instalando '+version+'…'),
      rollback:t('The update failed. VeoVeo restored the previous version.',
        'La actualización falló. VeoVeo restauró la versión anterior.'),
      error:t('Could not update tsnet. Check your connection and try again.',
        'No se pudo actualizar tsnet. Verifica tu conexión e inténtalo de nuevo.'),
      paused:latest&&latest!==library?t(version+' is available',version+' está disponible'):
        t('Automatic updates are off','Actualizaciones automáticas desactivadas')
    };
    const phase=!automatic&&update.state==='pending'?'paused':
      Object.hasOwn(labels,update.state)?update.state:'idle';
    const busy=phase==='checking'||phase==='installing';
    const auto=$('input',updates),check=$('button',updates),progress=$('.remoteProgress',updates);
    updates.dataset.phase=phase;
    auto.checked=automatic;
    auto.disabled=busy;
    check.disabled=busy||phase==='pending';
    $('.remoteVersion',updates).textContent=library?'tsnet '+library:'';
    $('#remoteSchedule',updates).textContent=automatic?
      t('VeoVeo checks daily for stable versions and installs them when nobody is watching remotely. Recording continues.',
        'VeoVeo busca versiones estables cada día y las instala cuando nadie está viendo las cámaras a distancia. La grabación continúa.'):
      t('You can still check for updates. Turn this on to install them.',
        'Puedes buscar actualizaciones. Activa esta opción para instalarlas.');
    if(progress.textContent!==labels[phase])progress.textContent=labels[phase];
    const date=$('.remoteChecked',updates);
    date.hidden=!(checked>0&&Number.isFinite(new Date(checked*1000).getTime()));
    date.textContent=date.hidden?'':t('Last checked','Última búsqueda')+' · '+recorderLabel(checked*1000,{dateStyle:'medium',timeStyle:'short'});
  }
  function display({state,enabled,ip,url,error,dns,https}){
    if(state==='remote'){
      show(t('Connected via Tailscale','Conectado por Tailscale'),'shield-check',
        `<p>${t('To manage remote access, open VeoVeo on the recorder’s local network.',
          'Para administrar el acceso remoto, abre VeoVeo en la red local del grabador.')}</p>`,'success');
      return;
    }
    if(state==='unsupported'){
      show(t('Unavailable on this recorder','No disponible en este grabador'),'info',
        `<p>${t('This installation does not support the Tailscale component.',
          'Esta instalación no admite el componente de Tailscale.')}</p>`);
      return;
    }
    if(state==='off'){
      show(t('Remote access is off','Acceso remoto desactivado'),'shield',
        `<p>${t('Watch your cameras away from home. VeoVeo downloads and verifies a component from GitHub, then joins your Tailscale network as a separate device named VeoVeo.',
          'Mira tus cámaras fuera de casa. VeoVeo descarga y verifica un componente de GitHub y se une a tu red de Tailscale como un dispositivo aparte llamado VeoVeo.')}</p>
        <p>${t('Your network rules control who can reach the recorder. VeoVeo still requires its own sign-in.',
          'Las reglas de tu red controlan quién puede acceder al grabador. También debes iniciar sesión en VeoVeo.')}</p>
        <p>${t('Automatic updates for this component are on by default. You can turn them off here after enabling Tailscale.',
          'El componente se actualiza automáticamente de forma predeterminada. Puedes desactivar esta opción aquí tras activar Tailscale.')}</p>
        ${button('enable',t('Enable Tailscale','Activar Tailscale'),true)}`);
      return;
    }
    if(state==='downloading'||state==='starting'){
      show(state==='downloading'?t('Downloading and verifying…','Descargando y verificando…'):t('Connecting…','Conectando…'),'',
        `<p>${t('You can close this window and return to Remote access to check progress.',
          'Puedes cerrar esta ventana y regresar a Acceso remoto para ver el progreso.')}</p>${disconnect}`);
      return;
    }
    if(state==='approval'){
      show(t('Waiting for approval','En espera de aprobación'),'lock',
        `<p>${t('Ask your Tailscale administrator to approve the VeoVeo device. Your private address will appear here once approved.',
          'Pide al administrador de tu red de Tailscale que apruebe el dispositivo VeoVeo. Tu dirección privada aparecerá aquí cuando lo apruebe.')}</p>${disconnect}`);
      return;
    }
    // Render an ephemeral sign-in link only for the exact Tailscale login origin.
    if(state==='login'&&typeof url==='string'&&/^https:\/\/login\.tailscale\.com\/a\/[A-Za-z0-9_-]{1,256}$/.test(url)){
      show(t('Sign in to finish','Inicia sesión para terminar'),'lock',
        `<p>${t('Approve VeoVeo on the same Tailscale network as your iPhone. Return here to see your private address.',
          'Autoriza VeoVeo en la misma red de Tailscale que tu iPhone. Vuelve aquí para ver tu dirección privada.')}</p>
        <a class="btn primary" href="${esc(url)}" target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer">${t('Sign in to Tailscale','Iniciar sesión en Tailscale')}${icon('arrow-right',17)}</a>
        ${disconnect}`);
      return;
    }
    if(state==='online'&&typeof ip==='string'&&/^100\.\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(ip)&&
       ip.split('.').every((part,i)=>String(+part)===part&&+part<=255&&(i!==1||(+part>=64&&+part<=127)))){
      show(t('Remote access is on','Acceso remoto activado'),'shield-check',
        `<label>${t('Private address','Dirección privada')}
          <input readonly autocomplete="off" spellcheck="false" dir="ltr" value="http://${ip}:8099/"></label>
        ${button('copy',t('Copy address','Copiar dirección'),true)}
        <small role="status" hidden></small>
        ${httpsOptions(dns,https,button)}${tips}`,'success');
      stop.hidden=false;
      stop.innerHTML=`<p>${t('Turning off access disconnects remote viewers. The recorder remembers its Tailscale identity.',
          'Al desactivar el acceso se interrumpen las conexiones remotas. El grabador conserva su identidad de Tailscale.')}</p>
        ${disconnect}`;
      $('button',stop).onclick=()=>request('disable');
      return;
    }
    const offline=state==='offline';
    const help=offline?t('Check the recorder’s connection to Tailscale. Local viewing and recording continue.',
      'Revisa la conexión del grabador a Tailscale. La vista local y la grabación continúan.'):
      (Object.hasOwn(errorMessages,error)?errorMessages[error]:errorMessages.start);
    show(offline?t('Offline','Sin conexión'):t('Could not connect','No se pudo conectar'),
      offline?'wifi-off':'circle-alert',`<p>${help}</p>${retry}${enabled?disconnect:''}`,'problem');
  }
  async function request(action,dns){
    if(!active())return;
    clearTimeout(poll);
    const current=++revision;
    if(['auto_on','auto_off','check'].includes(action)){
      for(const control of $$('button,input',updates))control.disabled=true;
    }else if(action||!root.dataset.state){
      delete root.dataset.state;
      component({});
      show(t('Checking status…','Verificando estado…'),'','');
    }
    try{
      const status=await api('tailscale',action?{action,dns}:undefined);
      if(!active()||revision!==current)return;
      // Keep selected text, screen reader focus and login links stable across status reads.
      if(root.dataset.state!==status.state||root.dataset.secure!==JSON.stringify([status.dns,status.https])||
         (status.state==='online'&&$('input',content)?.value!==`http://${status.ip}:8099/`)||
         (status.state==='login'&&$('a',content)?.href!==status.url)){
        display(status);
        root.dataset.state=status.state;
        root.dataset.secure=JSON.stringify([status.dns,status.https]);
      }
      component(status);
      const progressing=['checking','installing','pending'].includes(status.update?.state);
      if(['downloading','starting','login','approval','offline','online'].includes(status.state)||(!updates.hidden&&progressing)){
        poll=setTimeout(()=>request(),status.state==='online'&&!progressing?10000:2000);
      }
    }catch{
      if(!active()||revision!==current)return;
      component({});
      show(t('Status unavailable','Estado no disponible'),'circle-alert',
        `<p>${t('Check your connection to the recorder and reload the status.',
          'Verifica la conexión al grabador y vuelve a consultar el estado.')}</p>
        ${button('refresh',t('Check status','Verificar estado'),true)}`,'problem');
      delete root.dataset.state;
    }
  }
  content.onclick=async event=>{
    const action=event.target.closest('[data-remote]')?.dataset.remote;
    if(!action)return;
    if(action==='https_on'&&!confirm(t('Request a public certificate for the displayed name? The name will be public. The panel stays on your tailnet.',
      '¿Solicitar un certificado para el nombre mostrado? El nombre será público. El panel seguirá en tu red Tailscale.')))return;
    if(action==='https_on')return request(action,JSON.parse(root.dataset.secure)[0]);
    if(action!=='copy')return request(action==='refresh'?undefined:action);
    const field=$('input',content),note=$('small',content);
    field.select();
    let copied=false;
    try{
      if(navigator.clipboard){await navigator.clipboard.writeText(field.value);copied=true;}
      else copied=document.execCommand('copy');
    }catch{}
    note.hidden=false;
    note.textContent=copied?t('Address copied','Dirección copiada'):
      t('Use Copy on the selected address.','Usa Copiar en la dirección seleccionada.');
  };
  request();
}
