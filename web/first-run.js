'use strict';

// The setup code and passwords only live in these fields and the one POST.
// Use the normal recorder session as soon as the account has been created.
function firstRunView(){
  const title=t('Set up VeoVeo','Configura VeoVeo');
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
  app.innerHTML=`<section class="claimShell">
    <div class="row spread claimBrand">${brand()}${language()}</div>
    <div class="claimCard">
      <section class="claimGuide">
        <div class="claimArt" aria-hidden="true">${icon('server',48)}<span>${icon('shield-check',22)}</span></div>
        <h1>${title}</h1>
        <p>${t('Open this file in your installation folder and copy the one-time code.',
          'Abre este archivo en la carpeta de instalación y copia el código de un solo uso.')}</p>
        <div class="claimPath">${icon('folder-open',18)}<code>setup/<wbr>VeoVeo-Setup.txt</code></div>
        <small>${t('VeoVeo removes the file once you create the account.',
          'VeoVeo elimina el archivo cuando creas la cuenta.')}</small>
      </section>
      <form id="firstRun" class="form" method="post" novalidate>
        <div class="claimHeading"><h2>${t('Create your account','Crea tu cuenta')}</h2>
          <p>${t('Local administrator','Administrador local')} · <b>admin</b></p></div>
        ${secret('code',t('Setup code','Código de configuración'))}
        ${secret('password',t('New password','Nueva contraseña'),t('Use at least 12 characters.','Usa al menos 12 caracteres.'))}
        ${secret('confirm',t('Confirm password','Confirma la contraseña'))}
        <div class="error" role="alert"></div>
        <button class="btn primary" type="submit">${t('Create account','Crear cuenta')}${icon('arrow-right',18)}</button>
      </form>
    </div>
    <a href="?demo" class="link">${icon('flask-conical',16)}${t('Explore demo','Explorar la demo')}</a>
  </section>`;
  const form=$('#firstRun'),submit=$('.primary',form),error=$('.error',form);
  for(const button of $$('.claimField button',form)){
    button.onclick=()=>{
      const input=button.previousElementSibling, reveal=input.type==='password';
      input.type=reveal?'text':'password';
      button.setAttribute('aria-pressed',String(reveal));
      button.innerHTML=icon(reveal?'eye-off':'eye');
    };
  }
  const messages={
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
    if(!data.code.trim())return showError('code');
    if([...data.password.trim()].length<12||data.password.trim()===data.code.trim())return showError('password');
    if(data.password!==data.confirm)return showError('confirm');
    error.textContent='';
    const controls=$$('button,input',app);
    controls.forEach(control=>control.disabled=true);
    form.setAttribute('aria-busy','true');
    try{
      await api('setup',data);
      form.reset();
      needsSetup=false;
      await refresh(true);
    }catch(err){
      if(err.code==='closed'){
        form.reset();
        needsSetup=false;
        loginView();
        $('.error',app).textContent=t('Setup is complete. Sign in to continue.',
          'Ya se configuró la cuenta. Inicia sesión para continuar.');
      }else{
        controls.forEach(control=>control.disabled=false);
        form.removeAttribute('aria-busy');
        showError(err.code);
      }
    }
  };
}
