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
  for(let y=8;y<72;y++)for(let x=0;x<128;x++){
    const i=(y*128+x)*4;
    const error=(Math.abs(reference[i]-frame[i])+2*Math.abs(reference[i+1]-frame[i+1])+
                Math.abs(reference[i+2]-frame[i+2]))*.25;
    blocks[((y-8)>>3)*16+(x>>3)]+=error/64;
    if(roi&&x>=x1&&x<x2&&y>=y1&&y<y2){region+=error;pixels++;}
  }
  blocks.sort();
  const changed=(blocks[127]+blocks[126]+blocks[125]+blocks[124])/4;
  return pixels>=10 ? .75*region/pixels+.25*changed : changed;
}

function similarMoment(points){
  if(points.length<6)return null;
  const best=points.reduce((a,b)=>b.score<a.score?b:a);
  if(best.score>25)return null;
  // Require multiple, visually different frames some distance away. A
  // static view or an isolated damaged frame is not a temporal match.
  const others=points.filter(p=>Math.abs(best.at-p.at)>.8&&p.score>best.score+9&&p.score>best.score*1.55);
  if(others.length<4||others[others.length-1].at-others[0].at<.35)return null;
  if(!points.some(p=>p!==best&&Math.abs(p.at-best.at)<.48&&p.score<best.score+18))return null;
  return best.at;
}

function compareEvent(video,photo,ev,plan,button,note){
  const freeze=button.parentNode.querySelector('#freezeMoment');
  const canvas=document.createElement('canvas');
  canvas.width=128;canvas.height=72;
  const ctx=canvas.getContext('2d',{willReadFrequently:true});
  if(!ctx)return;
  const points=[], focus=((ev.frame_ms||plan.focus_ms)-plan.start_ms)/1000;
  // WebKit can point-sample a 1520p video reduced directly to 128 px.
  // Average a small intermediate image first to keep railings and foliage
  // from overwhelming the difference in the selected part of the image.
  const scaled=document.createElement('canvas');
  scaled.width=384;scaled.height=216;
  const scale=scaled.getContext('2d',{alpha:false});
  if(!scale)return;
  ctx.imageSmoothingQuality='high';
  let target, last=-1, match=null, done=false, callback;
  const onTime=()=>sample(video.currentTime);
  video.stopComparison=()=>{
    done=true;
    target=null;
    if(callback!=null)video.cancelVideoFrameCallback?.(callback);
    video.removeEventListener('timeupdate',onTime);
    video.removeEventListener('ended',finish);
    button.onclick=null;
    if(freeze){freeze.onclick=null;freeze.hidden=true;}
    button.hidden=true;
    delete button.dataset.moment;
  };
  function read(image){
    scale.drawImage(image,0,0,384,216);
    ctx.drawImage(scaled,0,0,128,72);
    return ctx.getImageData(0,0,128,72).data;
  }
  function finish(){
    if(done||!video.isConnected)return;
    done=true;
    if(match===null)note.textContent=t('No clear match for the photo. Check the full recording.',
                                        'No se encontró una coincidencia clara con la foto. Revisa la grabación completa.');
    target=null;
  }
  video.addEventListener('ended',finish,{once:true});
  function sample(at){
    if(done||!video.isConnected||video.error)return;
    if(at>focus+20||points.length>=330){finish();return;}
    if(at<Math.max(0,focus-12)||Math.abs(at-last)<.094||video.seeking||video.readyState<2||!photo.complete||!photo.naturalWidth)return;
    if(at<last)points.length=0;
    last=at;
    try{
      target??=read(photo);
      const score=evidenceScore(target,read(video),ev.region);
      points.push({at,score});
    }catch{finish();return;}
    const best=similarMoment(points);
    if(best==null||best===match)return;
    match=best;
    button.hidden=false;
    if(freeze)freeze.hidden=false;
    const moment=Math.round(plan.start_ms+1000*best);
    button.dataset.moment=String(moment);
    note.textContent=t('Similar frame near ','Imagen parecida cerca de las ')+timeOf(moment,true);
  }
  function seekMatch(paused){
    if(match==null||!video.isConnected)return;
    photo.closest('.eventEvidence').querySelector('button').setAttribute('aria-pressed','false');
    video.closest('.preview').classList.remove('showPhoto');
    if(paused)video.pause();
    video.currentTime=Math.max(0,paused?match:match-.8);
    if(!paused)video.play().catch(()=>{});
  }
  button.onclick=()=>seekMatch(false);
  if(freeze)freeze.onclick=()=>seekMatch(true);
  if(video.requestVideoFrameCallback){
    function tick(_,data){
      if(done||!video.isConnected)return;
      sample(data.mediaTime);
      if(!done)callback=video.requestVideoFrameCallback(tick);
    }
    callback=video.requestVideoFrameCallback(tick);
  }else video.addEventListener('timeupdate',onTime);
}

function updateEventPhoto(ev,video){
  // Analysis can finish while the user watches the first motion preview.
  // Replace both photos and invalidate the old match without seeking the video.
  if(!video?.isConnected||!ev.thumb)return;
  const root=video.closest('dialog'), picture=$('.eventEvidence img',root);
  if(!picture)return;
  video.stopComparison?.();
  const next=thumb(ev);
  picture.src=next;
  $('.eventMovie img.still',root).src=next;
  $('.eventEvidence',root).hidden=false;
  if(!video.eventPlan||video.error)return;
  const note=$('.eventEvidence small',root);
  note.textContent=t('Comparing the updated photo…','Comparando la nueva foto…');
  compareEvent(video,picture,ev,video.eventPlan,$('#showMoment',root),note);
}

async function openEventVideo(ev,video){
  const root=video.closest('dialog'), hint=$('#clipHint',root), link=$('.eventDownload',root);
  const evidence=$('.eventEvidence',root), compare=$('#showMoment',root);
  const active=()=>video.isConnected&&root.open&&openedEvent===ev;
  const unavailable=()=>{
    if(!active())return;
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
    picture.onerror=()=>{evidence.hidden=true;video.closest('.preview')?.classList.remove('showPhoto');};
    if(picture.complete&&!picture.naturalWidth)picture.onerror();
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
    video.addEventListener('error',unavailable,{once:true});
    video.addEventListener('loadedmetadata',()=>{if(active())link.hidden=false;},{once:true});
    if(picture){
      video.eventPlan=plan;
      $('small',evidence).textContent=t('Comparing with the video…','Comparando con el video…');
      compareEvent(video,picture,ev,plan,compare,$('small',evidence));
    }
    if(video.closest('.preview').classList.contains('showPhoto'))video.autoplay=false;
    video.src=href;
  }catch{unavailable();}
}
