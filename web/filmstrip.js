'use strict';

// A ruler is replaced at every seek. Keep requests and their results local to
// its lifetime, without changing the playhead, the player or camera quality.
const bindFilmstrip=(()=>{
  let dismiss=null;
  const close=()=>dismiss?.();
  window.addEventListener('blur',close);
  window.addEventListener('resize',close);
  window.addEventListener('scroll',close,true);
  document.addEventListener('visibilitychange',close);
  document.addEventListener('keydown',e=>{if(e.key==='Escape')close();});

  return function(ruler,pick){
    close();
    ruler.setAttribute('aria-description',t(
      'Hover or drag to preview recordings. Release to seek.',
      'Mueve el cursor o desliza para ver la grabación. Suelta para ir a ese momento.'));
    const card=document.createElement('div');
    card.className='filmstrip';
    card.hidden=true;
    card.setAttribute('aria-hidden','true');
    card.innerHTML='<div><img alt="" hidden><span></span></div><footer><strong></strong><time></time></footer>';
    const guide=document.createElement('div');
    guide.hidden=true;
    guide.className='filmGuide';
    ruler.parentNode.append(card,guide);
    const message=$('span',card), name=$('strong',card), time=$('time',card);
    let frame=$('img',card), held=null, target=null, timer, job, next=0;

    function hide(){
      held=target=null;
      clearTimeout(timer);
      timer=null;
      job?.abort();
      card.hidden=guide.hidden=frame.hidden=true;
      frame.removeAttribute('src');
      if(dismiss===hide)dismiss=null;
    }
    function position(x){
      const rect=ruler.getBoundingClientRect();
      x=Math.max(rect.left,Math.min(rect.right,x));
      const left=Math.max(8,Math.min(innerWidth-card.offsetWidth-8,x-card.offsetWidth/2));
      const h=card.offsetHeight;
      const top=rect.top>=h+18?rect.top-h-10:Math.min(innerHeight-h-8,rect.bottom+10);
      card.style.left=left+'px';
      card.style.top=Math.max(8,top)+'px';
      guide.style.left=x+'px';
      guide.style.top=rect.top+'px';
      guide.style.height=rect.height+'px';
    }
    function empty(reason){
      frame.hidden=true;
      if(target)time.textContent=timeOf(target.at,true);
      message.textContent=reason;
      message.hidden=false;
      card.classList.remove('waiting');
    }
    function schedule(){
      if(job||timer||!target||target.done||!ruler.isConnected)return;
      timer=setTimeout(load,Math.max(0,next-performance.now()));
    }
    async function load(){
      timer=null;
      const point=target;
      if(!point||!ruler.isConnected)return;
      const abort=job=new AbortController();
      const timeout=setTimeout(()=>abort.abort(),5000);
      let url;
      // Keep just one request in flight. A continuous drag replaces the
      // queued position instead of spawning a process for every pixel.
      next=performance.now()+300;
      try {
        const img=new Image();
        img.alt='';
        let sample=point.at;
        if(demo)img.src=photo(cam(point.cam)?.sample||point.cam);
        else {
          const res=await fetch('/api/filmstrip?'+new URLSearchParams({cam:point.cam,at:point.at}),
            {signal:abort.signal,cache:'no-store',redirect:'error'});
          if(res.status===429&&point===target&&point.tries++<2){
            next=performance.now()+450;
            return;
          }
          if(res.status===404){
            if(point===target)empty(t('No recording','Sin grabación'));
            point.done=true;
            return;
          }
          if(!res.ok||res.headers.get('Content-Type')!=='image/jpeg')throw Error();
          sample=Number(res.headers.get('X-Frame-Time'))||sample;
          url=URL.createObjectURL(await res.blob());
          img.src=url;
        }
        await img.decode();
        point.done=true;
        if(!ruler.isConnected||abort.signal.aborted||point.group!==target?.group)return;
        // A frame arriving mid-drag carries its own recorder time. The white
        // playhead still follows the finger, even on a slow connection.
        frame.replaceWith(img);
        frame=img;
        message.hidden=true;
        time.textContent=timeOf(sample,true);
        card.classList.toggle('waiting',point!==target);
      } catch {
        point.done=true;
        if(point===target)empty(t('Preview unavailable','Vista previa no disponible'));
      } finally {
        clearTimeout(timeout);
        if(url)URL.revokeObjectURL(url);
        job=null;
        schedule();
      }
    }
    function show(e){
      if(!e.isPrimary||(!held&&e.pointerType==='touch'&&e.type!=='pointerdown'))return;
      const row=e.target.closest('.track');
      const id=held?.id||row?.dataset.cam||primary()?.id;
      const camera=cam(id), data=tracks[id];
      if(!camera||!data)return hide();
      const mark=Number(e.target.dataset.ms);
      if(e.type==='pointerdown')held={id,x:e.clientX,mark};
      const at=held?.mark&&Math.abs(e.clientX-held.x)<4?held.mark:pick(e);
      const covers=([a,b])=>a<=at&&at<b;
      const segment=data.segments.find(covers);
      const nextGap=data.gaps?.find(([,b])=>b>at);
      const gap=nextGap&&covers(nextGap);
      const wasHidden=card.hidden;
      card.hidden=guide.hidden=false;
      dismiss=hide;
      const label=camera.name||samples()[camera.sample]||id;
      if(name.textContent!==label)name.textContent=label;
      position(e.clientX);
      if(data.error||gap||!segment){
        target=null;
        time.textContent=timeOf(at,true);
        return empty(data.error?t('Timeline unavailable','Cronología no disponible'):
          gap?t('Recording interrupted','Grabación interrumpida'):t('No recording','Sin grabación'));
      }
      const group=id+':'+segment[0]+':'+(nextGap?.[0]||'');
      const second=Math.floor(at/1000);
      if(target?.group===group&&target.second===second)return;
      if(group!==target?.group||frame.hidden){
        empty(t('Loading preview…','Cargando vista previa…'));
        time.textContent=timeOf(at,true);
      }
      card.classList.add('waiting');
      target={cam:id,at,group,second,tries:0,done:false};
      if(wasHidden)next=Math.max(next,performance.now()+90);
      schedule();
    }
    ruler.addEventListener('pointermove',show);
    ruler.addEventListener('pointerdown',e=>{if(e.button===0)show(e);});
    ruler.addEventListener('pointerleave',()=>{if(!held)hide();});
    for(const event of ['pointerup','pointercancel','lostpointercapture'])ruler.addEventListener(event,hide);
  };
})();
