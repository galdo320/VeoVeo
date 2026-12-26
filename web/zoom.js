'use strict';

// Keep the player in place. Both the full frame and the overview use the
// existing decoder, including when playback is paused on a specific frame.
let enlarged=null;
const maxCameraZoom=8;
function exitZoom(restore=true){
  if(!enlarged)return;
  const {tile,button,events,map,deferGrid}=enlarged;
  enlarged=null;
  events.abort();
  map.remove();
  tile.classList.remove('enlarged','zoomed');
  tile.style.removeProperty('--camera-transform');
  $('.zoomControls',tile)?.remove();
  for(const node of $$('#app [data-zoom-inert]')){
    node.inert=false;
    delete node.dataset.zoomInert;
  }
  button.innerHTML=icon('maximize');
  button.title=t('Enlarge','Ampliar');
  button.setAttribute('aria-label',button.title);
  if(restore&&deferGrid)return render();
  if(restore&&button.isConnected)button.focus({preventScroll:true});
}

function paintOverview(z){
  if(z.map.hidden||document.hidden)return;
  const ctx=z.canvas.getContext('2d');
  if(!ctx)return;
  const source=$('.media video:not([hidden]),.media img:not([hidden])',z.tile);
  ctx.clearRect(0,0,z.canvas.width,z.canvas.height);
  if((source?.videoWidth&&source.readyState>=2)||source?.naturalWidth){
    ctx.drawImage(source,0,0,z.canvas.width,z.canvas.height);
  }
}

// The media element spans the whole tile. Pan and zoom are bounded by the
// displayed frame inside it, excluding any letterboxing from object-fit.
function adjustZoom(amount,dx=0,dy=0,focus){
  if(!enlarged)return;
  const z=enlarged,{tile}=z;
  const w=tile.clientWidth,h=tile.clientHeight;
  if(!w||!h)return;
  const source=$('.media video:not([hidden]),.media img:not([hidden])',tile);
  const ratio=$('.sampleFrame',tile)?1672/941:
    source?.videoHeight?source.videoWidth/source.videoHeight:
    source?.naturalHeight?source.naturalWidth/source.naturalHeight:w/h;
  const fw=Math.min(w,h*ratio),fh=Math.min(h,w/ratio);
  const next=amount===0?1:Math.min(maxCameraZoom,Math.max(1,z.scale+(amount||0)));
  const factor=next/z.scale;
  const bound=(value,max)=>max<=0?0:Math.max(-max,Math.min(max,value));
  const x=(focus?.x??w/2)-w/2, y=(focus?.y??h/2)-h/2;
  // Keep the subject beneath the finger and preserve the center on rotation.
  z.x=bound(x+(z.x*(fw/(z.fw||fw))-x)*factor+dx,(fw*next-w)/2);
  z.y=bound(y+(z.y*(fh/(z.fh||fh))-y)*factor+dy,(fh*next-h)/2);
  z.fw=fw;z.fh=fh;z.scale=next;
  tile.style.setProperty('--camera-transform',`translate(${z.x}px,${z.y}px) scale(${next})`);
  tile.classList.toggle('zoomed',next>1);
  const label=Number(next.toFixed(2))+'×';
  if(z.readout.textContent!==label){
    z.readout.textContent=label;
    z.readout.setAttribute('aria-label',label+' · '+z.readout.title);
  }
  // Keep keyboard commands on the active camera if a focused control vanishes.
  const focused=document.activeElement;
  if((next>=maxCameraZoom&&focused===z.plus)||(next===1&&(focused===z.map||focused===z.minus))){
    z.readout.focus({preventScroll:true});
  }
  z.plus.disabled=next>=maxCameraZoom;
  z.minus.disabled=next<=1;
  const wasHidden=z.map.hidden;
  z.map.hidden=next===1;
  if(z.map.hidden)return;
  const width=Math.min(1,w/(fw*next)),height=Math.min(1,h/(fh*next));
  z.map.style.setProperty('--frame-ratio',ratio);
  Object.assign(z.viewport.style,{
    width:100*width+'%',height:100*height+'%',
    left:100*((1-width)/2-z.x/(fw*next))+'%',top:100*((1-height)/2-z.y/(fh*next))+'%'
  });
  if(wasHidden)paintOverview(z);
}

function bindOverview(z,options){
  const {map,tile}=z;
  let drag=null;
  function move(event){
    if(drag!==event.pointerId)return;
    const box=map.getBoundingClientRect();
    adjustZoom(undefined,(.5-(event.clientX-box.left)/box.width)*z.fw*z.scale-z.x,
      (.5-(event.clientY-box.top)/box.height)*z.fh*z.scale-z.y);
  }
  map.addEventListener('pointerdown',event=>{
    if(event.button!==0||drag!==null)return;
    drag=event.pointerId;
    map.setPointerCapture(drag);
    move(event);
  },options);
  map.addEventListener('pointermove',move,options);
  for(const type of ['pointerup','pointercancel','lostpointercapture']){
    map.addEventListener(type,event=>{if(event.pointerId===drag)drag=null;},options);
  }
  map.addEventListener('click',event=>{
    if(!event.detail)adjustZoom(undefined,-z.x,-z.y);
  },options);
  tile.addEventListener('keydown',event=>{
    if(event.ctrlKey||event.metaKey||event.altKey||event.target.closest('select,input,textarea')||modal.open||!menu.hidden)return;
    const step=event.shiftKey ? .25 : .1;
    const dx=tile.clientWidth*step,dy=tile.clientHeight*step;
    switch(event.key){
      case 'ArrowLeft':adjustZoom(undefined,dx);break;
      case 'ArrowRight':adjustZoom(undefined,-dx);break;
      case 'ArrowUp':adjustZoom(undefined,0,dy);break;
      case 'ArrowDown':adjustZoom(undefined,0,-dy);break;
      case '0':case 'Home':adjustZoom(0);break;
      case '+':case '=':adjustZoom(.5);break;
      case '-':adjustZoom(-.5);break;
      default:return;
    }
    event.preventDefault();
  },options);
  // The overview is a thumbnail, not a second video stream. Only update
  // it while visible. Keep all frame data in memory for this view only.
  const timer=setInterval(()=>paintOverview(z),1000);
  options.signal.addEventListener('abort',()=>clearInterval(timer),{once:true});
}

function bindZoomGestures(z,options){
  const surface=$('.feedAction',z.tile),points=new Map();
  if(surface.draggable){
    surface.draggable=false;
    options.signal.addEventListener('abort',()=>{surface.draggable=true;},{once:true});
  }
  let lastTap=null,touch=false;
  function pair(){
    const [a,b]=points.values();
    return {x:(a.x+b.x)/2,y:(a.y+b.y)/2,d:Math.hypot(a.x-b.x,a.y-b.y)};
  }
  surface.addEventListener('pointerdown',event=>{
    if(event.button!==0||points.size>=2)return;
    touch=event.pointerType==='touch'||event.pointerType==='pen';
    z.moved=points.size>0;
    if(z.moved)lastTap=null;
    surface.setPointerCapture(event.pointerId);
    points.set(event.pointerId,{x:event.clientX,y:event.clientY,time:event.timeStamp});
  },options);
  surface.addEventListener('pointermove',event=>{
    const pos=points.get(event.pointerId);
    if(!pos)return;
    const dx=event.clientX-pos.x,dy=event.clientY-pos.y;
    if(!z.moved&&Math.hypot(dx,dy)<5)return;
    const previous=points.size===2?pair():null;
    pos.x=event.clientX;pos.y=event.clientY;
    z.moved=true;lastTap=null;
    if(previous){
      const current=pair();
      if(previous.d>1&&current.d>1){
        const scale=z.scale*current.d/previous.d;
        adjustZoom(scale===z.scale?undefined:scale-z.scale,current.x-previous.x,current.y-previous.y,previous);
      }
    }else if(z.scale>1)adjustZoom(undefined,dx,dy);
  },options);
  surface.addEventListener('pointerup',event=>{
    const point=points.get(event.pointerId);
    points.delete(event.pointerId);
    if(!point||!touch||z.moved||event.timeStamp-point.time>350)return;
    if(lastTap&&point.time-lastTap.time<350&&Math.hypot(point.x-lastTap.x,point.y-lastTap.y)<30){
      adjustZoom(z.scale>1?0:1,0,0,point);
      lastTap=null;
    }else lastTap=point;
  },options);
  for(const type of ['pointercancel','lostpointercapture']){
    surface.addEventListener(type,event=>{
      if(points.delete(event.pointerId)){z.moved=true;lastTap=null;}
    },options);
  }
  surface.addEventListener('click',event=>{
    if(!event.detail){z.moved=false;return;} // Activation by keyboard or assistive technology.
    event.stopPropagation();
    if(!touch&&!z.moved)adjustZoom(z.scale>1?0:1,0,0,{x:event.clientX,y:event.clientY});
    z.moved=false;
    menu.hidden=true;
  },options);
  surface.addEventListener('wheel',event=>{
    if(!event.deltaY)return;
    event.preventDefault();
    adjustZoom(event.deltaY>0?-.25:.25,0,0,{x:event.clientX,y:event.clientY});
  },{...options,passive:false});
}

function enlargeCamera(tile){
  if(enlarged?.tile===tile)return exitZoom();
  exitZoom(false);
  const button=$('[data-do^="enlarge:"]',tile);
  const events=new AbortController(), options={signal:events.signal};
  tile.classList.add('enlarged');
  button.innerHTML=icon('minimize');
  button.title=t('Restore view','Restaurar vista');
  button.setAttribute('aria-label',button.title);
  const mapHint=t('Pan overview. Tap, drag or use the arrow keys. Enter centers the image.',
    'Vista general. Toca, arrastra o usa las flechas para moverte. Pulsa Entrar para centrar.');
  tile.insertAdjacentHTML('beforeend',`<button class="zoomMap" type="button" hidden aria-label="${mapHint}" title="${mapHint}">
    <canvas width="320" height="180" aria-hidden="true"></canvas><i aria-hidden="true"></i>
  </button><div class="zoomControls" role="group" aria-label="${t('Digital zoom','Zoom digital')}">
    ${ui.seek===null?'':reviewSelect()+'<i class="sep"></i>'}
    ${btn('zoomOut',t('Zoom out','Alejar'),'minus')}
    ${btn('zoomReset',t('Reset zoom','Restablecer zoom'),'','zoomReadout','1×')}
    ${btn('zoomIn',t('Zoom in','Acercar'),'plus')}
    <i class="sep"></i>${btn('exitZoom',t('Exit enlarged view','Salir de la vista ampliada'),'x')}
  </div>`);
  for(const node of $$('#app header,#app aside,#alarms,#recoveryReminder,.toolbar,#timeline,.feed:not(.enlarged)')){
    if(!node.inert){node.inert=true;node.dataset.zoomInert='';}
  }
  const map=$('.zoomMap',tile);
  const z=enlarged={tile,button,events,scale:1,x:0,y:0,moved:false,map,canvas:$('canvas',map),
    viewport:$('i',map),readout:$('.zoomReadout',tile),plus:$('[data-do=zoomIn]',tile),minus:$('[data-do=zoomOut]',tile)};
  adjustZoom(0);
  z.plus.focus({preventScroll:true});
  bindOverview(z,options);
  bindZoomGestures(z,options);
  const refit=()=>{if(enlarged===z)adjustZoom();};
  const observer=new ResizeObserver(refit);
  observer.observe(tile);
  events.signal.addEventListener('abort',()=>observer.disconnect(),{once:true});
  for(const type of ['loadedmetadata','resize','load']){
    tile.addEventListener(type,refit,{...options,capture:true});
  }
}
