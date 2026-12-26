'use strict';

const recoveryName='VeoVeo-Recovery.txt';
const recoveryFormat=/^[A-Za-z0-9_-]{43}\n$/;
const canSaveRecovery=()=>!demo&&authenticated&&state?.recovery_available===true;
let recoverySkipped=false;

function recoveryReminder(){
  if(!canSaveRecovery()||state.recovery_saved!==false||recoverySkipped)return '';
  return `<section id="recoveryReminder" aria-labelledby="recoveryTitle">
    ${icon('shield-check',24)}
    <div><strong id="recoveryTitle">${t('Save your recovery file','Guarda tu archivo de recuperación')}</strong>
      <p>${t('Keep a private copy in case you forget your password. You can also download it in Settings.',
        'Guarda una copia privada por si olvidas tu contraseña. También puedes descargarla en Ajustes.')}</p></div>
    <div class="row">${pill('recoveryFile',t('Save file','Guardar archivo'),'download')}
      ${pill('skipRecovery',t('Not now','Ahora no'),'','link')}</div>
  </section>`;
}

function skipRecovery(){
  recoverySkipped=true;
  $('#recoveryReminder')?.remove();
}

function openRecoveryDownload(){
  if(!canSaveRecovery())return;
  popup(t('Save recovery file','Guardar archivo de recuperación'),`
    <form id="recoveryDownload" class="form" method="post">
      <p id="fileHelp">${t('Anyone with this file can reset your VeoVeo password. Keep a private copy on a separate device.',
        'Quien tenga este archivo podrá cambiar tu contraseña de VeoVeo. Guarda una copia privada en otro equipo.')}</p>
      <div class="claimPath">${icon('shield-check',19)}<code>${recoveryName}</code></div>
      <label>${t('Current VeoVeo password','Contraseña actual de VeoVeo')}
        <input name="password" type="password" required autocomplete="current-password" aria-describedby="fileHelp"></label>
      <div class="error" role="alert"></div>
      <div class="actions">${pill('close',t('Cancel','Cancelar'))}
        <button class="btn primary" type="submit">${icon('download',16)}${t('Download','Descargar')}</button></div>
    </form>`);
  const form=$('#recoveryDownload'),field=form.elements.password,error=$('.error',form),submit=$('.primary',form);
  field.focus();
  field.oninput=()=>{field.removeAttribute('aria-invalid');error.textContent='';};
  form.onsubmit=async event=>{
    event.preventDefault();
    if(submit.disabled||!canSaveRecovery())return;
    error.textContent='';
    submit.disabled=field.disabled=true;
    form.setAttribute('aria-busy','true');
    try{
      const request=api('recovery-file',{password:field.value});
      field.value='';
      const file=await request;
      if(file.size!==44||!recoveryFormat.test(await file.text()))throw Error('Invalid file');
      if(!modal.open||!form.isConnected||!canSaveRecovery())return;
      const link=document.createElement('a');
      link.download=recoveryName;
      link.href=URL.createObjectURL(file);
      form.append(link);
      try{ link.click(); }
      finally{
        link.remove();
        setTimeout(()=>URL.revokeObjectURL(link.href),10000);
      }
      skipRecovery();
      modal.close();
      toast(state.mac_recorder?t('Choose where to save VeoVeo-Recovery.txt.','Elige dónde guardar VeoVeo-Recovery.txt.'):
        t('Check Downloads for VeoVeo-Recovery.txt.','Busca VeoVeo-Recovery.txt en Descargas.'));
    }catch(err){
      if(!modal.open||!form.isConnected)return;
      submit.disabled=field.disabled=false;
      form.removeAttribute('aria-busy');
      if(err.code==='password'){
        field.setAttribute('aria-invalid','true');
        error.textContent=t('Check your current VeoVeo password.','Verifica tu contraseña actual de VeoVeo.');
      }else if(err.code==='busy'){
        error.textContent=t('Wait a moment and try again.','Espera un momento e inténtalo de nuevo.');
      }else{
        error.textContent=t('Could not download the file. Try again from Settings.',
          'No se pudo descargar el archivo. Inténtalo de nuevo desde Ajustes.');
      }
      field.focus();
    }
  };
}

const usernameHelp=()=>t('Use 3–32 characters. Start with A–Z, a–z or 0–9. Dots, underscores and hyphens are also allowed after the first character.',
    'Usa de 3 a 32 caracteres. Empieza con A–Z, a–z o 0–9. Luego también puedes usar puntos, guiones y guiones bajos.');
const usernamePattern=/^[A-Za-z0-9][A-Za-z0-9_.-]{2,31}$/;

async function loadAccountButton(slot){
  try{
    const me=await api('me');
    if(!slot.isConnected||!authenticated||!modal.open||!me.admin||!me.user)return;
    if(!state.mac_recorder&&canLinkHere())slot.insertAdjacentHTML('beforebegin',
      pill('devices',t('Link a device','Vincular un dispositivo'),'monitor','btn primary'));
    slot.insertAdjacentHTML('beforebegin',pill('localAI',t('Local AI','IA local'),'scan-line'));
    if(!state.mac_recorder)slot.insertAdjacentHTML('beforebegin',pill('remoteAccess',t('Remote access','Acceso remoto'),'shield'));
    slot.insertAdjacentHTML('afterend',pill('account',t('Username and password','Usuario y contraseña'),'user'));
    slot.nextElementSibling.onclick=()=>openAccount(me.user);
    if(me.passkeys||me.dsm_console){
      slot.insertAdjacentHTML('beforebegin',pill('accessKeys',t('Passkeys and recovery','Passkeys y recuperación'),'shield-check'));
      slot.previousElementSibling.onclick=()=>accessSettings(me);
    }
    slot.remove();
  }catch{
    if(!slot.isConnected||!authenticated||!modal.open)return;
    slot.insertAdjacentHTML('afterend',pill('retryAccount',t('Retry loading account','Reintentar cargar cuenta'),'refresh-cw'));
    const retry=slot.nextElementSibling;
    retry.onclick=()=>{retry.remove();loadAccountButton(slot);};
  }
}

function openAccount(username){
  popup(t('Username and password','Usuario y contraseña'),`
    <form id="account" class="form" method="post" novalidate>
      <label>${t('Username','Usuario')}
        <input name="user" required minlength="3" maxlength="32" autocomplete="username" autocapitalize="off" spellcheck="false">
      </label>
      <label>${t('Current VeoVeo password','Contraseña actual de VeoVeo')}
        <input name="current" type="password" required autocomplete="current-password">
      </label>
      <label>${t('New password','Nueva contraseña')}
        <input name="password" type="password" maxlength="256" autocomplete="new-password" aria-describedby="newPasswordHint">
        <small id="newPasswordHint">${t('Use at least 12 characters. Leave both new password fields blank to keep your current password.',
          'Usa al menos 12 caracteres. Deja en blanco los dos campos de contraseña nueva para conservar la actual.')}</small>
      </label>
      <label>${t('Confirm new password','Confirma la nueva contraseña')}
        <input name="confirm" type="password" maxlength="256" autocomplete="new-password">
      </label>
      <p>${t('Saving signs you out everywhere and removes registered passkeys.','Al guardar, se cerrarán tus sesiones y se eliminarán las passkeys registradas.')}</p>
      <div class="error" role="alert"></div>
      <div class="actions">${pill('settings',t('Cancel','Cancelar'))}
        <button class="btn primary" type="submit">${t('Save changes','Guardar cambios')}</button>
      </div>
    </form>`);
  const form=$('#account'),error=$('.error',form),submit=$('.primary',form);
  form.elements.user.value=username;
  const messages={
    user:usernameHelp(),
    current:t('Check your current VeoVeo password.','Verifica tu contraseña actual de VeoVeo.'),
    password:t('Choose a different password with at least 12 characters.','Elige otra contraseña con al menos 12 caracteres.'),
    confirm:t('The passwords do not match.','Las contraseñas no coinciden.'),
    unchanged:t('Change your username or password before saving.','Cambia el usuario o la contraseña antes de guardar.'),
    admin:t('Only an administrator can change this account.','Solo un administrador puede cambiar esta cuenta.'),
    busy:t('Wait a moment and try again.','Espera un momento e inténtalo de nuevo.'),
    storage:t('Check available storage on the recorder and try again.','Revisa el espacio disponible en el grabador e inténtalo de nuevo.')
  };
  function showError(code){
    error.textContent=messages[code]||t('Could not update the account. Try again.','No se pudo actualizar la cuenta. Inténtalo de nuevo.');
    const field=form.elements.namedItem(code);
    if(field){
      field.setAttribute('aria-invalid','true');
      field.focus();
    }
  }
  form.oninput=()=>{
    error.textContent='';
    for(const field of $$('[aria-invalid]',form))field.removeAttribute('aria-invalid');
  };
  form.onsubmit=async event=>{
    event.preventDefault();
    if(submit.disabled||!authenticated)return;
    const data=Object.fromEntries(new FormData(form));
    data.user=data.user.trim();
    if(!usernamePattern.test(data.user))return showError('user');
    if(!data.current)return showError('current');
    if(data.password&&([...data.password.trim()].length<12||data.password===data.current))return showError('password');
    if(data.password!==data.confirm)return showError('confirm');
    if(data.user===username&&!data.password)return showError('unchanged');
    const controls=$$('input,button',form);
    controls.forEach(el=>el.disabled=true);
    form.setAttribute('aria-busy','true');
    try{
      const request=api('account',data);
      form.elements.current.value='';
      await request;
      ++requestId;
      authenticated=false;
      state=null;
      events=[];
      if(modal.open)modal.close();
      loginView({updatedUser:data.user});
    }catch(err){
      if(!authenticated||!form.isConnected||!modal.open)return;
      controls.forEach(el=>el.disabled=false);
      form.removeAttribute('aria-busy');
      showError(err.code);
    }
  };
}

// Keep the setup code, recovery file and passwords out of persistent browser storage.
function firstRunView(recover=false){
  const title=recover?t('Recover your account','Recupera tu cuenta'):t('Set up VeoVeo','Configura VeoVeo');
  document.title='VeoVeo · '+title;
  app.className='auth firstRun';
  function secret(name,label,hint){
    const setup=name==='code';
    return `<div class="claimField">
      <label for="claim-${name}">${label}</label>
      <div>
        <input id="claim-${name}" name="${name}" type="password" required maxlength="${setup?64:256}"
          ${setup?'autocomplete="off"':'minlength="12" autocomplete="new-password"'}
          ${hint?'aria-describedby="passwordHelp"':''} autocapitalize="off" spellcheck="false">
        <button class="icon" type="button" aria-controls="claim-${name}" aria-pressed="false"
          aria-label="${t('Show','Mostrar')} · ${label}">${icon('eye')}</button>
      </div>${hint?`<small id="passwordHelp">${hint}</small>`:''}
    </div>`;
  }
  const guide=recover?`
        <p>${t('Choose the private recovery file you previously downloaded from VeoVeo. Check your Downloads folder or the place you saved it.',
          'Elige el archivo privado de recuperación que descargaste de VeoVeo. Busca en Descargas o donde lo guardaste.')}</p>
        <div class="claimPath">${icon('folder-open',18)}<code>${recoveryName}</code></div>
        <small>${t('VeoVeo will sign you out on all devices, remove passkeys and replace this file. Sign in again to download the new file. Your cameras and recordings stay in place.',
          'VeoVeo cerrará tus sesiones, eliminará las passkeys y reemplazará el archivo. Vuelve a iniciar sesión para descargar el nuevo. Conservarás tus cámaras y grabaciones.')}</small>`:`
        <p>${t('Open this file in your installation folder and copy the one-time code.',
          'Abre este archivo en la carpeta de instalación y copia el código de un solo uso.')}</p>
        <div class="claimPath">${icon('folder-open',18)}<code>setup/<wbr>VeoVeo-Setup.txt</code></div>
        <small>${t('VeoVeo removes the file once you create the account.',
          'VeoVeo elimina el archivo cuando creas la cuenta.')}</small>`;
  const identity=recover?`
        <div class="claimHeading"><h2>${t('Reset sign-in details','Cambia tus datos de acceso')}</h2></div>
        <label for="claim-recovery">${t('Recovery file','Archivo de recuperación')}
          <span class="claimPicker">${icon('folder-open')}
            <span id="fileName">${t('Choose file','Seleccionar archivo')}</span>
            <input type="file" id="claim-recovery" name="recovery" required accept=".txt,text/plain">
          </span>
        </label>
        <div class="claimField">
          <label for="claim-user">${t('New username','Nuevo usuario')}</label>
          <div><input id="claim-user" name="user" required minlength="3" maxlength="32" autocomplete="username"
            autocapitalize="off" spellcheck="false" aria-describedby="usernameHelp"></div>
          <small id="usernameHelp">${usernameHelp()}</small>
        </div>`:`
        <div class="claimHeading"><h2>${t('Create your account','Crea tu cuenta')}</h2>
          <p>${t('Local administrator','Administrador local')} · <b>admin</b></p></div>
        ${secret('code',t('Setup code','Código de configuración'))}`;
  app.innerHTML=`<section class="claimShell">
    <div class="row spread claimBrand">${brand()}<div class="row">${themeButton()}${language()}</div></div>
    <div class="claimCard">
      <section class="claimGuide">
        <div class="claimArt" aria-hidden="true">${icon('server',48)}<span>${icon('shield-check',22)}</span></div>
        <h1 tabindex="-1">${title}</h1>
        ${guide}
      </section>
      <form id="${recover?'recover':'firstRun'}" class="form" method="post" novalidate>
        ${identity}
        ${secret('password',t('New password','Nueva contraseña'),t('Use at least 12 characters.','Usa al menos 12 caracteres.'))}
        ${secret('confirm',t('Confirm password','Confirma la contraseña'))}
        <div class="error" role="alert"></div>
        ${recover?'':`<label class="row" id="gemmaOffer"><input type="checkbox" id="offerGemma">
          <span>${t('Set up Gemma after sign-up','Configurar Gemma al crear mi cuenta')}
            <small>${t('Optional local descriptions. Review the download first or choose later in Settings.',
              'Descripciones opcionales en tu grabador. Revisa la descarga primero o elige luego en Ajustes.')}</small></span></label>`}
        <button class="btn primary" type="submit">${recover?t('Save new details','Guardar nuevos datos'):t('Create account','Crear cuenta')}${icon('arrow-right',18)}</button>
      </form>
    </div>
    ${recover&&dsmConsole?`<button id="useDSM" type="button" class="link">${t('Recover through DSM','Recuperar mediante DSM')}</button>`:''}
    ${recover?`<button id="backToLogin" class="link" type="button">${icon('arrow-left',16)}${t('Back to sign in','Volver al inicio de sesión')}</button>`:
      `<a href="?demo" class="link">${icon('flask-conical',16)}${t('Explore demo','Explorar la demo')}</a>`}
  </section>`;
  const form=$('.claimCard form'),submit=$('.primary',form),error=$('.error',form);
  if(recover){
    $('.claimGuide h1').focus({preventScroll:true});
    const fileName=$('#fileName'),placeholder=fileName.textContent;
    form.onchange=()=>fileName.textContent=form.elements.recovery.files[0]?.name||placeholder;
    if($('#useDSM'))$('#useDSM').onclick=()=>dsmHelp(dsmConsole);
    $('#backToLogin').onclick=()=>{
      loginView();
      $('#forgotPassword').focus();
    };
  }
  for(const button of $$('.claimField button',form)){
    button.onclick=()=>{
      const input=button.previousElementSibling, reveal=input.type==='password';
      input.type=reveal?'text':'password';
      button.setAttribute('aria-pressed',String(reveal));
      button.innerHTML=icon(reveal?'eye-off':'eye');
    };
  }
  const messages={
    user:t('Choose a valid username.','Elige un nombre de usuario válido.'),
    recovery:t('Choose the latest VeoVeo-Recovery.txt file you downloaded.',
      'Selecciona el archivo VeoVeo-Recovery.txt más reciente que descargaste.'),
    generic:t('Could not reset this account. Check your connection and try again.',
      'No se pudo restablecer la cuenta. Revisa tu conexión e inténtalo de nuevo.'),
    code:t('Check the setup code in VeoVeo-Setup.txt.','Revisa el código en VeoVeo-Setup.txt.'),
    password:t('Choose a different password with at least 12 characters.',
      'Elige otra contraseña con al menos 12 caracteres.'),
    confirm:t('The passwords do not match.','Las contraseñas no coinciden.'),
    file:t('Check the setup file and restart VeoVeo.','Revisa el archivo de configuración y reinicia VeoVeo.')
  };
  function showError(key){
    error.textContent=messages[key]||t('Could not reach the recorder. Try again.',
      'No se pudo conectar al grabador. Inténtalo de nuevo.');
    const field=form.elements.namedItem(key);
    if(field){
      field.setAttribute('aria-invalid','true');
      field.focus();
    }
  }
  form.oninput=()=>{
    error.textContent='';
    for(const input of $$('[aria-invalid]',form))input.removeAttribute('aria-invalid');
  };
  form.onsubmit=async event=>{
    event.preventDefault();
    if(submit.disabled)return;
    const data=Object.fromEntries(new FormData(form));
    if(recover){
      if(data.recovery.size!==44)return showError('recovery');
      if(!usernamePattern.test(data.user))return showError('user');
    }else if(!data.code.trim())return showError('code');
    if([...data.password.trim()].length<12||data.password.trim()===data.code?.trim())return showError('password');
    if(data.password!==data.confirm)return showError('confirm');
    error.textContent='';
    const controls=$$('button,input',app);
    controls.forEach(control=>control.disabled=true);
    form.setAttribute('aria-busy','true');
    try{
      if(recover){
        const text=await data.recovery.text().catch(()=>'');
        if(!recoveryFormat.test(text))throw {code:'recovery'};
        data.recovery=text.trim();
        const result=await api('recover',data);
        if(result.ok!==true)throw {code:'generic'};
        form.reset();
        return loginView({reset:true});
      }
      const configureGemma=$('#offerGemma',form)?.checked;
      await api('setup',data);
      form.reset();
      needsSetup=false;
      await refresh(true);
      if(configureGemma&&authenticated)openLocalAI();
    }catch(err){
      if(!recover&&err.code==='closed'){
        form.reset();
        needsSetup=false;
        loginView();
        $('.error',app).textContent=t('Setup is complete. Sign in to continue.',
          'Ya se configuró la cuenta. Inicia sesión para continuar.');
      }else{
        controls.forEach(control=>control.disabled=false);
        form.removeAttribute('aria-busy');
        showError(recover&&!['user','password','confirm','recovery'].includes(err.code)?'generic':err.code);
      }
    }
  };
}
