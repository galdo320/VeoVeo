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

test('comparison separates video input gaps from recorder gaps and shorter IDRs',()=>{
  const html=ctx.inputReport({status:'different',matches:100,idrs:4,rtp_missing:5,video_rtp_missing:0,
    camera_only:1,recorder_only:1,seconds:60,camera_shorter:0,recorder_shorter:1,same_ends:1,unpaired:0});
  assert.match(html,/Missing RTP · video probe<\/span><strong>0</);
  assert.match(html,/Shorter IDR slices · recorder<\/span><strong>1</);
  assert.match(html,/matching both ends<\/span><strong>1</);
  assert.doesNotMatch(html,/undefined/);
});

test('camera reception counters distinguish audio and video without inventing missing data',()=>{
  const report={rtp_monitor:true,rtp_video:{packets:200,missing:1,reordered:5,incomplete_idr:1}};
  const row=(label,n)=>label+'='+n+'|';
  assert.equal(ctx.receptionRows({},row),'');
  assert.equal(ctx.receptionRows({...report,rtp_monitor:false},row),'');
  const video=ctx.receptionRows(report,row);
  assert.match(video,/Video packets missing · this connection=1/);
  assert.match(video,/order=5/);
  assert.match(video,/keyframes detected=1/);
  assert.doesNotMatch(video,/audio/);
  assert.match(ctx.receptionRows({...report,rtp_audio:{missing:0}},row),/audio packets · this connection=0/);
  assert.equal(ctx.receptionRows({...report,rtp_audio:{missing:'<script>'}},row),video);
  assert.equal(ctx.receptionRows({...report,incomplete_tails:'<script>'},row),video);
  const tail='Incomplete final pictures · total=2|';
  assert.equal(ctx.receptionRows({...report,incomplete_tails:2},row),video+tail);
  assert.equal(ctx.receptionRows({rtp_monitor:true,incomplete_tails:2},row),tail);
  assert.equal(ctx.receptionRows({...report,video_resyncs:-1,video_clock_changes:'123'},row),video);
  assert.equal(ctx.receptionRows({...report,video_resyncs:0,video_clock_changes:0},row),video);
  assert.equal(ctx.receptionRows({rtp_monitor:true,video_resyncs:1,video_clock_changes:3},row),
    'Video sequences recovered · total=1|Video clock changes · total=3|');
});
