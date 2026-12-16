'use strict';

// Layouts are private to this browser. Persist only user-chosen titles,
// recorder IDs and display options. Demo changes end when the page closes.
const layoutKey='layouts.v1';
function readLayouts(){
  const clean=view=>{
    if(!Array.isArray(view?.order)||!['grid','focus','single'].includes(view.mode))return;
    const order=[...new Set(view.order.filter(id=>typeof id==='string'&&/^[a-z0-9][a-z0-9_-]{0,31}$/.test(id)))];
    if(order.length)return {order,primary:order.includes(view.primary)?view.primary:order[0],
      mode:view.mode,size:view.size===9?9:4,hideSide:view.hideSide===true};
  };
  let data;
  try{if(!demo)data=JSON.parse(pref(layoutKey));}catch{}
  const favorites=[];
  if(Array.isArray(data?.favorites))for(const item of data.favorites){
    const view=clean(item);
    if(view&&typeof item.name==='string'&&item.name.trim()&&item.name.length<=40)
      favorites.push({...view,name:item.name.trim()});
  }
  return {current:clean(data?.current),favorites};
}
const savedLayouts=readLayouts();
function setLayout(view){
  ui.mode=view.mode;
  ui.primary=view.primary;
  ui.hideSide=view.hideSide;
  gridCapacity=view.size;
}
if(savedLayouts.current)setLayout(savedLayouts.current);

function layoutCameras(){
  // Keep camera management, discovery and the recorder's own ordering intact.
  const order=savedLayouts.current?.order;
  if(!order)return cams();
  const remaining=new Map(cams().map(c=>[c.id,c])), result=[];
  for(const id of order)if(remaining.has(id)){
    result.push(remaining.get(id));
    remaining.delete(id);
  }
  return result.concat([...remaining.values()]);
}
function currentLayout(){
  const order=layoutCameras().map(c=>c.id);
  if(ui.mode==='focus'){
    const list=visible().map(c=>c.id);
    order.splice(cameraPage().start,list.length,...list);
  }
  return {order,primary:ui.primary,mode:ui.mode,size:gridCapacity,hideSide:ui.hideSide};
}
function persistLayouts(){
  refreshShortcuts();
  if(demo)return;
  const value=JSON.stringify(savedLayouts);
  pref(layoutKey,value);
  if(pref(layoutKey)!==value){
    const msg=t('Browser storage unavailable. Changes will last until reload.',
      'Almacenamiento del navegador no disponible. Los cambios durarán hasta que recargues.');
    const status=$('#layoutStatus');
    if(status)status.textContent=msg;else toast(msg);
  }
}
function applyLayout(view){
  const before=currentLayout(), oldStart=cameraPage().start;
  savedLayouts.current=view;
  setLayout(view);
  if(!cam(ui.primary))ui.primary=layoutCameras()[0]?.id||'';
  const list=visible(), tiles=$$('#grid .feed');
  const order=new Map(list.map((c,i)=>[c.id,i]));
  if(!order.has(ui.sound))ui.sound='';
  // Reordering must not detach an active video. Only rebuild when the set of
  // players, focused stream or toolbar controls actually change.
  if(oldStart===cameraPage().start&&before.mode===ui.mode&&before.size===gridCapacity&&
     (ui.mode!=='focus'||before.primary===ui.primary)&&
     tiles.length===list.length&&tiles.every(tile=>order.has(tile.dataset.cam))){
    for(const tile of tiles){
      const index=order.get(tile.dataset.cam);
      tile.style.order=index;
      tile.classList.toggle('layoutLast',index===tiles.length-1);
    }
    if(before.hideSide!==ui.hideSide)setViewerPanels(ui.wall,ui.hideSide);
    paintTracks();
  }else render();
  savedLayouts.current=currentLayout();
  persistLayouts();
}
function swapCameras(first,second){
  const view=currentLayout(), {order}=view;
  const a=order.indexOf(first), b=order.indexOf(second);
  if(a===b||a<0||b<0)return;
  const {start,size}=cameraPage();
  [order[a],order[b]]=[second,first];
  if(ui.mode==='focus'||!order.slice(start,start+size).includes(ui.primary))view.primary=order[start];
  applyLayout(view);
}

function layoutTools(){
  const title=t('Camera layouts','Distribuciones de cámaras');
  return `<button class="btn square" type="button" id="layoutTools" aria-haspopup="dialog"
    aria-label="${title}" title="${title}">${icon('bookmark')}<span>${t('Layouts','Distribuciones')}</span></button>`;
}
// Only accept drags originating in this group. No camera details leave the page.
function layoutDrag(container,selector,swap){
  let source,target;
  function clear(){
    source?.classList.remove('layoutSource');
    target?.classList.remove('layoutTarget');
    source=target=null;
  }
  container.ondragstart=e=>{
    if(enlarged||!(source=e.target.closest(selector))){e.preventDefault();return;}
    e.dataTransfer.effectAllowed='move';
    e.dataTransfer.setData('text/plain','');
    source.classList.add('layoutSource');
  };
  container.ondragover=e=>{
    if(!source)return;
    e.preventDefault();
    target?.classList.remove('layoutTarget');
    target=e.target.closest(selector);
    if(target&&target!==source)target.classList.add('layoutTarget');
  };
  container.ondrop=e=>{
    if(!source)return;
    e.preventDefault();
    const from=source.dataset.cam,to=e.target.closest(selector)?.dataset.cam;
    clear();
    if(to&&to!==from)swap(from,to);
  };
  container.ondragend=clear;
}
// Only the numbered grip owns a touch drag. The camera name remains a normal
// scrolling surface, and a tap on either part still selects the camera.
function layoutTouch(slots,swap){
  let suppressClick=false;
  slots.addEventListener('click',event=>{
    if(suppressClick&&event.detail)event.stopImmediatePropagation();
  },true);
  slots.onpointerdown=event=>{
    if(!event.isPrimary||event.button!==0)return;
    suppressClick=false;
    const grip=event.target.closest('.layoutGrip');
    if(!grip||event.pointerType==='mouse')return;
    const source=grip.closest('button'),events=new AbortController(),options={signal:events.signal};
    const {pointerId,clientX:x,clientY:y}=event;
    let target,tag,frame,left=x,top=y;
    source.draggable=false;
    function highlight(){
      target?.classList.remove('layoutTarget');
      const hit=document.elementFromPoint(left,top)?.closest('#layoutSlots button');
      target=hit!==source?hit:null;
      target?.classList.add('layoutTarget');
    }
    function scroll(){
      const box=slots.getBoundingClientRect();
      if(left>=box.left&&left<=box.right&&top>=box.top&&top<=box.bottom){
        const step=top<box.top+20?-5:top>box.bottom-20?5:0;
        if(step){
          slots.scrollTop+=step;
          highlight();
        }
      }
      frame=requestAnimationFrame(scroll);
    }
    function finish(e){
      if(e.type!=='close'&&e.pointerId!==pointerId)return;
      events.abort();
      source.draggable=true;
      if(!tag)return;
      cancelAnimationFrame(frame);
      tag.remove();
      source.classList.remove('layoutSource');
      if(e.type==='pointerup'){
        left=e.clientX;top=e.clientY;
        highlight();
      }
      target?.classList.remove('layoutTarget');
      if(target&&e.type==='pointerup')swap(source.dataset.cam,target.dataset.cam);
    }
    document.addEventListener('pointermove',e=>{
      if(e.pointerId!==pointerId)return;
      left=e.clientX;top=e.clientY;
      if(!tag){
        if(Math.hypot(left-x,top-y)<7)return;
        suppressClick=true;
        source.classList.add('layoutSource');
        tag=document.createElement('div');
        tag.className='layoutDragTag';
        tag.setAttribute('aria-hidden','true');
        tag.textContent=$('span',source).textContent;
        modal.append(tag);
        scroll();
      }
      const pad=tag.offsetWidth/2+8;
      tag.style.left=Math.min(innerWidth-pad,Math.max(pad,left))+'px';
      tag.style.top=Math.max(tag.offsetHeight+8,top-30)+'px';
      highlight();
    },options);
    for(const type of ['pointerup','pointercancel','lostpointercapture'])document.addEventListener(type,finish,options);
    modal.addEventListener('close',finish,options);
  };
}
function bindLayouts(){
  $('#layoutTools').onclick=openLayouts;
  const grid=$('#grid');
  if(grid.childElementCount>1&&matchMedia('(any-pointer:fine)').matches){
    for(const action of $$('.feedAction',grid))action.draggable=true;
    layoutDrag(grid,'.feed',swapCameras);
  }
}

function openLayouts(){
  const title=t('Camera layouts','Distribuciones de cámaras');
  const description=view=>view.mode==='grid'?t('Grid','Cuadrícula')+' · '+(view.size===9?'3 × 3':'2 × 2'):
    view.mode==='focus'?t('Focus','Enfoque'):t('Single','Una cámara');
  popup(title,`<section class="layoutEditor">
    <div class="row spread"><strong>${t('Camera order','Orden de cámaras')}</strong>
      <button class="link" id="resetOrder" type="button">${t('Reset order','Restablecer orden')}</button></div>
    <p>${t('Drag a number onto another camera, or tap two cameras to swap them.','Arrastra un número a otra cámara o toca dos cámaras para intercambiarlas.')}</p>
    <div id="layoutSlots"></div>
    <form id="saveLayout">
      <label for="layoutName">${t('Save current layout','Guardar distribución actual')} · ${description(currentLayout())}</label>
      <div class="row"><input id="layoutName" placeholder="${t('Layout name','Nombre de la distribución')}" maxlength="40" autocomplete="off" required>
        <button class="btn primary">${icon('bookmark',16)}${t('Save','Guardar')}</button></div>
    </form>
    <small id="layoutStatus" role="status">${demo?t('Demo layouts last until reload.','Las distribuciones de prueba duran hasta recargar.'):
      t('Saved on this browser only.','Solo se guarda en este navegador.')}</small>
    <div id="layoutFavorites"></div>
    <button class="btn" data-do="close">${t('Done','Listo')}</button>
  </section>`,true);
  const slots=$('#layoutSlots'), list=$('#layoutFavorites'), status=$('#layoutStatus');
  const {favorites}=savedLayouts;
  let selected='';
  function drawSlots(){
    selected='';
    const {start,end}=cameraPage();
    const view=currentLayout();
    slots.innerHTML=view.order.map((id,i)=>`<button type="button" data-cam="${esc(id)}"
      draggable="true" aria-pressed="false" class="${i>=start&&i<end?'inView':''}">
      <b class="layoutGrip">${i+1}</b><span>${camName(cam(id))}</span><i aria-hidden="true"></i></button>`).join('');
    $('#resetOrder').disabled=cams().every((c,i)=>c.id===view.order[i]);
  }
  function swap(a,b){
    status.textContent=t('Camera positions swapped.','Posiciones intercambiadas.');
    swapCameras(a,b);
    drawSlots();
    $$('button',slots).find(el=>el.dataset.cam===a)?.focus({preventScroll:true});
  }
  slots.onclick=e=>{
    const button=e.target.closest('button');
    if(!button)return;
    const id=button.dataset.cam;
    if(selected&&selected!==id)return swap(selected,id);
    selected=selected?'':id;
    button.setAttribute('aria-pressed',String(!!selected));
    status.textContent=selected?t('Select another camera to swap.','Selecciona otra cámara para intercambiarlas.'):'';
  };
  layoutDrag(slots,'button',swap);
  layoutTouch(slots,swap);
  $('#resetOrder').onclick=()=>{
    const view=currentLayout();
    view.order=cams().map(c=>c.id);
    if(view.mode==='focus')view.primary=view.order[cameraPage().start];
    applyLayout(view);
    status.textContent=t('Camera order restored.','Orden de cámaras restablecido.');
    drawSlots();
  };
  function drawFavorites(){
    list.hidden=!favorites.length;
    list.innerHTML=`<strong>${t('Favorites','Favoritas')}</strong>`+favorites.map((view,i)=>
      `<div class="row">
        <button type="button" data-load-layout="${i}">${icon('bookmark',17)}<span>${esc(view.name)}</span>
          <small>${description(view)}</small>${icon('chevron-right',16)}</button>
        <button type="button" class="icon" data-delete-layout="${i}"
          aria-label="${t('Delete','Borrar')} ${esc(view.name)}">${icon('trash-2',17)}</button></div>`).join('');
  }
  list.onclick=e=>{
    const button=e.target.closest('button');
    if(!button)return;
    const {loadLayout,deleteLayout}=button.dataset;
    if(loadLayout!==undefined){
      const view=favorites[loadLayout];
      if(!view.order.some(id=>cam(id))){
        status.textContent=t('These cameras are no longer available.','Estas cámaras ya no están disponibles.');
        return;
      }
      modal.close();
      applyLayout(view);
      return;
    }
    if(!confirm(t('Delete layout','¿Borrar distribución')+' “'+favorites[deleteLayout].name+'”?'))return;
    favorites.splice(Number(deleteLayout),1);
    status.textContent=t('Layout deleted.','Distribución borrada.');
    persistLayouts();
    drawFavorites();
  };
  $('#saveLayout').onsubmit=e=>{
    e.preventDefault();
    const input=$('#layoutName'), name=input.value.trim();
    if(!name){input.value='';input.reportValidity();return;}
    const i=favorites.findIndex(view=>view.name.toLowerCase()===name.toLowerCase());
    if(i>=0&&!confirm(t('Replace layout','¿Reemplazar distribución')+' “'+favorites[i].name+'”?'))return;
    if(i>=0)favorites.splice(i,1);
    savedLayouts.current=currentLayout();
    favorites.unshift({...savedLayouts.current,name});
    input.value='';
    status.textContent=t('Layout saved.','Distribución guardada.');
    persistLayouts();
    drawFavorites();
  };
  drawSlots();
  drawFavorites();
}
