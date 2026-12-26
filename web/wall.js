'use strict';

// A temporary monitor, independent of page size, favorites and the expanded workspace.
let videoWall=null;
let wallScale=pref('wallScale')||null;
function wallButton(){
  const title=ui.seek===null?t('Full screen · All cameras','Pantalla completa · Todas las cámaras'):
    t('Full screen · Current playback','Pantalla completa · Reproducción actual');
  return btn('fullscreen',title,'videoWall','btn fullScreen','<span>'+t('Full screen','Pantalla completa')+'</span>');
}

// Maximize the area occupied by complete images. On ties prefer fewer empty slots,
// then the shape closest to the screen. No hard limit on the number of tiles.
function wallLayout(count,width,height,ratio=16/9){
  let best=null;
  for(let cols=1;cols<=count;cols++){
    const rows=Math.ceil(count/cols);
    const w=width/cols,h=height/rows;
    const size=Math.min(w,h*ratio),empty=rows*cols-count,delta=Math.abs(Math.log(w/h/ratio));
    if(!best||size>best.size+.01||(Math.abs(size-best.size)<.01&&
        (empty<best.empty||empty===best.empty&&delta<best.delta))){
      best={cols,rows,size,empty,delta};
    }
  }
  return best;
}
function wallRatio(tile){
  const media=$('.media :is(video,img):not([hidden],[aria-hidden="true"])',tile);
  if(media?.videoWidth&&media.videoHeight)return media.videoWidth/media.videoHeight;
  if(media?.naturalWidth&&media.naturalHeight)return media.naturalWidth/media.naturalHeight;
  const c=cam(tile.dataset.cam);
  return c?.width&&c.height?c.width/c.height:16/9;
}
function fitWall(){
  if(!videoWall)return;
  const {grid,tiles}=videoWall;
  const width=app.clientWidth,height=app.clientHeight;
  if(!width||!height||!tiles.length)return;
  const ratios=tiles.map(wallRatio);
  const narrow=Math.min(...ratios),wide=Math.max(...ratios);
  const ratio=Math.max(narrow,Math.min(16/9,wide));
  const {cols,rows}=wallLayout(tiles.length,width,height,ratio);
  // Fill a landscape 2x2 by default when only the edges would be lost.
  // On tall phones and ultrawide displays preserve the field of view.
  const aspect=(width/cols)/(height/rows);
  videoWall.crop=wallScale===null?ui.seek===null&&tiles.length===4&&cols===2&&
    Math.min(aspect/wide,narrow/aspect)>=.85:wallScale==='fill';
  videoWall.drawFit();
  // Fit the wall as a single image. Keep any unused space at its perimeter.
  // For mixed aspect ratios, trim only the margins shared by every stream.
  const fitRatio=Math.max(narrow,Math.min(aspect,wide))*cols/rows;
  grid.style.setProperty('--wall-width',videoWall.crop?'100%':Math.min(width,height*fitRatio)+'px');
  grid.style.setProperty('--wall-height',videoWall.crop?'100%':Math.min(height,width/fitRatio)+'px');
  grid.style.setProperty('--wall-columns',cols*2);
  grid.style.setProperty('--wall-rows',rows);
  const last=tiles.length%cols;
  tiles.forEach((tile,index)=>{
    const offset=last&&index>=tiles.length-last?cols-last:0;
    tile.style.gridColumn=(1+2*(index%cols)+offset)+' / span 2';
    tile.style.gridRow=String(1+Math.floor(index/cols));
  });
}
function revealWall(){
  if(!videoWall)return;
  app.classList.remove('wallIdle');
  clearTimeout(videoWall.timer);
  videoWall.timer=setTimeout(()=>{
    if(videoWall&&!videoWall.bar.querySelector(':focus-visible,select:focus'))app.classList.add('wallIdle');
  },2500);
}
function mountVideoWall(){
  const wall=videoWall,grid=$('#grid');
  wall.observer?.disconnect();
  wall.bar?.remove();
  wall.grid=grid;
  app.classList.add('videoWall');
  const current=new Map($$('.feed',grid).map(tile=>[tile.dataset.cam,tile]));
  // Playback stays on the exact cameras covered by the active timeline.
  const list=ui.seek===null?layoutCameras():visible();
  let slots=Math.max(0,9-current.size);
  wall.tiles=list.map(c=>{
    if(current.has(c.id))return current.get(c.id);
    grid.insertAdjacentHTML('beforeend',feedTile(c,false));
    const tile=grid.lastElementChild;
    tile.classList.add('wallExtra');
    // Additional main feeds beyond the recorder's WebRTC pool use its existing HLS.
    if(slots>0)slots--;
    else tile.dataset.wallHls='true';
    attachFeed(tile,c);
    return tile;
  });
  grid.inert=true;
  const bar=document.createElement('div');
  bar.className='wallControls';
  bar.setAttribute('role','group');
  bar.setAttribute('aria-label',t('Full screen','Pantalla completa'));
  bar.innerHTML=`<span>${icon('layout-grid',16)}${list.length}</span>
    ${ui.seek===null?'':reviewSelect()}
    <div class="wallScale" role="group" aria-label="${t('Video size','Tamaño de video')}">
      <button type="button" class="wallFit" data-scale="fit" title="${t('Show the entire image','Mostrar la imagen completa')}">
        ${icon('frameFit',16)}${t('Fit','Ajustar')}</button>
      <button type="button" class="wallFill" data-scale="fill" title="${t('Fill each tile, cropping the right or bottom edge','Rellenar cada cuadro recortando el borde derecho o inferior')}">
        ${icon('maximize',16)}${t('Fill','Rellenar')}</button>
    </div>
    <button type="button" class="wallExit">${icon('minimize',18)}${t('Exit','Salir')}</button>`;
  const choices=$$('[data-scale]',bar);
  wall.drawFit=()=>{
    app.classList.toggle('wallCrop',wall.crop);
    for(const button of choices){
      button.setAttribute('aria-pressed',String(button.dataset.scale===(wall.crop?'fill':'fit')));
    }
  };
  for(const button of choices)button.onclick=()=>{
    wallScale=button.dataset.scale;
    pref('wallScale',wallScale);
    fitWall();
    revealWall();
  };
  $('.wallExit',bar).onclick=()=>leaveVideoWall();
  wall.bar=bar;
  bar.onfocusout=revealWall;
  app.append(bar);
  wall.observer=new ResizeObserver(fitWall);
  wall.observer.observe(app);
  // The actual decoded dimensions may arrive after the wall opens.
  grid.addEventListener('resize',fitWall,true);
  grid.addEventListener('load',fitWall,true);
  fitWall();
  revealWall();
}
const nativeWall=()=>document.fullscreenElement||document.webkitFullscreenElement;
function enterVideoWall(){
  if(videoWall||!$('#grid')||!cams().length||modal.open||enlarged)return;
  const wall=videoWall={crop:false,wide:wideGrid.matches};
  // Request within the click gesture. The CSS viewport remains usable on iPhone
  // and in browsers that refuse native full screen.
  const request=app.requestFullscreen||app.webkitRequestFullscreen;
  if(request)try{request.call(app)?.catch(()=>{});}catch{}
  for(const name of ['pointermove','pointerdown','focusin','keydown'])app.addEventListener(name,revealWall);
  mountVideoWall();
}
function leaveVideoWall(restore=true){
  if(!videoWall)return;
  const wall=videoWall;
  videoWall=null;
  clearTimeout(wall.timer);
  wall.observer.disconnect();
  wall.grid.removeEventListener('resize',fitWall,true);
  wall.grid.removeEventListener('load',fitWall,true);
  for(const name of ['pointermove','pointerdown','focusin','keydown'])app.removeEventListener(name,revealWall);
  if(nativeWall()===app){
    const exit=document.exitFullscreen||document.webkitExitFullscreen;
    try{exit?.call(document)?.catch(()=>{});}catch{}
  }
  players=players.filter(p=>{
    if(!p.media.parentElement?.classList.contains('wallExtra'))return true;
    disposePlayer(p);
    return false;
  });
  wall.bar.remove();
  for(const tile of wall.tiles){
    if(tile.classList.contains('wallExtra'))tile.remove();
    else{tile.style.removeProperty('grid-column');tile.style.removeProperty('grid-row');}
  }
  wall.grid.inert=false;
  wall.grid.style.removeProperty('--wall-width');
  wall.grid.style.removeProperty('--wall-height');
  wall.grid.style.removeProperty('--wall-columns');
  wall.grid.style.removeProperty('--wall-rows');
  app.classList.remove('videoWall','wallCrop','wallIdle');
  if(!restore)return;
  if(wall.wide!==wideGrid.matches&&ui.mode==='grid'&&cams().length>4)render();
  $('[data-do="fullscreen"]')?.focus({preventScroll:true});
  moveCursor(ui.seek??now());
}
for(const name of ['fullscreenchange','webkitfullscreenchange']){
  document.addEventListener(name,()=>{
    if(videoWall&&!nativeWall())leaveVideoWall();
  });
}
