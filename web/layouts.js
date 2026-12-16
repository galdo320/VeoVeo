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

// Resolve IDs against the latest inventory. A refresh may add or remove
// cameras while the editor is open or after a favorite was saved.
function layoutCameras(order=savedLayouts.current?.order){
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
  if((ui.mode==='single'||oldStart===cameraPage().start)&&before.mode===ui.mode&&before.size===gridCapacity&&
     (ui.mode!=='focus'||before.primary===ui.primary)&&
     tiles.length===list.length&&tiles.every(tile=>order.has(tile.dataset.cam))){
    for(const tile of tiles){
      const index=order.get(tile.dataset.cam);
      tile.style.order=index;
      tile.classList.toggle('layoutLast',index===tiles.length-1);
    }
    if(before.hideSide!==ui.hideSide)setViewerPanels(ui.wall,ui.hideSide);
    const picker=$('#singleCam');
    if(picker)picker.innerHTML=optionsHtml(layoutCameras().map(c=>[c.id,camName(c)]),ui.primary);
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
// scrolling surface even when the list is longer than the viewport.
function layoutTouch(slots,swap,selector='button'){
  let suppressClick=false;
  slots.addEventListener('click',event=>{
    if(suppressClick&&event.detail)event.stopImmediatePropagation();
  },true);
  slots.onpointerdown=event=>{
    if(!event.isPrimary||event.button!==0)return;
    suppressClick=false;
    const grip=event.target.closest('.layoutGrip');
    if(!grip||event.pointerType==='mouse')return;
    const source=grip.closest(selector),events=new AbortController(),options={signal:events.signal};
    const {pointerId,clientX:x,clientY:y}=event;
    let target,tag,frame,left=x,top=y;
    source.draggable=false;
    function highlight(){
      target?.classList.remove('layoutTarget');
      const hit=document.elementFromPoint(left,top)?.closest(selector);
      target=hit!==source&&slots.contains(hit)?hit:null;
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

// Draft the full order, including other pages. Only Save changes a view.
function openCameraOrder(){
  const initial=ui.page==='live'?currentLayout().order:layoutCameras().map(c=>c.id);
  const original=cams().map(c=>c.id), draft=initial.slice();
  popup(t('Camera order','Orden de cámaras'),`<section id="orderEditor">
    <p>${t('Drag a number or use the arrows to move a camera.','Arrastra un número o usa las flechas para mover una cámara.')}</p>
    <ol id="orderRows" aria-labelledby="modalTitle" role="list"></ol>
    <div role="status" id="orderStatus"></div>
    <div class="orderDetails">
      <small>${demo?t('Demo changes last until reload.','Los cambios de prueba duran hasta recargar.'):
        t('Saved in this browser only.','Se guarda solo en este navegador.')}</small>
      <button class="link" id="orderReset" type="button">${t('Reset','Restablecer')}</button>
    </div>
    <div class="orderActions">
      <button class="btn" type="button" data-do="close">${t('Cancel','Cancelar')}</button>
      <button class="btn primary" type="button" id="orderSave">${t('Save order','Guardar orden')}</button>
    </div>
  </section>`);
  const rows=$('#orderRows'), reset=$('#orderReset'), save=$('#orderSave'), status=$('#orderStatus');
  function draw(){
    rows.innerHTML=draft.map((id,i)=>{
      const name=camName(cam(id));
      const arrow=(step,label,disabled)=>`<button type="button" data-step="${step}" class="icon"
        aria-label="${label} · ${name}" title="${label}" ${disabled?'disabled':''}>${icon('chevron-down',17)}</button>`;
      return `<li draggable="true" data-cam="${esc(id)}" tabindex="-1">
        <b class="layoutGrip" aria-hidden="true">${i+1}</b><span>${name}</span>
        ${arrow(-1,t('Move up','Subir'),i===0)}${arrow(1,t('Move down','Bajar'),i===draft.length-1)}
      </li>`;
    }).join('');
    reset.disabled=draft.every((id,i)=>id===original[i]);
    save.disabled=draft.every((id,i)=>id===initial[i]);
  }
  function move(id,to,step){
    const from=draft.indexOf(id);
    if(from===to||from<0||to<0||to>=draft.length)return;
    draft.splice(from,1);
    draft.splice(to,0,id);
    draw();
    const row=rows.children[to];
    const button=step&&$('button[data-step="'+step+'"]:enabled',row);
    (button||row).focus({preventScroll:true});
    row.scrollIntoView({block:'nearest'});
    status.textContent=$('span',row).textContent+' · '+(to+1)+t(' of ',' de ')+draft.length;
  }
  rows.onclick=e=>{
    const button=e.target.closest('button');
    if(!button)return;
    const id=button.closest('li').dataset.cam, step=Number(button.dataset.step);
    move(id,draft.indexOf(id)+step,step);
  };
  rows.onkeydown=e=>{
    const row=e.target.closest('li');
    if(!row||e.metaKey||e.ctrlKey||e.altKey)return;
    const id=row.dataset.cam, i=draft.indexOf(id);
    const destinations={ArrowUp:i-1,ArrowDown:i+1,Home:0,End:draft.length-1};
    if(!Object.hasOwn(destinations,e.key))return;
    e.preventDefault();
    move(id,destinations[e.key],e.target.dataset.step);
  };
  const drop=(from,to)=>move(from,draft.indexOf(to));
  layoutDrag(rows,'li',drop);
  layoutTouch(rows,drop,'li');
  reset.onclick=()=>{
    draft.splice(0,draft.length,...original);
    draw();
    rows.scrollTop=0;
    status.textContent=t('Camera order reset.','Orden de cámaras restablecido.');
  };
  save.onclick=()=>{
    const view=currentLayout(), {start,size}=cameraPage();
    view.order=layoutCameras(draft).map(c=>c.id);
    // Stay on the same grid page and keep a single player on its camera.
    if(view.mode==='focus'||(view.mode==='grid'&&!view.order.slice(start,start+size).includes(view.primary)))
      view.primary=view.order[start]||view.order[0]||'';
    modal.close();
    applyLayout(view);
  };
  draw();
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
