'use strict';
// Local QR symbol, version 4-L (one block of 80 data + 20 parity bytes).
// Fixed mask 0. Long or nonlocal addresses keep the numeric option.
function screenQR(address){
  if(!canLinkHere()||!address.startsWith(location.origin+'/')||
     !/^(?:#link-[0-9]{8})?$/.test(address.slice(location.origin.length+1))||
     /^(?:localhost|127\..+|\[::1\])$/.test(location.hostname))return '';
  const raw=new TextEncoder().encode(address);
  if(raw.length>78)return '';
  const values=[], data=[];
  function append(value,length){
    for(let i=length-1;i>=0;i--)values.push(value>>i&1);
  }
  append(4,4);append(raw.length,8);
  for(const v of raw)append(v,8);
  append(0,4);
  for(let i=0;i<values.length;i+=8)data.push(values.slice(i,i+8).reduce((x,b)=>2*x+b,0));
  for(let pad=0;data.length<80;pad++)data.push(pad%2?17:236);
  function product(a,b){
    let out=0;
    for(;b;b>>=1){if(b&1)out^=a;a=(a<<1)^((a&128)?0x11d:0);}
    return out;
  }
  let gen=[1];
  for(let k=0,root=1;k<20;k++,root=product(root,2)){
    const next=Array(gen.length+1).fill(0);
    gen.forEach((v,i)=>{next[i]^=v;next[i+1]^=product(v,root);});
    gen=next;
  }
  const ecc=Array(20).fill(0);
  for(const v of data){
    const scale=v^ecc.shift();
    ecc.push(0);
    for(let i=0;i<20;i++)ecc[i]^=product(gen[i+1],scale);
  }
  values.length=0;
  for(const v of [...data,...ecc])append(v,8);
  const n=33,m=Array.from({length:n},()=>Array(n).fill(null));
  function square(x,y,r){
    for(let i=-r;i<=r;i++)for(let j=-r;j<=r;j++){
      if(x+i<0||y+j<0||x+i>=n||y+j>=n)continue;
      const d=Math.max(Math.abs(i),Math.abs(j));
      m[y+j][x+i]=r===4?(d===3||d<=1):d!==1;
    }
  }
  for(let i=8;i<n-8;i++)m[i][6]=m[6][i]=!(i%2);
  square(3,3,4);square(n-4,3,4);square(3,n-4,4);square(26,26,2);
  const f=i=>(0x77c4>>i)&1;
  for(let i=0;i<8;i++){
    m[i<6?i:i+1][8]=f(i);m[8][n-1-i]=f(i);
  }
  for(let i=8;i<15;i++){
    m[8][i===8?7:14-i]=f(i);m[n-15+i][8]=f(i);
  }
  m[n-8][8]=true;
  let up=true,k=0,path='';
  for(let right=n-1;right>0;right-=2){
    if(right===6)right--;
    for(let step=0;step<n;step++){
      const y=up?n-step-1:step;
      for(const x of [right,right-1]){
        if(m[y][x]===null)m[y][x]=(values[k++]||0)^((x+y)%2===0);
      }
    }
    up=!up;
  }
  m.forEach((row,y)=>row.forEach((on,x)=>{if(on)path+=`M${x+4} ${y+4}h1v1h-1Z`;}));
  return `<svg class="linkQR" role="img" aria-label="${t('Scan with your phone','Escanea con tu teléfono')}"
    viewBox="0 0 41 41" shape-rendering="crispEdges"><path fill="white" d="M0 0h41v41H0z"/><path fill="black" d="${path}"/></svg>`;
}
