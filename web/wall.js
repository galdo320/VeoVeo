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
function fitWall(){
  if(!videoWall)return;
  const {grid,tiles}=videoWall;
  if(!grid?.clientWidth||!grid.clientHeight||!tiles.length)return;
  const {cols,rows}=wallLayout(tiles.length,grid.clientWidth,grid.clientHeight);
  // Fill a landscape 2x2 by default when only the edges would be lost.
  // On tall phones and ultrawide displays preserve the field of view.
  const aspect=(grid.clientWidth/cols)/(grid.clientHeight/rows)/(16/9);
  videoWall.crop=wallScale===null?ui.seek===null&&tiles.length===4&&cols===2&&
    Math.min(aspect,1/aspect)>=.85:wallScale==='fill';
  videoWall.drawFit();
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
    if(videoWall&&!videoWall.bar.querySelector(':focus-visible'))app.classList.add('wallIdle');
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
    <button type="button" class="wallFit"></button>
    <button type="button" class="wallExit">${icon('minimize',18)}${t('Exit','Salir')}</button>`;
  const fit=$('.wallFit',bar);
  wall.drawFit=()=>{
    app.classList.toggle('wallCrop',wall.crop);
    fit.innerHTML=icon(wall.crop?'frameFit':'maximize',16)+(wall.crop?t('Fit','Ajustar'):t('Fill','Rellenar'));
    fit.title=wall.crop?t('Show the entire image','Mostrar la imagen completa'):t('Fill each tile by cropping the edges','Rellenar cada cuadro recortando los bordes');
  };
  fit.onclick=()=>{
    wallScale=wall.crop?'fit':'fill';
    pref('wallScale',wallScale);
    fitWall();
    revealWall();
  };
  $('.wallExit',bar).onclick=()=>leaveVideoWall();
  wall.bar=bar;
  app.append(bar);
  wall.observer=new ResizeObserver(fitWall);
  wall.observer.observe(grid);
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
