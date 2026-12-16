'use strict';

function openRemoteAccess(){
  if(demo)return;
  popup(t('Remote access','Acceso remoto'),`<section id="remoteAccess" class="form">
    <div class="updateBanner" role="status" aria-atomic="true"></div>
    <div class="remoteContent form"></div>
    <small class="remoteVersion" hidden></small>
    <button class="link" data-do="settings">${icon('arrow-left',16)}${t('Back to Settings','Volver a Ajustes')}</button>
  </section>`);
  modal.scrollTop=0;
  const root=$('#remoteAccess'),banner=$('.updateBanner',root),content=$('.remoteContent',root);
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
  const tips=`<div class="remoteGuide"><strong>${t('Watch on iPhone','Ver en el iPhone')}</strong>
    <p>${t('Connect Tailscale to the same private network on your iPhone. Open the address in Safari and sign in to VeoVeo.',
      'Conecta el iPhone a la misma red privada de Tailscale. Abre la dirección en Safari e inicia sesión en VeoVeo.')}</p>
    <p>${t('Choose the main stream with audio at 1520p if available. Tap a speaker to hear one camera at a time.',
      'Elige el flujo principal con audio a 1520p si está disponible. Toca el altavoz para escuchar una cámara a la vez.')}</p></div>`;
  let poll,revision=0;
  function show(title,symbol,body,tone=''){
    banner.className='updateBanner '+tone;
    banner.innerHTML=`<span>${symbol?icon(symbol,23):'<i class="spinner"></i>'}</span>
      <div><small>Tailscale</small><strong>${title}</strong></div>`;
    content.innerHTML=body;
  }
  function display({state,enabled,ip,url,error,library}){
    const version=$('.remoteVersion',root);
    version.hidden=!library||state==='unsupported';
    version.textContent=version.hidden?'':`tsnet ${library} · `+t('Updated with VeoVeo','Se actualiza con VeoVeo');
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
        <p>${t('Sign in to Tailscale to connect. Your network rules control who can reach the recorder. VeoVeo still requires its own sign-in.',
          'Inicia sesión en Tailscale para conectar. Las reglas de tu red controlan quién puede acceder al grabador. También debes iniciar sesión en VeoVeo.')}</p>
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
        <small role="status" hidden></small>${tips}
        <p>${t('Turning off access disconnects remote viewers. The recorder remembers its Tailscale identity.',
          'Al desactivar el acceso se interrumpen las conexiones remotas. El grabador conserva su identidad de Tailscale.')}</p>
        ${disconnect}`,'success');
      return;
    }
    const offline=state==='offline';
    const help=offline?t('Check the recorder’s connection to Tailscale. Local viewing and recording continue.',
      'Revisa la conexión del grabador a Tailscale. La vista local y la grabación continúan.'):
      (Object.hasOwn(errorMessages,error)?errorMessages[error]:errorMessages.start);
    show(offline?t('Offline','Sin conexión'):t('Could not connect','No se pudo conectar'),
      offline?'wifi-off':'circle-alert',`<p>${help}</p>${retry}${enabled?disconnect:''}`,'problem');
  }
  async function request(action){
    if(!active())return;
    clearTimeout(poll);
    const current=++revision;
    if(action||!root.dataset.state){
      delete root.dataset.state;
      show(t('Checking status…','Verificando estado…'),'','');
    }
    try{
      const status=await api('tailscale',action?{action}:undefined);
      if(!active()||revision!==current)return;
      // Keep selected text, screen reader focus and login links stable across status reads.
      if(root.dataset.state!==status.state||
         (status.state==='online'&&$('input',content)?.value!==`http://${status.ip}:8099/`)||
         (status.state==='login'&&$('a',content)?.href!==status.url)){
        display(status);
        root.dataset.state=status.state;
      }
      if(['downloading','starting','login','approval','offline','online'].includes(status.state)){
        poll=setTimeout(()=>request(),status.state==='online'?10000:2000);
      }
    }catch{
      if(!active()||revision!==current)return;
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
