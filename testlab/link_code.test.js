'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');

function browser(url, demo=false) {
  const hits=[];
  const context=vm.createContext({demo,location:new URL(url),TextEncoder,
    t:s=>s,window:{addEventListener(){}},
    fetch(){throw Error('A fragment may not authorize a login');},
    history:{replaceState:(_,__,v)=>hits.push(v)}});
  for(const file of ['screens.js','link-code.js']){
    vm.runInContext(readFileSync(join(__dirname,'../web/',file),'utf8'),context);
  }
  return {hits,context,code:vm.runInContext('scannedCode',context)};
}
test('QR code enforces the exact origin and only accepts an 8 digit fragment',()=>{
  const base='http://veoveo.local:8099/';
  const {context:c}=browser(base);
  assert.match(c.screenQR(base),/^<svg/);
  const svg=c.screenQR(base+'#link-00001234');
  assert.match(svg,/viewBox="0 0 41 41"/);
  assert.doesNotMatch(svg,/https?:|script|00001234|<image/i);
  for(const bad of ['?device=x','?key=secret','#link-1234567','#link-123456789','#link-1234 5678',
    '#link-12345678&x=1','api/login','//example.org/']){
    assert.equal(c.screenQR(base+bad),'');
  }
  assert.equal(c.screenQR('https://example.org/'),'');
  assert.equal(c.screenQR(base.replace('.local','.local.example')),'');
  const long='https://'+'a'.repeat(61)+'.example.org/';
  assert.equal(browser(long).context.screenQR(long),'');
});
test('only approved local networks or HTTPS, QR omitted for loopback',()=>{
  for(const host of ['localhost','[::1]','127.0.0.1','veoveo.local:8099',
    '10.0.0.0','192.168.0.0','100.64.0.0','172.16.0.0','[fd20::1]']){
    const base='http://'+host+'/';
    const c=browser(base).context;
    assert.equal(c.canLinkHere(),true);
    assert.equal(!!c.screenQR(base),!['localhost','[::1]','127.0.0.1'].includes(host));
  }
  for(const url of ['http://127.example.org/','http://10.example.org/','http://veoveo.local.example.org/',
    'http://198.51.100.3/','http://172.32.0.1/','http://100.128.0.1/','file:///']){
    const c=browser(url).context;
    assert.equal(c.canLinkHere(),false);
    assert.equal(c.screenQR(url),'');
  }
  assert.equal(browser('https://example.org/').context.canLinkHere(),true);
});
test('a scan only offers a code and removes it from browser history',()=>{
  const url='https://example.org/#link-00123456';
  const {hits,code}=browser(url);
  assert.equal(code,'00123456');
  assert.deepEqual(hits,['/']);
  assert.equal(browser(url,true).code,'');
  assert.equal(browser(url.replace('https','http')).code,'');
  assert.equal(browser(url+'7').code,'');
  assert.equal(browser(url.replace('#','?')).code,'');
});
