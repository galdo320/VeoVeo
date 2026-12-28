'use strict';
// An address and a short-lived request number may appear on the display.
// The private polling secret stays in this page's closure. A scanned number
// only fills the owner's form. It never authorizes a screen on its own.
function canLinkHere(){
  const h=location.hostname.toLowerCase();
  if(location.protocol==='https:')return true;
  if(location.protocol!=='http:')return false;
  if(/^(?:localhost|(?:[a-z0-9-]{1,63}\.)+local|\[::1\]|\[f[cd][0-9a-f]{2}:[0-9a-f:]+\])$/.test(h))return true;
  const parts=h.split('.');
  if(parts.length!==4||!parts.every(x=>/^\d{1,3}$/.test(x)&&Number(x)<=255))return false;
  const [a,b]=parts.map(Number);
  return a===10||a===127||(a===192&&b===168)||(a===172&&b>=16&&b<=31)||(a===100&&b>=64&&b<=127);
}
const screenKind=kind=>({
  tv:'Apple TV',phone:t('Phone','Teléfono'),tablet:t('Tablet','Tableta'),
  mac:'Mac',browser:t('Browser','Navegador')
}[kind]||t('Display','Pantalla'));
const pairingCode=digits=>digits.slice(0,4)+' '+digits.slice(4);
const linkText=()=>t('Link a device','Vincular un dispositivo');
const lanCaution=()=>t('Use this local address only on a network you trust.',
                       'Usa esta dirección local solo en una red de confianza.');
function linkError(status){
  return status===429?t('Too many attempts. Try again in a minute.','Demasiados intentos. Inténtalo en un minuto.'):
    status===410?t('Code invalid, canceled or expired. Request a new one on the other screen.',
                   'El código no es válido, se canceló o venció. Pide otro en la otra pantalla.'):
    status===409?t('Check your session or remove an old screen and try again.',
                   'Verifica tu sesión o quita una pantalla anterior y vuelve a intentarlo.'):
    t('Could not reach your recorder. Check the address and connection.',
      'No se pudo conectar al grabador. Revisa la dirección y la conexión.');
}
// WebKit sends a null Origin for same-origin mode with no-referrer.
// Keep the exact Origin check, pin the URL here and refuse redirects.
async function screenRequest(payload){
  const abort=new AbortController(),timer=setTimeout(()=>abort.abort(),7000);
  try{
    const res=await fetch(new URL('/api/link',location.origin),{method:'POST',credentials:'same-origin',mode:'cors',redirect:'error',cache:'no-store',
      headers:{'Content-Type':'application/json'},body:JSON.stringify(payload),signal:abort.signal});
    if(!res.ok)throw Object.assign(new Error(),{status:res.status});
    const data=await res.json();
    if(data.ok!==true)throw new Error();
    return data;
  }finally{clearTimeout(timer);}
}
let scannedCode='';
function readLinkFragment(){
  const match=/^#link-([0-9]{8})$/.exec(location.hash);
  if(!demo&&match&&canLinkHere()){
    history.replaceState(null,'',location.pathname);
    scannedCode=match[1];
  }
}
function offerPendingScreen(){
  if(scannedCode&&authenticated&&!demo&&!state?.viewer&&!modal.open){
    const code=scannedCode;scannedCode='';
    linkedDevices(code);
  }
}
readLinkFragment();
window.addEventListener('hashchange',()=>{readLinkFragment();offerPendingScreen();});

async function linkHere(){
  popup(t('Use another device','Entrar con otro dispositivo'),`<div class="form linkPanel" id="waitingScreen">
    <p role="status">${t('Requesting a code…','Preparando un código…')}</p></div>`);
  const panel=$('#waitingScreen'), open=()=>panel.isConnected&&modal.open&&!authenticated;
  let request,done=false,closing=false,poll,ticker,end,tries=0;
  function finish(){
    clearTimeout(poll);clearInterval(ticker);
    modal.removeEventListener('close',finish);
    window.removeEventListener('pagehide',finish);
    closing=true;
    if(!done&&request) {
      const device=request.device;request=null;
      fetch(new URL('/api/link',location.origin),{method:'POST',credentials:'same-origin',mode:'cors',redirect:'error',keepalive:true,
        headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'cancel',device})}).catch(()=>{});
    }
  }
  function retry(err){
    if(open())panel.innerHTML=`<p role="alert">${linkError(err.status)}</p>${pill('linkHere',t('Get a new code','Pedir otro código'),'refresh-cw')}`;
    finish();
  }
  async function check(){
    if(!open()||closing)return finish();
    try{
      const info=await screenRequest({action:'poll',device:request.device});
      if(info.linked===true){
        done=true;finish();
        if(modal.open&&panel.isConnected)modal.close();
        return refresh(true);
      }
      if(info.pending!==true)return retry({status:410});
      tries=0;
    }catch(err){
      if(!open()||closing)return;
      if(err.status&&err.status!==429||++tries>3)return retry(err);
    }
    if(open()&&!closing)poll=setTimeout(check,tries?4000:2100);
  }
  modal.addEventListener('close',finish,{once:true});
  window.addEventListener('pagehide',finish,{once:true});
  try{
    const kind=/iPad/.test(navigator.userAgent)||navigator.platform==='MacIntel'&&navigator.maxTouchPoints>1?'tablet':
      /iPhone|Android.*Mobile/.test(navigator.userAgent)?'phone':/Mac/.test(navigator.platform)?'mac':'browser';
    request=await screenRequest({action:'start',kind});
    if(!open()||closing)return finish();
    if(!/^\d{8}$/.test(request.pin)||!(request.expires>0&&request.expires<=180)||!request.device)throw Error();
    end=Date.now()+1000*request.expires;
    const qr=screenQR(location.origin+'/#link-'+request.pin);
    panel.innerHTML=`<p>${t('On a device already signed in to VeoVeo, go to Settings → Link a device and enter this code.',
      'En un dispositivo donde ya entraste a VeoVeo, abre Ajustes → Vincular un dispositivo y escribe este código.')}</p>
      <div class="linkRequest">${qr}<div><strong class="pairDigits" dir="ltr">${pairingCode(request.pin)}</strong>
      <span class="linkCountdown" role="timer"></span></div></div>
      ${qr?`<p>${t('Or scan the QR code with your phone and confirm the device.','También puedes escanear el código con tu teléfono y confirmar el dispositivo.')}</p>`:''}
      <p class="screenAddress">${esc(location.host)}</p>
      ${location.protocol==='http:'?`<small>${lanCaution()}</small>`:''}
      ${pill('close',t('Cancel','Cancelar'),'x')}`;
    function tickLink(){
      if(!open()||closing)return finish();
      const seconds=Math.max(0,Math.ceil((end-Date.now())/1000));
      if(!seconds)return retry({status:410});
      $('.linkCountdown',panel).textContent=t('Expires in ','Vence en ')+Math.floor(seconds/60)+':'+pad(seconds%60);
    }
    tickLink();ticker=setInterval(tickLink,1000);
    poll=setTimeout(check,2100);
  }catch(err){retry(err);}
}

async function linkedDevices(prefill=''){
  const name=linkText();
  popup(name,`<div class="form linkPanel" id="devices">
    <form id="deviceForm" class="form">
      <p>${t('Open VeoVeo on the other screen. Choose this recorder, then select “Use another device”.',
             'Abre VeoVeo en la otra pantalla. Elige este grabador y luego “Entrar con otro dispositivo”.')}</p>
      <label>${t('Code on the other screen','Código de la otra pantalla')}
        <input id="linkPin" dir="ltr" inputmode="numeric" enterkeyhint="next" required autocomplete="off"
          maxlength="9" placeholder="0000 0000" pattern="[0-9]{4} ?[0-9]{4}" value="${esc(prefill)}"></label>
      <button class="btn primary" type="submit">${t('Check device','Verificar dispositivo')}</button>
    </form>
    <div class="error" role="alert"></div>
    <div class="screenList"></div>
  </div>`);
  const root=$('#devices'), form=$('#deviceForm'),error=$('.error',root),list=$('.screenList',root);
  const active=()=>root.isConnected&&modal.open&&authenticated;
  function showError(err){error.textContent=linkError(err.status);}
  async function updateList(){
    try{
      const {screens,discoverable}=await screenRequest({action:'list'});
      if(!active())return;
      list.innerHTML=`<div class="addressPanel">
        <strong>${t('Your recorder','Tu grabador')}</strong><p class="screenAddress">${esc(location.origin)}</p>
        ${typeof discoverable==='boolean'?`<label class="row spread">${t('Show on my home network','Mostrar en mi red local')}
          <input type="checkbox" role="switch" id="allowDiscovery" ${discoverable?'checked':''}></label>
          <small>${t('Displays a local address to nearby devices. Viewing still requires your approval or login.',
                    'Los equipos de tu red verán la dirección. Para ver las cámaras necesitan tu aprobación o iniciar sesión.')}</small>`:''}
        ${screenQR(location.origin+'/')?`<details><summary>${t('Open on a phone or tablet','Abrir en un teléfono o tableta')}</summary>
          ${screenQR(location.origin+'/')}<p>${t('Scan to open the sign-in page.','Escanea para abrir la página de acceso.')}</p></details>`:''}
      </div><h3>${t('Linked screens','Pantallas vinculadas')}</h3>
      ${screens.length?screens.map((item,i)=>`<div class="linkedRow"><div>
        <strong>${screenKind(item.kind)}</strong>
        <p>${esc(recorderLabel(item.created_ms,{dateStyle:'medium',timeStyle:'short'}))}</p>
        <small>${t('Expires ','Vence el ')}${esc(recorderLabel(item.expires_ms,{dateStyle:'medium',timeStyle:'short'}))}</small>
        </div><button type="button" data-unlink="${i}" class="btn">${t('Remove','Quitar')}</button></div>`).join(''):
        `<p>${t('No linked screens yet.','Todavía no hay pantallas vinculadas.')}</p>`}`;
      const toggle=$('#allowDiscovery',list);
      if(toggle)toggle.onchange=async()=>{
        toggle.disabled=true;
        try{await screenRequest({action:'visibility',enabled:toggle.checked});}
        catch(err){toggle.checked=!toggle.checked;showError(err);}
        finally{toggle.disabled=false;}
      };
      for(const btn of $$('[data-unlink]',list))btn.onclick=async()=>{
        const item=screens[Number(btn.dataset.unlink)];
        if(!confirm(t('Remove viewing access for this screen?','¿Quitar el acceso de esta pantalla?')))return;
        btn.disabled=true;
        try{await screenRequest({action:'revoke',id:item.id});await updateList();}
        catch(err){btn.disabled=false;showError(err);}
      };
    }catch(err){showError(err);}
  }
  form.onsubmit=async e=>{
    e.preventDefault();
    const pin=$('#linkPin',form).value.replace(' ','');
    if(!/^[0-9]{8}$/.test(pin)||form.hasAttribute('aria-busy'))return;
    form.setAttribute('aria-busy','true');$('button',form).disabled=true;
    try{
      const {kind,claim,secure}=await screenRequest({action:'check',pin});
      if(!active())return;
      error.textContent='';
      form.innerHTML=`<div class="linkConfirm">${icon('monitor',27)}
        <h3>${t('Is this your device?','¿Es tu dispositivo?')}</h3>
        <strong>${screenKind(kind)}</strong><strong class="pairDigits" dir="ltr">${pairingCode(pin)}</strong>
        <p>${t('Make sure both codes match. This screen can watch live video, listen, see activity and matching names, and save clips.',
          'Verifica que ambos códigos coincidan. Esta pantalla podrá ver video en vivo, escuchar, ver actividad y nombres identificados, y guardar clips.')}</p>
        <label for="screenLifetime">${t('Allow access for','Permitir acceso por')}</label>
        <select id="screenLifetime">
          <option value="900">15 ${t('minutes','minutos')}</option>
          <option value="3600">1 ${t('hour','hora')}</option>
          <option value="43200">12 ${t('hours','horas')}</option>
          <option value="86400">1 ${t('day','día')}</option>
          <option value="604800">7 ${t('days','días')}</option>
          <option value="2592000" selected>30 ${t('days','días')}</option>
        </select>
        <small>${t('Saved clips stay on the other device when access ends.',
                   'Los clips guardados se quedan en el otro equipo cuando termina el acceso.')}</small>
        ${secure?'':`<small>${lanCaution()}</small>`}
        </div>
        <button class="btn primary" id="approveDevice" type="button">${t('Allow viewing','Permitir acceso')}</button>
        <button class="btn" id="denyDevice" type="button">${t('Deny','Rechazar')}</button>`;
      form.onsubmit=e=>e.preventDefault();
      const answer=async action=>{
        for(const btn of $$('button',form))btn.disabled=true;
        try{
          const data={action,pin,claim};
          const duration=$('#screenLifetime',form);
          duration.disabled=true;
          if(action==='approve')data.seconds=Number(duration.value);
          await screenRequest(data);
          if(!active())return;
          if(action==='deny')return linkedDevices();
          form.innerHTML=`<div role="status" class="result">${t('Approved. Keep the other screen open while it connects.',
              'Aprobado. Deja abierta la otra pantalla mientras se conecta.')}</div>`;
          setTimeout(()=>{if(active())updateList();},3200);
        }catch(err){
          showError(err);
          form.innerHTML=pill('devices',t('Start over','Volver a empezar'),'refresh-cw');
        }
      };
      $('#approveDevice',form).onclick=()=>answer('approve');
      $('#denyDevice',form).onclick=()=>answer('deny');
      $('#denyDevice',form).focus();
    }catch(err){showError(err);$('button',form).disabled=false;}
    finally{form.removeAttribute('aria-busy');}
  };
  if(prefill)form.requestSubmit();
  await updateList();
}
