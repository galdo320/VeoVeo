'use strict';

// The recorder checks the configured release channel. Only an administrator
// receives the available version in state. Never poll GitHub from a viewer.
let deferredUpdate='';
function refreshUpdateNotice(){
  const notice=$('#updateNotice');
  if(!notice)return;
  const version=state?.update_available;
  const [later,until]=(pref('updateLater')||deferredUpdate).split('|');
  const show=!demo&&authenticated&&version&&version!==state.version&&
    !(version===later&&Number(until)>now());
  if(!show){
    notice.hidden=true;
    return;
  }
  if(notice.dataset.version!==version){
    notice.dataset.version=version;
    notice.innerHTML=`${icon('download',22)}
      <div><strong>${esc(t('VeoVeo '+version+' is available','VeoVeo '+version+' está disponible'))}</strong>
        <p>${t('Install now? Recording will pause briefly.','¿Instalar ahora? La grabación se pausará brevemente.')}</p></div>
      <div class="row">
        ${pill('laterUpdate:'+version,t('Later','Más tarde'),'','btn')}
        ${pill('reviewUpdate:'+version,t('Install now','Instalar ahora'),'','btn primary')}
      </div>`;
  }
  notice.hidden=false;
}
function deferUpdate(version){
  if(!authenticated||version!==state?.update_available)return;
  deferredUpdate=version+'|'+(now()+day);
  pref('updateLater',deferredUpdate);
  refreshUpdateNotice();
  toast(t('Reminder in 24 hours. You can update sooner in Settings.',
    'Te avisaremos en 24 horas. Puedes actualizar antes en Ajustes.'));
}
window.addEventListener('storage',event=>{
  if(event.key==='veoveo.updateLater'){
    deferredUpdate=event.newValue||'';
    refreshUpdateNotice();
  }
});

function openUpdates(offeredVersion='') {
  if(demo)return;
  popup(t('Updates','Actualizaciones'),`<section id="updates" class="form">
    <div class="updateBanner" role="status" aria-atomic="true"></div>
    <div class="error" role="alert"></div>
    <div id="updateActions" class="form"></div>
  </section>`);
  const root=$('#updates'),banner=$('.updateBanner',root),error=$('.error',root),actions=$('#updateActions');
  const active=()=>root.isConnected&&modal.open;
  const openedVersion=state.version;
  let status={current:openedVersion},source={},retries=0;
  const errors={
    invalid_source:t('Check the repository name and the 64 hexadecimal digits of the fingerprint.','Verifica el nombre del repositorio y los 64 dígitos hexadecimales de la huella.'),
    unavailable:t('Could not reach GitHub. Check the recorder’s internet connection and try again.','No se pudo conectar a GitHub. Verifica la conexión del grabador e inténtalo de nuevo.'),
    no_release:t('No compatible public release found on this channel.','No hay una versión compatible en este canal.'),
    invalid_release:t('The release package is incomplete or invalid. Contact the publisher.','El paquete está incompleto o dañado. Contacta al desarrollador.'),
    version_changed:t('The release changed. Check for updates again.','La versión cambió. Vuelve a buscar actualizaciones.'),
    untrusted_key:t('The signing key does not match your trusted fingerprint. Installation stopped.','La clave de firma no coincide con la huella guardada. Se detuvo la instalación.'),
    bad_signature:t('VeoVeo could not verify the signature. Installation stopped.','VeoVeo no pudo verificar la firma. Se detuvo la instalación.'),
    incompatible:t('This release requires a new server installation package. See the release notes.','Esta versión requiere un nuevo instalador del servidor. Consulta las notas de la versión.'),
    storage_error:t('Check available storage and write permissions on the recorder.','Verifica el espacio y los permisos de escritura del grabador.'),
    verification_unavailable:t('Signature verification is unavailable. Check the updater installation.','No se pueden verificar las firmas. Revisa la instalación del actualizador.'),
    health_failed:t('One or more services failed to start. VeoVeo reverted to the last working version.','Uno o más servicios no iniciaron. VeoVeo volvió a la última versión que funcionaba.'),
    interrupted:t('The update was interrupted. VeoVeo reverted to the last working version.','La actualización se interrumpió. VeoVeo volvió a la última versión que funcionaba.'),
    backup_failed:t('The settings backup failed. Check available storage and try again.','Falló el respaldo de la configuración. Verifica el espacio e inténtalo de nuevo.'),
    not_ready:t('Some services are still starting. Wait a moment and try again.','Algunos servicios aún están iniciando. Espera un momento e inténtalo de nuevo.'),
    busy:t('Another update is in progress. Reconnect to see its status.','Hay otra actualización en curso. Vuelve a conectarte para ver su estado.')
  };
  const button=(action,label,symbol='',primary=false)=>`<button type="button" class="btn${primary?' primary':''}" data-update="${action}">${symbol?icon(symbol,17):''}${esc(label)}</button>`;
  const keyInfo=({repo,fingerprint})=>`<div class="updateKey"><strong>${esc(repo)}</strong>
    <small>${t('Public key fingerprint','Huella de la clave pública')} · SHA-256</small>
    <code>${esc(fingerprint)}</code></div>`;
  const message=(title,symbol='download',tone='')=>{
    banner.className='updateBanner '+tone;
    banner.innerHTML=`<span>${symbol?icon(symbol,23):'<i class="spinner"></i>'}</span>
      <div><small>VeoVeo ${esc(status.current)}</small><strong>${esc(title)}</strong></div>`;
  };
  const show=html=>{
    error.textContent='';
    actions.innerHTML=html;
    modal.scrollTop=0;
  };
  const cancel=()=>button('cancel',t('Cancel','Cancelar'));
  const review=(confirm,text)=>`<div class="updateConfirm">${cancel()}${button(confirm,text,'',true)}</div>`;
  function setup(){
    message(t('Set up signed updates','Configura las actualizaciones firmadas'),'shield');
    show(`<form class="form" id="updateSource">
      <p>${t('Once a signed release is public, enter the GitHub repository and key fingerprint from a publisher you trust. You only need to do this once.','Cuando se publique una versión firmada, ingresa el repositorio de GitHub y la huella de la clave de un desarrollador de confianza. Solo tienes que hacerlo una vez.')}</p>
      <label>${t('GitHub repository','Repositorio de GitHub')}
        <input name="repo" required maxlength="160" value="${esc(source.repo)}" placeholder="${t('owner/repository','usuario/repositorio')}" spellcheck="false" autocapitalize="none" autocomplete="off"></label>
      <label>${t('Public key fingerprint','Huella de la clave pública')} · SHA-256
        <input name="fingerprint" required maxlength="110" value="${esc(source.fingerprint)}" placeholder="${t('Paste the 64-digit fingerprint','Pega la huella de 64 dígitos')}" spellcheck="false" autocapitalize="none" autocomplete="off"></label>
      <button class="btn primary">${icon('shield-check',17)}${t('Review source','Revisar fuente')}</button></form>`);
    $('#updateSource').onsubmit=event=>{
      event.preventDefault();
      const fields=event.currentTarget.elements;
      const repo=fields.repo.value.trim().replace(/^https:\/\/github\.com\//i,'').replace(/\/$/,'');
      const fingerprint=fields.fingerprint.value.trim().replace(/[:\s]/g,'').toLowerCase();
      if(!/^[a-z\d](?:[a-z\d-]{0,37}[a-z\d])?\/[a-z\d_.-]{1,100}$/i.test(repo)||
         /(?:\/\.{1,2}|\.git)$/i.test(repo)||!/^[0-9a-f]{64}$/.test(fingerprint)){
        error.textContent=errors.invalid_source;
        return;
      }
      source={repo,fingerprint};
      message(t('Trust this publisher?','¿Confiar en este desarrollador?'),'shield');
      show(`${keyInfo(source)}
        <p>${t('Verify the fingerprint with the publisher. This key will authorize code that runs on your recorder. You can’t change it from this screen later.','Confirma la huella con el desarrollador. Esta clave autorizará el código que se ejecuta en tu grabador. No podrás cambiarla desde aquí.')}</p>
        ${review('configure',t('Trust and check','Confiar y buscar'))}`);
    };
  }
  function confirmSwitch(rollback){
    const version=rollback?status.previous:status.latest;
    message((rollback?t('Return to ','Volver a '):t('Install ','Instalar '))+version+'?',rollback?'rotate-ccw':'download');
    show(`<p>${t('VeoVeo will back up your settings and restart. Recording and live video will pause briefly. Saved recordings stay in place.','VeoVeo respaldará tu configuración y se reiniciará. La grabación y el video en vivo se pausarán brevemente. Se conservan las grabaciones guardadas.')}</p>
      ${rollback?`<p>${t('Only the app version changes. Your current settings stay active.','Solo cambia la versión de la app. Se mantiene tu configuración actual.')}</p>`:''}
      ${review(rollback?'rollback':'install',rollback?t('Return to ','Volver a ')+version:
        offeredVersion?t('Confirm installation','Confirmar instalación'):t('Install now','Instalar ahora'))}`);
  }
  function display(){
    const {phase,latest,previous,current,checked}=status;
    const pending={
      checking:t('Checking GitHub Releases…','Buscando en GitHub Releases…'),
      downloading:t('Downloading and verifying…','Descargando y verificando…'),
      restarting:t('Restarting services…','Reiniciando servicios…')
    };
    if(pending[phase]){
      message(pending[phase],'');
      show(`<p>${phase==='checking'?t('You choose when to install.','Tú eliges cuándo instalar.'):t('Keep the recorder powered on. This page will reconnect automatically.','Deja encendido el grabador. Esta página se reconectará automáticamente.')}</p>`);
      setTimeout(()=>request(),1500);
      return;
    }
    if(!status.repo){
      setup();
      if(phase==='failed')error.textContent=errors[status.error]||t('Could not verify this source. Check both fields and try again.','No se pudo verificar la fuente. Revisa ambos campos e inténtalo de nuevo.');
      return;
    }
    const available=phase==='available'&&latest;
    const title={
      available:t('Version '+latest+' available','Versión '+latest+' disponible'),
      updated:t('Update installed','Actualización instalada'),
      rolled_back:t('Previous version restored','Versión anterior restaurada'),
      current:t('Up to date','Estás al día'),
      failed:t('Update unsuccessful','No se pudo actualizar')
    };
    if(phase==='failed')message(title.failed,'circle-alert','problem');
    else if(available||!title[phase])message(title[phase]||t('Ready to check','Todo listo para buscar'));
    else message(title[phase],'circle-check','success');
    if(['updated','rolled_back'].includes(phase)&&current!==openedVersion){
      show(`<p>${t('Reloading VeoVeo…','Recargando VeoVeo…')}</p>`);
      setTimeout(()=>{if(active())location.reload();},1100);
      return;
    }
    const channelInfo=status.channel==='preview'?
      '<p class="updateTrack">'+icon('flask-conical',16)+t('Preview channel · Includes test releases. Choose when to install.','Canal preliminar · Incluye versiones de prueba. Elige cuándo instalar.')+'</p>':'';
    const when=checked?recorderLabel(checked*1000,{dateStyle:'medium',timeStyle:'short'}):'';
    show(`${channelInfo}${available?button('review',t('Install ','Instalar ')+latest,'download',true):''}
      ${button('check',t('Check for updates','Buscar actualizaciones'),'refresh-cw',!available)}
      ${when?`<p>${t('Last checked','Última búsqueda')} · ${esc(when)}</p>`:''}
      <details><summary>${icon('shield-check',17)}${t('Trusted source','Fuente de confianza')}${icon('chevron-down',15)}</summary>${keyInfo(status)}</details>
      ${previous&&previous!==current?button('return',t('Return to ','Volver a ')+previous,'rotate-ccw'):''}`);
    if(phase==='failed')error.textContent=errors[status.error]||t('Check the update service and try again.','Revisa el servicio de actualización e inténtalo de nuevo.');
  }
  async function request(body,reviewVersion=''){
    if(!active())return;
    // A dropped POST can mean the web service is already restarting. Only
    // retry status reads so neither installation nor rollback is submitted twice.
    if(body){
      message(t('Preparing…','Preparando…'),'');
      show('');
    }
    try{
      const result=await api('updates',body);
      if(!active())return;
      status=result;
      retries=0;
      // An old tab may be showing a release that another administrator
      // already installed or replaced. Only confirm the version clicked.
      if(reviewVersion&&status.phase==='available'&&status.repo&&
         status.current===openedVersion&&status.latest===reviewVersion)return confirmSwitch(false);
      display();
    }catch(err){
      if(!active())return;
      const code=err.code||err.error;
      const changing=['install','rollback'].includes(body?.action)||['checking','downloading','restarting'].includes(status.phase)||retries;
      if(changing&&!(body&&code)&&++retries<=12){
        message(t('Reconnecting…','Reconectando…'),'');
        show('');
        setTimeout(()=>request(),Math.min(5000,1500*retries));
        return;
      }
      retries=0;
      if(body?.action==='configure'&&errors[code])setup();
      else{
        message(t('Check update status','Verifica el estado'),'circle-alert','problem');
        show(button('retry',t('Reconnect','Reconectar'),'refresh-cw',true));
      }
      error.textContent=errors[code]||t('Could not contact the update service. Check your connection and try again.','No se pudo contactar al servicio de actualización. Verifica la conexión e inténtalo de nuevo.');
    }
  }
  actions.onclick=event=>{
    switch(event.target.closest('[data-update]')?.dataset.update){
      case 'retry':return request();
      case 'configure':return request({action:'configure',...source});
      case 'check':return request({action:'check'});
      case 'review':return confirmSwitch(false);
      case 'return':return confirmSwitch(true);
      case 'cancel':return display();
      case 'install':return request({action:'install',version:status.latest});
      case 'rollback':return request({action:'rollback',version:status.previous});
    }
  };
  message(t('Loading…','Cargando…'),'');
  request(undefined,offeredVersion);
}
