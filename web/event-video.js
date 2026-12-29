'use strict';
// Motion can be reported while the writer still has an open file. Bound
// both clocks: the grid can keep moving, and the recorder clock may change.
function canAwaitRecording(at,elapsed,current=now(),seconds=state.settings.segment_seconds){
  const limit=Math.min(120,(Number(seconds)||60)+15)*1000;
  return elapsed>=0&&elapsed<limit&&at<=current&&current-at<limit;
}

// Compare only frames actually presented by the open clip. No second stream,
// uploads, recorder-side decoding or automatic seeks while a person watches.
function evidenceScore(reference,frame,box){
  // Ignore the timestamp band. A full-scene average would match the static
  // road perfectly even if the small moving subject is missing.
  const blocks=new Float32Array(16*8);
  let region=0,pixels=0;
  const roi=Array.isArray(box)&&box.length===4&&box.every(v=>Number.isFinite(v)&&v>=0&&v<=1)
    &&box[2]>0&&box[3]>0;
  const x1=roi?Math.floor(box[0]*128):0, y1=roi?Math.floor(box[1]*72):0;
  const x2=roi?Math.ceil((box[0]+box[2])*128):0, y2=roi?Math.ceil((box[1]+box[3])*72):0;
  // Average adjacent pixels *before* taking absolute differences. The
  // preview and 1520p decoder sample fine edges at different positions.
  // Otherwise a static fence can score worse than a moving subject.
  const cells=new Int32Array(32*16*3);
  for(let y=8;y<72;y++)for(let x=0;x<128;x++){
    const i=(y*128+x)*4;
    const cell=(((y-8)>>2)*32+(x>>2))*3;
    const r=reference[i]-frame[i],g=reference[i+1]-frame[i+1],b=reference[i+2]-frame[i+2];
    cells[cell]+=r;cells[cell+1]+=g;cells[cell+2]+=b;
    if(roi&&x>=x1&&x<x2&&y>=y1&&y<y2){
      region+=(Math.abs(r)+2*Math.abs(g)+Math.abs(b))*.25;
      pixels++;
    }
  }
  for(let y=0;y<16;y++)for(let x=0;x<32;x++){
    const i=(y*32+x)*3;
    blocks[(y>>1)*16+(x>>1)]+=(Math.abs(cells[i])+2*Math.abs(cells[i+1])+Math.abs(cells[i+2]))/256;
  }
  blocks.sort();
  const changed=(blocks[127]+blocks[126]+blocks[125]+blocks[124])/4;
  return pixels>=10 ? .75*region/pixels+.25*changed : changed;
}

function similarMoment(points,unmarked=false){
  if(points.length<6)return null;
  const best=points.reduce((a,b)=>b.score<a.score?b:a);
  if(best.score>25)return null;
  // Require multiple, visually different frames some distance away. A
  // static view or an isolated damaged frame is not a temporal match.
  const others=points.filter(p=>Math.abs(best.at-p.at)>.8&&p.score>best.score+9&&p.score>best.score*1.55);
  if(others.length<4||others[others.length-1].at-others[0].at<.35)return null;
  // Older motion photos can show an empty street. A passing car is then the
  // difference, not a match. Require the old picture to be unusual in time.
  if(unmarked){
    const distant=points.filter(p=>Math.abs(best.at-p.at)>.8);
    if(distant.length<8||others.length<.55*distant.length)return null;
    const ties=distant.filter(p=>Math.abs(best.at-p.at)>2&&p.score<=best.score+4);
    if(ties.length>=3)return null;
  }
  if(!points.some(p=>p!==best&&Math.abs(p.at-best.at)<.48&&p.score<best.score+18)){
    // A fast crossing may align for only one frame. Also require a nearby
    // frame with appreciably less error than the surrounding scene.
    const neighbor=points.find(p=>p!==best&&Math.abs(p.at-best.at)<.15&&
      others.filter(q=>q.score>p.score+9).length>=Math.max(4,.5*others.length));
    if(!neighbor)return null;
  }
  return best.at;
}

function compareEvent(video,photo,ev,plan,button,note){
  const freeze=button.parentNode.querySelector('#freezeMoment');
  const find=button.parentNode.querySelector('#findPhoto');
  const canvas=document.createElement('canvas');
  canvas.width=128;canvas.height=72;
  const ctx=canvas.getContext('2d',{willReadFrequently:true});
  if(!ctx)return;
  const points=[], focus=((ev.frame_ms||plan.focus_ms)-plan.start_ms)/1000;
  const begin=Math.max(0,focus-24),end=focus+20;
  const unmarked=!ev.region;
  // WebKit can point-sample a 1520p video reduced directly to 128 px.
  // Average a small intermediate image first to keep railings and foliage
  // from overwhelming the difference in the selected part of the image.
  const scaled=document.createElement('canvas');
  scaled.width=384;scaled.height=216;
  const scale=scaled.getContext('2d',{alpha:false});
  if(!scale)return;
  scale.imageSmoothingQuality='high';
  ctx.imageSmoothingQuality='high';
  let target, last=-1, match=null, done=false, callback, scan=null;
  const onTime=()=>sample(reviewSeconds(video));
  const ready=()=>{if(find&&!done)find.disabled=false;};
  function clearMatch(){
    match=null;
    if(freeze)freeze.hidden=true;
    button.hidden=true;
    delete button.dataset.moment;
  }
  function normalSpeed(){
    if(!scan)return;
    const prior=scan;
    scan=null;
    video.playbackRate=prior.speed;
    find.textContent=t('Find photo','Buscar foto');
  }
  function cancelScan(){
    if(!scan)return;
    normalSpeed();
    if(match===null)note.textContent=t('Comparing as you watch…','Comparando mientras ves el video…');
  }
  video.cancelPhotoSearch=cancelScan;
  video.stopComparison=()=>{
    done=true;
    normalSpeed();
    video.cancelPhotoSearch=null;
    target=null;
    if(callback!=null)video.cancelVideoFrameCallback?.(callback);
    video.removeEventListener('timeupdate',onTime);
    video.removeEventListener('ended',finish);
    video.removeEventListener('pause',cancelScan);
    video.removeEventListener('loadedmetadata',ready);
    if(find){find.onclick=null;find.hidden=true;}
    button.onclick=null;
    if(freeze){freeze.onclick=null;freeze.hidden=true;}
    clearMatch();
  };
  function read(image){
    scale.drawImage(image,0,0,384,216);
    ctx.drawImage(scaled,0,0,128,72);
    return ctx.getImageData(0,0,128,72).data;
  }
  function finish(){
    if(done||!video.isConnected)return;
    done=true;
    const jump=scan&&match!==null;
    normalSpeed();
    if(find)find.hidden=true;
    if(match===null)note.textContent=t('No clear match for the photo. Check the full recording.',
                                        'No se encontró una coincidencia clara con la foto. Revisa la grabación completa.');
    target=null;
    if(jump)seekMatch(true);
  }
  video.addEventListener('ended',finish,{once:true});
  function sample(at){
    if(done||!video.isConnected||video.error)return;
    if(at>end||points.length>=1000){finish();return;}
    if(at<begin||Math.abs(at-last)<.046||video.seeking||video.readyState<2||!photo.complete||!photo.naturalWidth)return;
    if(at<last){
      points.length=0;
      if(match!==null){
        clearMatch();
        note.textContent=t('Comparing as you watch…','Comparando mientras ves el video…');
      }
    }
    last=at;
    try{
      target??=read(photo);
      const score=evidenceScore(target,read(video),ev.region);
      points.push({at,score});
    }catch{finish();return;}
    const best=similarMoment(points,unmarked);
    if(best==null){
      if(unmarked&&match!==null){
        clearMatch();
        note.textContent=t('Checking the rest of the clip…','Revisando el resto del video…');
      }
      return;
    }
    if(best===match){
      if(scan&&at>=best+(unmarked?3:1.2))seekMatch(true);
      return;
    }
    match=best;
    button.hidden=false;
    if(freeze)freeze.hidden=false;
    const moment=Math.round(plan.start_ms+1000*best);
    button.dataset.moment=String(moment);
    note.textContent=t('Similar frame near ','Imagen parecida cerca de las ')+timeOf(moment,true);
  }
  function seekMatch(paused){
    if(match==null||!video.isConnected)return;
    // Seeking can deliver one more frame behind the previous sample. Keep
    // the selected moment and both controls stable for pause and replay.
    done=true;
    target=null;
    normalSpeed();
    if(find)find.hidden=true;
    photo.closest('.eventEvidence').querySelector('button').setAttribute('aria-pressed','false');
    video.closest('.preview').classList.remove('showPhoto');
    if(paused)video.pause();
    video.currentTime=Math.max(0,paused?match:match-.8)/reviewScale(video);
    if(!paused)video.play().catch(()=>{});
  }
  button.onclick=()=>seekMatch(false);
  if(freeze)freeze.onclick=()=>seekMatch(true);
  // Accelerate the displayed clip only on request. Do not start another
  // decoder or send footage away from the viewer.
  if(find&&video.requestVideoFrameCallback&&ev.context){
    find.hidden=false;
    find.disabled=video.readyState<1;
    if(find.disabled)video.addEventListener('loadedmetadata',ready,{once:true});
    find.onclick=()=>{
      if(scan){cancelScan();return;}
      if(done||video.readyState<1||!video.isConnected)return;
      if(match!==null){seekMatch(true);return;}
      photo.closest('.eventEvidence').querySelector('button').setAttribute('aria-pressed','false');
      video.closest('.preview').classList.remove('showPhoto');
      points.length=0;
      last=-1;
      scan={speed:video.playbackRate};
      find.textContent=t('Stop search','Parar búsqueda');
      note.textContent=t('Looking for the photo…','Buscando la foto…');
      video.currentTime=begin/reviewScale(video);
      // Above 2× some players show only widely spaced keyframes.
      video.playbackRate=1.75/reviewScale(video);
      video.play().catch(cancelScan);
    };
    video.addEventListener('pause',cancelScan);
  }
  if(video.requestVideoFrameCallback){
    function tick(_,data){
      if(done||!video.isConnected)return;
      if(currentEventFrame(video,data))sample(data.mediaTime*reviewScale(video));
      if(!done)callback=video.requestVideoFrameCallback(tick);
    }
    callback=video.requestVideoFrameCallback(tick);
  }else video.addEventListener('timeupdate',onTime);
}

// The event may arrive before the recording closes. Retry only a bounded
// number of times and discard pending work on navigation or a new revision.
function photoDelay(at,attempt,current){
  if(attempt<0||!Number.isInteger(attempt))return null;
  const recent=at<=current&&current-at<105000;
  return (recent?[1000,3000,7000,15000,30000,30000]:[1000,3000])[attempt]??null;
}
function retryEventPhoto(img,at,active){
  const url=img.getAttribute('src');
  if(!url?.startsWith('/api/thumb/')||!active())return false;
  const attempt=Number(img.dataset.attempt||0), ms=photoDelay(at,attempt,now());
  if(ms===null)return false;
  img.dataset.attempt=String(attempt+1);
  setTimeout(()=>{
    if(img.isConnected&&active()&&img.getAttribute('src')===url&&!img.naturalWidth){
      img.src=url.split('&retry=')[0]+'&retry='+(attempt+1);
    }
  },ms);
  return true;
}
globalThis.document?.addEventListener?.('error',({target:img})=>{
  if(!img?.matches?.('img[data-event-photo]'))return;
  if(!retryEventPhoto(img,Number(img.dataset.eventPhoto),()=>img.isConnected)){
    img.outerHTML=icon('video-off',20);
  }
},true);

function compareCurrentPhoto(ev,video){
  const root=video.closest('dialog'), evidence=$('.eventEvidence',root);
  if(evidence.hidden||!video.eventPlan||video.error)return;
  const note=$('small',evidence);
  note.textContent=ev.region?t('Comparing with the video…','Comparando con el video…'):
    t('Initial motion photo. It may differ from the detection.',
      'Foto inicial del movimiento. Puede ser de otro momento.');
  compareEvent(video,$('img',evidence),ev,video.eventPlan,$('#showMoment',root),note);
}

function updateEventPhoto(ev,video){
  if(!video?.isConnected)return;
  const root=video.closest('dialog'), evidence=$('.eventEvidence',root);
  const picture=$('img',evidence), still=$('.eventMovie canvas.still',root), next=thumb(ev);
  const active=()=>root.open&&video.isConnected&&openedEvent===ev&&thumb(ev)===next;
  video.stopComparison?.();
  evidence.hidden=true;
  picture.onload=picture.onerror=null;
  picture.removeAttribute('src');
  delete picture.dataset.attempt;
  still.width=0;
  const hide=()=>{
    video.closest('.preview')?.classList.remove('showPhoto');
    $('button',evidence).setAttribute('aria-pressed','false');
  };
  if(!next){hide();return;}
  picture.onerror=()=>{
    if(!active())return;
    hide();
    retryEventPhoto(picture,ev.frame_ms||ev.start_ms,active);
  };
  picture.onload=()=>{
    if(!active()||!picture.naturalWidth)return;
    // Use the exact same decoded image in both views. A second download
    // could race the classifier or compete for a busy recovery slot.
    const ctx=still.getContext('2d');
    if(!ctx){hide();return;}
    still.width=picture.naturalWidth;
    still.height=picture.naturalHeight;
    ctx.drawImage(picture,0,0);
    evidence.hidden=false;
    compareCurrentPhoto(ev,video);
  };
  picture.src=next;
}

async function openEventVideo(ev,video){
  const root=video.closest('dialog'), hint=$('#clipHint',root), link=$('.eventDownload',root);
  const evidence=$('.eventEvidence',root), compare=$('#showMoment',root);
  const active=()=>video.isConnected&&root.open&&openedEvent===ev;
  const speed=$('#eventSpeed',root);
  const unavailable=()=>{
    if(!active())return;
    if(speed)speed.disabled=true;
    hint.textContent=t('Video unavailable for this moment. Recent recordings can take a minute to appear.',
                       'No hay video disponible a esta hora. Una grabación reciente puede tardar un minuto en aparecer.');
    const retry=document.createElement('button');
    retry.type='button';
    retry.className='btn';
    retry.textContent=t('Retry video','Reintentar video');
    retry.onclick=()=>{if(active())eventDetail(ev);};
    hint.append(' ',retry);
    link.hidden=true;
    video.stopComparison?.();
    video.eventPlan=null;
    compare.hidden=true;
    $('small',evidence).textContent=t('Photo only','Solo foto');
  };
  const picture=$('img',evidence), toggle=$('button',evidence);
  if(picture){
    let resume=false;
    toggle.onclick=()=>{
      const show=video.closest('.preview').classList.toggle('showPhoto');
      if(show){
        resume=!video.paused||!video.readyState;
        video.pause();
      }else if(resume&&video.src)video.play().catch(()=>{});
      toggle.setAttribute('aria-pressed',String(show));
    };
    updateEventPhoto(ev,video);
  }
  try{
    let plan;
    if(ev.context){
      const path='events/'+ev.id+'/window?'+new URLSearchParams({cam:ev.cam,start:ev.start_ms});
      const started=performance.now();
      for(;;){
        plan=await api(path);
        if(!active())return;
        if(plan.start_ms!==null||!canAwaitRecording(ev.frame_ms||ev.start_ms,performance.now()-started))break;
        hint.textContent=t('Waiting for the recording. The video will open automatically.',
                           'Esperando la grabación. El video se abrirá automáticamente.');
        $('small',evidence).textContent=t('Waiting for video…','Esperando el video…');
        await new Promise(resolve=>setTimeout(resolve,3000));
        if(!active())return;
      }
    }else{
      plan={start_ms:ev.start_ms,focus_ms:ev.start_ms,dur_ms:Math.min(900000,ev.clip_ms||(ev.dur+5)*1000)};
    }
    if(!Number.isSafeInteger(plan.start_ms)||!(plan.dur_ms>0))return unavailable();
    const before=Math.round((ev.start_ms-plan.start_ms)/1000);
    const after=Math.round((plan.dur_ms+plan.start_ms-ev.start_ms)/1000-ev.dur);
    const info=before>0?t(`Starts ${before} s before the alert.`,`Empieza ${before} s antes del aviso.`):
      before<0?t('The start of the alert isn’t available.','El inicio del aviso no está disponible.'):'';
    hint.textContent=[info,after>0?t(`Includes up to ${after} s after motion ends.`,
      `Incluye hasta ${after} s después de que termina el movimiento.`):''].filter(Boolean).join(' ');
    const href=clip(ev.cam,plan.start_ms,plan.dur_ms);
    link.href=href+'&download=1';
    video.dataset.begin=String(plan.start_ms);
    if(speed)eventReview(video,href,plan,speed,$('#eventClock',root),active,unavailable);
    else video.addEventListener('error',unavailable,{once:true});
    video.addEventListener('loadedmetadata',()=>{
      if(!active())return;
      link.hidden=false;
      if(speed)speed.disabled=false;
    },{once:true});
    if(picture){
      video.eventPlan=plan;
      compareCurrentPhoto(ev,video);
    }
    if(video.closest('.preview').classList.contains('showPhoto'))video.autoplay=false;
    video.src=href;
  }catch{unavailable();}
}
