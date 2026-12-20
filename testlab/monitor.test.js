'use strict';

const test=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const vm=require('node:vm');

const ctx=vm.createContext({esc:String,t:en=>en,recorderLabel:()=> 'stamp'});
vm.runInContext(readFileSync(join(__dirname,'../web/monitor.js'),'utf8'),ctx);
const report={
  segments:3, sample:{status:'busy'}, recorder_gaps:{count:0},
  gaps:{count:1,total_ms:12700,last_start_ms:1000,last_duration_ms:12700}
};

test('an overlap is separate from the gap and never cancels it',()=>{
  const html=ctx.recordingReport({...report,overlap_after_last_gap_ms:12700,overlap_before_last_gap_ms:13000});
  assert.match(html,/1 · 12\.7 s/);
  assert.match(html,/stamp · 12\.7 s/);
  assert.match(html,/Overlap of the previous two files<\/span><strong>13\.0 s/);
  assert.match(html,/Overlap of the next two files<\/span><strong>12\.7 s/);
});

test('only measured overlaps are shown, including zero',()=>{
  for(const value of [null,undefined])
    assert.doesNotMatch(ctx.recordingReport({...report,overlap_after_last_gap_ms:value}),/Overlap/);
  assert.match(ctx.recordingReport({...report,overlap_after_last_gap_ms:0}),/Overlap of the next two files<\/span><strong>0\.0 s/);
  assert.doesNotMatch(ctx.recordingReport({...report,gaps:{count:0}}),/Last gap|Overlap/);
});

test('RTSP comparison distinguishes unaligned input from equal payloads',()=>{
  assert.match(ctx.inputReport({status:'unaligned'}),/could not be aligned/);
  assert.match(ctx.inputReport({status:'stopped'}),/priority/);
  const html=ctx.inputReport({status:'equal',matches:411,idrs:14,rtp_missing:2,camera_only:0,recorder_only:0,seconds:60});
  assert.match(html,/samples match/);
  assert.match(html,/411/);
  assert.match(html,/damaged video/);
});
