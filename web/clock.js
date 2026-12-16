'use strict';

// Epoch timestamps stay absolute. Only calendar fields and calendar inputs
// cross the recorder's time zone boundary. The offline demo uses the device.
const demoZone=new Intl.DateTimeFormat().resolvedOptions().timeZone||'UTC';
let cachedClock;
function recorderClock() {
  const zone=state?.settings?.timezone||(demo?demoZone:undefined);
  const seconds=Number(state?.settings?.utc_offset_seconds)||0;
  if(cachedClock && zone===cachedClock.zone && seconds===cachedClock.seconds)return cachedClock;
  const fields={year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'};
  const clock={zone,seconds,label:zone,timeZone:zone,shift:0,formats:new Map()};
  if(zone){
    try{clock.parts=new Intl.DateTimeFormat('en-GB',{...fields,timeZone:zone});}
    catch{} // Browser time zone data can lag behind the recorder.
  }
  if(!clock.parts){
    const minutes=Math.floor(Math.abs(seconds)/60);
    clock.label=seconds?'UTC'+(seconds<0?'-':'+')+pad(Math.floor(minutes/60))+':'+pad(minutes%60):'UTC';
    clock.shift=seconds*1000;
    clock.timeZone='UTC';
    clock.parts=new Intl.DateTimeFormat('en-GB',{...fields,timeZone:'UTC'});
  }
  return cachedClock=clock;
}
function recorderZone(){return recorderClock().label;}
function timeFormat(){return state?.settings?.time_format==='24'?'24':'12';}
function recorderLabel(ms,options={dateStyle:'short'}) {
  if(options.timeStyle||options.hour)options={...options,hourCycle:timeFormat()==='12'?'h12':'h23'};
  const clock=recorderClock(),key=locale()+JSON.stringify(options);
  if(!clock.formats.has(key))clock.formats.set(key,new Intl.DateTimeFormat(locale(),{...options,timeZone:clock.timeZone}));
  return clock.formats.get(key).format(ms+clock.shift);
}
function recorderStamp(ms) {
  const clock=recorderClock(),parts={};
  for(const {type,value} of clock.parts.formatToParts(ms+clock.shift))parts[type]=value;
  return `${parts.year}-${parts.month}-${parts.day}T${parts.hour}:${parts.minute}:${parts.second}`;
}

// Find the UTC instants matching a wall time. Offsets on either side of the
// requested date cover both occurrences during a fall-back transition.
function recorderTime(value,preferred) {
  if(!/^\d{4}-\d\d-\d\dT\d\d:\d\d(:\d\d)?$/.test(value))return NaN;
  const target=value.length===16?value+':00':value;
  const wall=Date.parse(target+'Z');
  if(!Number.isFinite(wall))return NaN;
  const offsets=new Set([wall-day,wall,wall+day].map(ms=>Date.parse(recorderStamp(ms)+'Z')-ms));
  const matches=[...offsets].map(diff=>wall-diff).filter(ms=>recorderStamp(ms)===target);
  if(!matches.length)return NaN; // Reject nonexistent times during spring-forward.
  if(Number.isFinite(preferred))matches.sort((a,b)=>Math.abs(a-preferred)-Math.abs(b-preferred));
  else matches.sort((a,b)=>a-b);
  return matches[0];
}
function recorderDay(date) {
  const midnight=Date.parse(date+'T00:00:00Z');
  if(!Number.isFinite(midnight))return [0,0];
  function boundary(wall){
    const label=new Date(wall).toISOString().slice(0,10);
    const start=recorderTime(label+'T00:00');
    if(Number.isFinite(start))return start;
    // Some zones skip midnight. Find the first actual instant of that day.
    let lo=wall-day,hi=wall+day;
    while(hi-lo>1){
      const mid=Math.floor((lo+hi)/2);
      if(dateOf(mid)<label)lo=mid;
      else hi=mid;
    }
    return hi;
  }
  return [boundary(midnight),boundary(midnight+day)];
}
