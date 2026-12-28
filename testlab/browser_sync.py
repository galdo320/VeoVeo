"""Measure the same 20 fps optical clock in every visible recording tile.
Only generated footage, an isolated index and a loopback browser.
Run python3 -m testlab.browser_sync. VEO_TEST_FULL_SIZE=1 for 2688x1520.
VEO_TEST_WALL selects 2 to 9 independent media timelines; the default is 4.
VEO_TEST_BOUNDARY=1 exercises a real missing second in one of four movies.
VEO_TEST_CONTINUITY=1 crosses adjacent files twice in real time.
VEO_TEST_SWITCH=1 changes speed in motion with one audio track selected.
"""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import secrets
import statistics
import subprocess as sp
from unittest.mock import patch

from testlab import browser_past_grid as grid
from nvr import common as C, record

PHASES = (0, 3, 7, 21, 19, 5, 14, 27, 10)
W, H = grid.WIDTH, grid.HEIGHT


def generate(folder, phase):
    # Every symbol is a full source frame, never the requested seek time.
    # A control row in negative and a fixed white guard detect missing video.
    body = [f'smptebars=size={W}x{H}:rate=20']
    unit = 2*int(W/72)
    for i in range(12):
        bit = '1' if i == 0 else f'mod(floor(mod(n+{phase},1200)/{1<<(i-1)}),2)'
        x = 2*round((.26+.04*i)*W/2)-unit//2
        for y, flag in ((H//2, bit), (round(H*.56579), f'1-({bit})')):
            box = f'drawbox=x={x}:y={y-unit//2}:w={unit}:h={unit}:t=fill:c='
            body.extend((box+'black', box+f"white:enable='{flag}'"))
    pattern = str(folder/f'{C.now_ms()}-{secrets.token_hex(8)}-%08d.part')
    sp.run([C.FFMPEG,'-nostdin','-v','error','-filter_threads','1',
            '-f','lavfi','-i',','.join(body),'-f','lavfi','-i',f'sine=frequency={440+phase*10}:sample_rate=16000',
            '-map','0:v:0','-map','1:a:0','-t','60','-c:v','libx264','-preset','ultrafast','-threads','2','-g','40','-sc_threshold','0','-bf','0',
            '-pix_fmt','yuv420p','-c:a','aac','-b:a','48k','-f','segment','-segment_time','60',
            '-reset_timestamps','1','-segment_format','mp4','-segment_format_options',
            'movflags=+frag_keyframe+empty_moov+default_base_moof:flush_packets=1',pattern],timeout=110,check=True)
    return Path(pattern%0)


def timed_tone(source,phase,incoming):
    """1 kHz per second, wrapped every 4 s to fit even 16 kHz AAC.

    The original movie starts with one AAC packet of priming (64 ms).
    Keep its video bytes and align the new sweep to that same timeline.
    """
    dest=incoming/(secrets.token_hex(8)+'.sweep')
    t=f'mod(t+{4+phase/20-.064:.6f},4)'
    wave=f"aevalsrc='0.125*sin(2*PI*(700*{t}+500*{t}*{t}))':s=16000:d=60"
    sp.run([C.FFMPEG,'-nostdin','-v','error','-i',str(source),'-f','lavfi','-i',wave,
            '-map','0:v','-map','1:a','-c:v','copy','-c:a','aac','-b:a','64k','-movflags',
            '+frag_keyframe+empty_moov+default_base_moof','-f','mp4',str(dest)],
           timeout=20,check=True)
    return dest


def populate(db,target):
    index=record.Indexer()
    starts={i:{} for i in range(4)}
    for cam,phase in zip(grid.CAMERAS,PHASES):
        db.execute("INSERT INTO cameras(id,name,url_main,video_codec,audio_codec,width,height,added_ms) "
                   "VALUES (?,?,?,'h264','aac',?,?,?)",(cam,cam,'',W,H,target-90000))
        incoming=Path(C.cam_dir(cam))/'.incoming'
        incoming.mkdir(parents=True,exist_ok=True)
        source=generate(incoming,phase)
        if os.getenv('VEO_TEST_SWEEP')=='1':source=timed_tone(source,phase,incoming)
        for n in range(4):
            start=target+phase*50+n*60000
            staging=incoming/f'{start}-{secrets.token_hex(8)}-00000000.part'
            # Each item is small (static bars). Keep the originals outside
            # the final files so re-indexing cannot change the fixture.
            if os.getenv('VEO_TEST_BOUNDARY')=='1' and cam=='east' and not n:
                sp.run(['ffmpeg','-nostdin','-v','error','-i',str(source),'-map','0:v','-map','0:a',
                        '-c','copy','-t','58.94','-avoid_negative_ts','make_zero','-f','mp4',
                        '-movflags','+frag_keyframe+empty_moov+default_base_moof',str(staging)],
                       check=True,timeout=15)
            else:
                staging.write_bytes(source.read_bytes())
            closed=record.finish_segment(cam,staging,start)
            index.index_one({'id':cam},closed)
            starts[n][cam]=start
    assert db.execute('SELECT count(*) FROM segments').fetchone()[0]==4*len(grid.CAMERAS)
    # No injected HTTP failure in the ordinary playback fixture.
    starts[2]['west']=-1
    return starts


READ = """()=>{
    const out=[];
    const wall=performance.now();
    // Pin each decoded picture on the same turn. Copying nine pictures
    // one at a time can add a camera-order bias to the measured skew.
    const cells=[...players].sort((a,b)=>a.c.id.localeCompare(b.c.id)).map(p=>{
        const v=p.video;
        let still;
        // WebKit can return an all-black canvas for a VideoFrame
        // constructed from an in-memory movie. Read its video directly.
        if(!p.scanCanvas&&window.chrome&&typeof VideoFrame==='function'&&v.readyState>=2&&!v.seeking&&!p.finished&&!p.dead&&p.ready&&!p.error){
            try { still=new VideoFrame(v); } catch {}
        }
        return {p,v,still};
    });
    try { for(const {p,v,still} of cells){
        let code=0;
        const overlay=p.scanCanvas, source=overlay||v;
        if(p.finished || p.dead || p.error || p.scanHidden ||
           (overlay?(!overlay.isConnected||!overlay.getClientRects().length||getComputedStyle(overlay).visibility==='hidden'):
            (!p.ready||v.readyState<2||v.seeking)))code=-1;
        else {
            const c=document.createElement('canvas');
            const height=overlay?overlay.height:v.videoHeight;
            const top=Math.round(height*.5),bottom=Math.round(height*.56579);
            c.width=overlay?overlay.width:v.videoWidth;c.height=bottom-top+1;
            const g=c.getContext('2d',{willReadFrequently:true});
            // A second drawImage can sample a different picture in Chromium.
            // Pull both rows from ONE decoded image before touching pixels.
            g.drawImage(still||source,0,top,c.width,c.height,0,0,c.width,c.height);
            const px=g.getImageData(0,0,c.width,1).data;
            const inverse=g.getImageData(0,c.height-1,c.width,1).data;
            for(let i=0;i<12;i++){
                const idx=4*Math.round((.26+.04*i)*c.width);
                const read=x=>x<75?0:x>180?1:-1;
                const a=read(px[idx]),b=read(inverse[idx]);
                if(a<0 || b<0 || a+b!==1 || (!i && !a)){code=-1;break;}
                if(i)code|=a<<(i-1);
            }
        }
        out.push([p.c.id,code,Math.round(p.base+reviewSeconds(v)*1000-ui.seek),v.paused,v.seeking,p.ready,Math.round(p.base+p.lastPicture*1000-ui.seek),p.holdRetry===ui.seek,Math.round(v.playbackRate*1000),
            p.reviewSpeaker?.ctx?[Math.round(p.base+(p.reviewSpeaker.seconds()??0)*1000-ui.seek),
             !p.reviewSpeaker.node,false,p.reviewSpeaker.ctx.state==='running'?4:0,
             p.reviewSpeaker.rate*1000,window.playedTone?.(p.reviewSpeaker.ctx)??null,
             Math.round(1024000/p.reviewSpeaker.ctx.sampleRate)]:
            p.reviewSpeaker?[Math.round(p.base+p.reviewSpeaker.audio.currentTime*p.reviewSpeaker.scale*1000-ui.seek),
             p.reviewSpeaker.audio.paused,p.reviewSpeaker.audio.seeking,p.reviewSpeaker.audio.readyState,
             Math.round(p.reviewSpeaker.audio.playbackRate*1000),p.reviewSpeaker.audio.audioTracks?.length??null]:null]);
    }} finally { for(const cell of cells)cell.still?.close(); }
    return [ui.seek,wall,performance.now()-wall,out];
}"""


def spread(row, count=4):
    codes=[c for _,c,*_ in row[-1]]
    if len(codes)!=count or any(c<0 for c in codes):return None
    delta=[(n-codes[0]+1800)%1200-600 for n in codes]
    return max(delta)-min(delta)


def exercise(page,url,password,start,*_):
    count=len(grid.CAMERAS)
    errors=[]
    page.on('pageerror',lambda err: errors.append(str(err)))
    page.set_default_timeout(18000)
    if count>4:
        page.add_init_script("localStorage.setItem('veoveo.camera-page-size','9')")
    if os.getenv('VEO_TEST_SWITCH')=='1':
        page.add_init_script("""(()=>{// Analyse the actual playing buffer at the final connection. Keep only
// test output at zero gain, leaving the computer's own settings untouched.
  const original=AudioNode.prototype.connect;
  const meters=new WeakMap();
  AudioNode.prototype.connect=function(to,...args){
    if(to!==this.context.destination)return original.call(this,to,...args);
    if(!meters.has(this.context)){
      const g=this.context.createGain();
      const meter=this.context.createAnalyser();
      meter.fftSize=2048;
      meter.smoothingTimeConstant=0;
      g.gain.value=0;
      original.call(meter,g);
      original.call(g,to);
      meters.set(this.context,meter);
    }
    return original.call(this,meters.get(this.context),...args);
  };
  window.playedTone=ctx=>{
    const meter=meters.get(ctx);
    if(!meter)return -1;
    const x=new Float32Array(meter.frequencyBinCount);
    meter.getFloatFrequencyData(x);
    let best=0;
    for(let i=1;i<x.length;i++)if(x[i]>x[best])best=i;
    return x[best]>-70?Math.round(best*ctx.sampleRate/meter.fftSize):0;
  };})()""")
    page.goto(url)
    page.fill('input[name=password]',password)
    page.click('#login .primary')
    page.wait_for_function('n=>players.length===n && ui.seek===null',arg=count)
    def cue(offset):
        page.evaluate('ms=>goTo(ms,false)',start+offset)
        settled()
    def settled():
        page.wait_for_function("""([h,n])=>players.length===n&&players.every(p=>p.ready&&!p.error&&p.video.paused&&
            !p.video.seeking&&p.video.readyState>=2&&p.video.videoHeight===h)""",arg=[H,count])
        page.wait_for_timeout(180)
    def act(name):page.locator(f'[data-do="{name}"]:visible').first.click()
    holds=[]
    expected=[]
    moving=[]
    cue(52825)
    def check(label):
        row=page.evaluate(READ)
        codes=[n[1] for n in row[-1]]
        print(label,'paused',row[0]-start,codes,'skew',spread(row,count),'delta',[n[2]for n in row[-1]])
        if os.getenv('VEO_SYNC_TRACE')=='1':
            print('held',json.dumps(row,separators=(',',':')))
        if spread(row,count) is None or spread(row,count)>1:
            page.wait_for_timeout(425)
            print('second read',json.dumps(page.evaluate(READ),separators=(',',':')))
        holds.append(spread(row,count))
        # The generated fixture starts video after 1024 samples of AAC
        # priming at 16 kHz. Verify the actual source instant as well as
        # the relative skew. All tiles must not agree on a stale frame.
        priming=128 if os.getenv('VEO_TEST_SWEEP')=='1' else 64
        goal=(row[0]-start-priming)//50
        expected.append(max([abs((c-goal+1800)%1200-600) for c in codes] or [1200]))
    check('open')
    if os.getenv('VEO_TEST_SWITCH')=='1':
        # Change speed in flight, including a scan with the *next* picture
        # already seeking. Preserve one selected audio track across the
        # speed change. The test fixture has a visible 20 Hz source clock.
        selected=page.evaluate('players[0].c.id')
        act('sound:'+selected)
        page.wait_for_function('id=>ui.sound===id',arg=selected)
        act('play')
        stats=[]
        sweep=os.getenv('VEO_TEST_SWEEP')=='1'
        for rate in ([1,.5,1.5,2,2.5,3,4,1,4,2,1] if sweep else [1,8,16,1,4,2,16,2,1]):
            before,stamp=page.evaluate("""rate=>{
              changeReviewRate(rate);
              window.wallPaints=[];
              function sample(now){
                const q=players.find(x=>x.scanCanvas?.isConnected&&!x.scanHidden);
                if(q&&wallPaints.at(-1)?.[1]!==q.scannedAt)wallPaints.push([now,q.scannedAt]);
                window.wallToken=requestAnimationFrame(sample);
              }
              window.wallToken=requestAnimationFrame(sample);
              return [ui.seek,performance.now()];
            }""",rate)
            rows=[]
            while page.evaluate('performance.now()')-stamp<2200:
                row=page.evaluate(READ)
                rows.append(row)
                page.wait_for_timeout(93)
            after,playing,items,sound=page.evaluate("""()=>[ui.seek,ui.playing,players.map(p=>[
                p.c.id,p.ready&&!p.error&&!p.dead&&!p.finished,p.reviewSpeaker?.ctx?
                  p.video.muted&&p.reviewSpeaker.ctx.state==='running'&&!!p.reviewSpeaker.node:p.reviewSpeaker?
                  p.video.muted&&!p.reviewSpeaker.audio.paused&&!p.reviewSpeaker.audio.muted&&
                  p.reviewSpeaker.audio.readyState>=2&&p.reviewSpeaker.audio.currentTime>0:!p.video.muted,
                !!p.scanCanvas?.isConnected,!!p.scanHidden,
                p.reviewSpeaker?.ctx?Math.round(p.base+p.reviewSpeaker.seconds()*1000-ui.seek):
                p.reviewSpeaker?Math.round((p.reviewSpeaker.audio.currentTime*p.reviewSpeaker.scale-reviewSeconds(p.video))*1000):null]),ui.sound]""")
            paints=page.evaluate('()=>{cancelAnimationFrame(wallToken);return wallPaints}')
            if len(paints)>2:
                elapsed=paints[-1][0]-paints[0][0]
                intervals=sorted(b[0]-a[0] for a,b in zip(paints,paints[1:]))
                print('cadence',rate,round(1000*(len(paints)-1)/elapsed,1),
                      'p50 p95 max ms',round(statistics.median(intervals)),round(intervals[int(.95*len(intervals))]),round(max(intervals)),flush=True)
            print('transport',rate,'advanced',after-before,'sound',sound,'state',items,flush=True)
            if os.getenv('VEO_SYNC_TRACE')=='1':print('samples',json.dumps(rows,separators=(',',':')))
            assert sound==selected and playing and len(items)==count
            assert all(ready and on==(cid==selected and rate<=4) and scan==(rate>4 or (os.getenv('VEOVEO_TEST_WEBKIT')=='1' and rate>=2))
                       and not hidden for cid,ready,on,scan,hidden,delta in items)
            samples=[(q,spread(q,count))for q in rows if q[1]-stamp>=450 and q[2]<70]
            good=[(q,d)for q,d in samples if d is not None]
            assert len(good)>=8 and len(good)>=.8*len(samples)
            if os.getenv('VEOVEO_TEST_WEBKIT')=='1':
                # Measure the actual signal at the output gain. A .play()
                # promise or a running clock alone cannot prove audibility.
                expected_hz=440+PHASES[list(grid.CAMERAS).index(selected)]*10
                sounding=[];heard=[]
                for q,_ in good:
                    assert not any(c[9] for c in q[-1] if c[0]!=selected)
                    channel=next(c for c in q[-1] if c[0]==selected)
                    state=channel[9]
                    if rate>4:
                        assert state is None
                    elif state and not state[1] and state[3]==4 and state[4]==rate*1000:
                        hz=state[5]
                        if sweep:
                            if hz and 570<=hz<=4830:
                                # The visible counter is the start of a
                                # 50 ms frame. Compare its centre with the
                                # centre of the captured FFT window.
                                skew=(hz-700-channel[1]*50-25+2000)%4000-2000
                                heard.append(round(skew/rate+state[6]))
                                sounding.append(abs(state[0])/rate)
                        elif hz and abs(hz-expected_hz)<=25:
                            sounding.append(abs(state[0])/rate)
                if rate<=4:
                    if sweep and heard:
                        print('Audio vs picture ms',rate,'median range',statistics.median(heard),
                              min(heard),max(heard),'readings',heard,flush=True)
                    print('Tone','sweep' if sweep else expected_hz,len(sounding),'of',len(good),'offset p50 max ms',
                          (statistics.median(sounding),max(sounding)) if sounding else None,flush=True)
                    assert len(sounding)>=.80*len(good)
                    assert statistics.median(sounding)<110 and max(sounding)<260
                    if sweep:
                        assert abs(statistics.median(heard))<100
                        assert sum(abs(d)<=165 for d in heard)>=.85*len(heard)
            deltas=sorted(d for _,d in good)
            advances=[q[0]for q in rows]
            assert before<=advances[0] and advances==sorted(advances) and after>=advances[-1]
            assert rate*1450<after-before<rate*2900
            first,last=good[0][0],good[-1][0]
            # A 16x run can cover more than half the 60-second optical
            # counter. Unwrap consecutive pictures, never choose a sign
            # from the requested rate or from the recorder's own cursor.
            frames=[0]*count
            for (prev,_),(now,_) in zip(good,good[1:]):
                assert 0<now[1]-prev[1]<1200
                assert len(prev[-1])==len(now[-1])==count
                for i,(a,b) in enumerate(zip(prev[-1],now[-1])):
                    assert a[0]==b[0]
                    frames[i]+=(b[1]-a[1]+1800)%1200-600
            speed=[round(n*50/(last[1]-first[1]),2) for n in frames]
            print('motion',rate,'n',len(good),'of',len(samples),'frames p50 p95 max',
                  (statistics.median(deltas),deltas[int(.95*len(deltas))],max(deltas)),
                  'advancing',after-before,flush=True)
            print('Measured rate',rate,speed,flush=True)
            stats.append((rate,deltas,speed))
        act('play')
        settled()
        check('stop after switches')
        print('source error',expected,errors,flush=True)
        assert all(x is not None and x<=1 for x in holds) and max(expected)<=1 and not errors
        for rate,deltas,speed in stats:
            assert all(.78*rate<=v<=1.22*rate for v in speed)
            if rate>4 or (rate>=2 and os.getenv('VEOVEO_TEST_WEBKIT')=='1'):
                assert max(deltas)<=2 and statistics.median(deltas)<=1
            if rate==1:assert sorted(deltas)[int(.95*len(deltas))]<=2
        return
    if os.getenv('VEO_TEST_BOUNDARY')=='1':
        assert count>=4
        snapshot="""()=>{const p=players.find(p=>p.c.id==='east');
            return [ui.seek,p.base,p.ready,p.video.paused,p.video.seeking,
                getComputedStyle(p.video).visibility,getComputedStyle(p.video).opacity,
                p.waitingForStart||!!p.clearGap,p.media.textContent.includes('No recording')||
                    p.media.textContent.includes('Sin grabación')];}"""
        def concealed(q):
            return q[3] and (q[5]=='hidden' or q[6]=='0') and q[7] and q[8]
        # A fresh API answer can name the following file, both on a
        # paused seek and while crossing an interval that was never filmed.
        cue(60525)
        page.wait_for_timeout(490)
        first=page.evaluate(snapshot)
        print('Paused in gap',first,flush=True)
        assert first[0]==start+60525 and first[1]==start+61050 and concealed(first)
        cue(55525)
        act('play')
        page.wait_for_function('ui.playing&&players.every(p=>p.ready&&(!p.video.paused||p.scanCanvas?.isConnected))')
        rows=[]
        total=missing=resumed=0
        for _ in range(128):
            page.wait_for_timeout(63)
            state=page.evaluate(snapshot)
            at=state[0]-start
            row=page.evaluate(READ)
            if at<59200 or at>61800:
                skew=spread(row,count)
                if skew is not None:rows.append(skew)
            if 60300<at<60850:
                print('Gap',at,state[1:],flush=True)
                total+=1
                if concealed(state):missing+=1
            if at>=61800 and state[2] and not state[3] and not state[4] and state[5]=='visible' and state[6]=='1':
                resumed+=1
            if at>64000:break
        act('play')
        settled()
        check('after gap')
        print('Gap status',total,missing,resumed,len(rows),max(rows,default=None),flush=True)
        assert total>=2 and total==missing and resumed>=5
        assert len(rows)>=30 and statistics.median(rows)<=1 and sorted(rows)[int(len(rows)*.95)]<=2
        assert max(holds)<=1 and max(expected)<=1 and not errors
        return
    rates=[1,1,2,4,1]
    if page.evaluate('reviewRates.includes(16)'):rates=[1,1,2,4,8,16,1]
    steady=os.getenv('VEO_TEST_CONTINUITY')=='1'
    if steady:rates=[1,1]
    for index,rate in enumerate(rates):
        if steady and index:
            cue(115825)
        page.evaluate('rate=>changeReviewRate(rate)',rate)
        act('play')
        page.wait_for_function('ui.playing&&players.every(p=>p.ready&&(!p.video.paused||p.scanCanvas?.isConnected))')
        # Force a realistic start skew in one decoder without moving the other three.
        if index==0:
            page.wait_for_timeout(180)
            page.evaluate("""()=>{const p=players[1],v=p.video;
                v.currentTime=Math.max(0,v.currentTime-.15/reviewScale(v));}""")
        times=[]
        first=page.evaluate('performance.now()')
        page.wait_for_timeout(370)
        while page.evaluate('performance.now()')-first<(17200 if steady else 3200):
            row=page.evaluate(READ)
            times.append(row)
            page.wait_for_timeout(132)
        act('play')
        settled()
        check((index,rate))
        vals=[spread(row,count) for row in times if spread(row,count)!=None and row[2]<70]
        print('motion',rate,'n',len(vals),'of',len(times),'frames p50 p95 max',
              (statistics.median(vals),sorted(vals)[int(.95*len(vals))],max(vals)) if vals else None,
              'advancing',times[-1][0]-times[0][0])
        moving.append((rate,vals,times))
        if os.getenv('VEO_SYNC_TRACE')=='1':print('samples',json.dumps(times,separators=(',',':')))
    for offset in [5275,21625,59975,60175,61125,155525]:
        cue(offset)
        check('jump')
    print('misses',errors,'hold spread',holds)
    print('paused source error (frames)',expected)
    assert not errors
    assert all(v is not None and v<=1 for v in holds)
    assert max(expected)<=1
    for rate,vals,times in moving:
        assert len(vals)>len(times)*.65
        assert times[-1][0]-times[0][0]>(14000 if steady else 1200)*rate
        if steady:
            assert (times[-1][0]-start)//60000!=(times[0][0]-start)//60000
            assert len(vals)>=len(times)*.9 and max(vals)<=6
        # A progressing ruler cannot prove that all the videos move.
        # Decode the visible 20 Hz counters across the 60 second wrap.
        rates=[]
        for i in range(count):
            data=[(t,frames[i][1]) for _,t,d,frames in times
                  if d<70 and len(frames)==count and frames[i][1]>=0]
            assert len(data)>len(times)*.65
            latest=data[0][0]
            moved=0
            for (ta,a),(tb,b) in zip(data,data[1:]):
                assert 0<tb-ta<1100
                step=(b-a+1800)%1200-600
                if step>0: latest=tb
                assert tb-latest<750
                moved+=step
            rates.append(round(moved*50/(data[-1][0]-data[0][0]),2))
        print('Measured rate',rate,rates,flush=True)
        assert all(.80*rate<=r<=1.20*rate for r in rates)
        if rate>4:
            assert len(vals)>=.85*len(times)
            assert statistics.median(vals)<=1 and max(vals)<=2
        if rate==1: assert statistics.median(vals)<=1 and sorted(vals)[int(.95*len(vals))]<=2


def main():
    from playwright.sync_api import sync_playwright
    with ExitStack() as stack:
        count=int(os.getenv('VEO_TEST_WALL','4'))
        if not 2<=count<=len(PHASES):
            raise ValueError('Choose a wall size from 2 to 9')
        cameras=dict(list(grid.CAMERAS.items())[:count])
        for i in range(len(cameras),count):
            cameras[f'unit{i+1}']='blue'
        stack.enter_context(patch.object(grid,'CAMERAS',cameras))
        stack.enter_context(patch.object(grid,'recordings',populate))
        fixture=grid.lab(stack)
        pw=stack.enter_context(sync_playwright())
        if os.getenv('VEOVEO_TEST_WEBKIT')=='1':
            browser=pw.webkit.launch()
        else:
            browser=pw.chromium.launch(channel='chrome',args=['--mute-audio'])
        stack.callback(browser.close)
        page=browser.new_page(viewport={'width':1500,'height':960})
        exercise(page,*fixture)
    print('PASS optical recording sync',count,W,H)


if __name__=='__main__':main()
