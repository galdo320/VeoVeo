'use strict';

// The console and HTTPS panel are separate trust boundaries. This sheet
// only explains how to open DSM. It never accepts a DSM password or code.
function dsmHelp(source){
  if(!source||demo)return;
  const root=source==='image'?'/app':'/updates/app-'+source;
  popup(t('Recover through DSM','Recuperar mediante DSM'),`<section id="dsmHelp" class="form">
    <p>${t('Sign in to DSM as an administrator. Confirm your identity there, including two-step verification if configured.',
      'Inicia sesión en DSM como administrador. Confirma allí tu identidad, incluida la verificación en dos pasos si está activada.')}</p>
    <ol>
      <li>${t('In Container Manager, open Container and select the VeoVeo web container.',
        'En Container Manager, abre Contenedor y selecciona el contenedor web de VeoVeo.')} <strong>veoveo-nvr-web-1</strong></li>
      <li>${t('Choose Action → Open terminal. Create a shell and run this command.',
        'Elige Acción → Abrir terminal. Crea una consola y ejecuta este comando.')}</li>
    </ol>
    <div class="claimPath"><code dir="ltr">python3 -IB ${esc(root)}/nvr/dsm_recovery.py</code></div>
    <p>${t('Type RESET in the terminal. Enter a new VeoVeo password twice. Nothing appears while you type.',
      'Escribe RESET en la terminal. Ingresa dos veces una nueva contraseña de VeoVeo. No se verá mientras escribes.')}</p>
    <small>${t('This signs out all viewers, removes passkeys and replaces the recovery file. Sign in and save the new file. Recording continues.',
      'Se cerrarán las sesiones, se retirarán las passkeys y se reemplazará el archivo de recuperación. Vuelve a entrar y guarda el nuevo archivo. La grabación continúa.')}</small>
    <button type="button" class="btn" data-do="close">${t('Done','Listo')}</button>
  </section>`);
}

function httpsOptions(dns,enabled,button){
  const title=t('HTTPS and passkeys','HTTPS y passkeys');
  if(!dns||!/^([a-z0-9-]+\.){2}ts\.net$/.test(dns))
    return `<details class="httpsHelp"><summary>${title}</summary>
      <p>${t('Enable MagicDNS and HTTPS certificates in your Tailscale DNS settings. Allow TCP 443 inside your tailnet.',
        'Activa MagicDNS y los certificados HTTPS en los ajustes DNS de Tailscale. Permite TCP 443 dentro de tu red Tailscale.')}</p></details>`;
  const address='https://'+dns+'/';
  return `<div class="form secureOptions">
    <strong>${title}</strong>
    ${enabled?`<a class="btn" href="${esc(address)}" rel="noreferrer noopener" target="_blank">${esc(address)}</a>
      <small>${t('Connect to Tailscale. Open this address, sign in and choose Settings → Passkeys and recovery. The first certificate may take a moment.',
      'Conéctate a Tailscale. Abre esta dirección, entra y elige Ajustes → Passkeys y recuperación. El primer certificado puede tardar.')}</small>
      ${button('https_off',t('Disable HTTPS','Desactivar HTTPS'))}`:
    `<small>${t('The certificate name will appear in public transparency logs. Your panel stays private. Choose a neutral name first.',
      'El nombre del certificado aparecerá en registros públicos de transparencia. Tu panel seguirá privado. Elige antes un nombre neutro.')}</small>
      <code>${esc(dns)}</code>${button('https_on',t('Enable private HTTPS','Activar HTTPS privado'))}`}
  </div>`;
}

function canUsePasskey(){
  return location.protocol==='https:'&&window.isSecureContext&&!!window.PublicKeyCredential&&!!navigator.credentials;
}

function keyBytes(value){
  const text=value.replace(/-/g,'+').replace(/_/g,'/');
  return Uint8Array.from(atob(text.padEnd(Math.ceil(text.length/4)*4,'=')),c=>c.charCodeAt(0));
}
function keyText(buffer){
  return btoa(Array.from(new Uint8Array(buffer),v=>String.fromCharCode(v)).join(''))
    .replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/,'');
}

async function passkeyCeremony(action,fields,active){
  const {publicKey}=await api('passkeys',{action,...fields});
  if(!active())return;
  publicKey.challenge=keyBytes(publicKey.challenge);
  if(publicKey.user)publicKey.user.id=keyBytes(publicKey.user.id);
  for(const item of publicKey.excludeCredentials||[])item.id=keyBytes(item.id);
  const register=action==='register';
  const key=register?await navigator.credentials.create({publicKey}):await navigator.credentials.get({publicKey});
  if(!active())return;
  if(!key)throw Error('Cancelled');
  const response={clientDataJSON:keyText(key.response.clientDataJSON)};
  if(register){
    response.attestationObject=keyText(key.response.attestationObject);
    response.transports=key.response.getTransports?.()||[];
  }else{
    response.authenticatorData=keyText(key.response.authenticatorData);
    response.signature=keyText(key.response.signature);
    response.userHandle=key.response.userHandle?keyText(key.response.userHandle):null;
  }
  return api('passkeys',{action:action+'-finish',credential:{
    rawId:keyText(key.rawId),id:key.id,type:key.type,response,clientExtensionResults:key.getClientExtensionResults()
  }});
}

function accessError(err){
  if(err.code==='current')return t('Check your VeoVeo password.','Verifica tu contraseña de VeoVeo.');
  if(err.code==='expired')return t('The request expired. Please try again.','La solicitud venció. Inténtalo otra vez.');
  if(err.code==='limit'||err.name==='InvalidStateError')return t('This passkey already exists or the list is full.','La passkey ya existe o la lista está llena.');
  if(err.name==='NotAllowedError')return t('No passkey selected. Use your password or try again.','No se seleccionó una passkey. Usa la contraseña o inténtalo otra vez.');
  return t('Could not verify this passkey. Try again or use your password.','No se pudo verificar la passkey. Inténtalo otra vez o usa tu contraseña.');
}

async function passkeyLogin(){
  const form=$('#login');
  if(!form||form.hasAttribute('aria-busy'))return;
  form.setAttribute('aria-busy','true');
  const buttons=$$('button',form);
  buttons.forEach(b=>b.disabled=true);
  $('.error',form).textContent='';
  try{
    if(await passkeyCeremony('login',{},()=>form.isConnected)){
      recoverySkipped=false;
      await refresh(true);
    }
  }catch(err){
    $('.error',form).textContent=accessError(err);
  }finally{
    buttons.forEach(b=>b.disabled=false);
    form.removeAttribute('aria-busy');
  }
}

async function accessSettings(me){
  popup(t('Passkeys and recovery','Passkeys y recuperación'),`<div id="accessPanel" class="form">
    <strong>${t('Sign in with a passkey','Entrar con passkey')}</strong>
    <p>${me.passkeys?t('Use Face ID, Touch ID or your device unlock method. Use this same private address on all your devices.',
        'Usa Face ID, Touch ID o el desbloqueo de tu dispositivo. Usa esta misma dirección privada en todos tus dispositivos.'):
        t('To set up passkeys, enable private HTTPS in Remote access and open the secure address with Tailscale connected.',
        'Para configurar passkeys, activa HTTPS privado en Acceso remoto y abre la dirección segura con Tailscale conectado.')}</p>
    ${me.passkeys?`<div class="keyList form" aria-live="polite"></div>`:`<button id="goRemote" class="btn primary">${t('Remote access','Acceso remoto')}</button>`}
    ${me.dsm_console?`<button id="howDSM" class="btn">${t('Recover through DSM','Recuperar mediante DSM')}</button>`:''}
    <button class="link" data-do="settings">${t('Back to Settings','Volver a Ajustes')}</button>
  </div>`);
  const root=$('#accessPanel');
  if(me.dsm_console)$('#howDSM').onclick=()=>dsmHelp(me.dsm_console);
  if(!me.passkeys){$('#goRemote').onclick=openRemoteAccess;return;}
  const list=$('.keyList',root);
  list.textContent=t('Loading…','Cargando…');
  try{
    const {keys}=await api('passkeys',{action:'list'});
    if(!root.isConnected)return;
    list.innerHTML=keys.map((k,i)=>`<div class="keyRow">
      <div><strong>${esc(k.name)}</strong><small>${esc(k.host)} · ${esc(new Date(k.created).toLocaleDateString())}</small></div>
      <button type="button" class="link" data-remove="${i}">${t('Remove','Eliminar')}</button></div>`).join('')||
      `<small>${t('No passkeys yet.','Aún no hay passkeys.')}</small>`;
    $$('[data-remove]',list).forEach(b=>b.onclick=()=>editPasskey(me,keys[+b.dataset.remove]));
    if(canUsePasskey()){
      if(keys.length<10)list.insertAdjacentHTML('beforeend',`<button id="addPasskey" class="btn primary">${t('Add passkey','Agregar passkey')}</button>`);
      if($('#addPasskey'))$('#addPasskey').onclick=()=>editPasskey(me);
    }else list.insertAdjacentHTML('beforeend',`<p>${t('Use a browser that supports passkeys.','Usa un navegador compatible con passkeys.')}</p>`);
  }catch{list.textContent=t('Could not load passkeys.','No se pudieron cargar las passkeys.');}
}

function editPasskey(me,key){
  const title=key?t('Remove passkey','Eliminar passkey'):t('Add passkey','Agregar passkey');
  popup(title,`<form method="post" id="keyForm" class="form">
    ${key?`<p>${esc(key.name)} · ${t('This will sign out all devices.','Se cerrarán todas las sesiones.')}</p>`:
      `<label>${t('Name','Nombre')}<input name="label" required maxlength="48" autocomplete="off" placeholder="${t('My passkey','Mi passkey')}"></label>`}
    <label>${t('Current VeoVeo password','Contraseña actual de VeoVeo')}<input type="password" name="current" autocomplete="current-password" required></label>
    <div class="error" role="alert"></div>
    <div class="actions"><button class="btn" type="button">${t('Cancel','Cancelar')}</button><button type="submit" class="btn primary">${title}</button></div>
  </form>`);
  const form=$('#keyForm');
  form.querySelector('button[type=button]').onclick=()=>accessSettings(me);
  form.onsubmit=async e=>{
    e.preventDefault();
    if(form.hasAttribute('aria-busy'))return;
    form.setAttribute('aria-busy','true');
    $$('button',form).forEach(b=>b.disabled=true);
    const current=form.elements.current.value;
    form.elements.current.value='';
    $('.error',form).textContent='';
    try{
      if(key){
        await api('passkeys',{action:'remove',ref:key.ref,current});
        modal.close();await refresh(true);
      }else if(await passkeyCeremony('register',{current,name:form.elements.label.value.trim()},()=>modal.open&&form.isConnected)){
        if(modal.open&&form.isConnected)await accessSettings(me);
      }
    }catch(err){$('.error',form).textContent=accessError(err);}
    finally{form.removeAttribute('aria-busy');$$('button',form).forEach(b=>b.disabled=false);}
  };
}
