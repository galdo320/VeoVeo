"""Verify shared time through four synthetic, independent RTSP sessions.
Use python3 -m testlab.path_sync [archive|rtc|hls|mixed|review]. Supply a built
writer via VEO_TEST_WRITER and a local relay via VEO_TEST_MEDIAMTX.
For short files run VEO_PATH_CLOCK=queued python3 -m testlab.path_sync archive --segments 4.
All sessions, movies and databases are local, disposable test fixtures.
"""
import argparse
from collections import Counter
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import secrets
import statistics
import subprocess
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

from testlab import browser_rtc_grid as grid
from testlab.browser_sync import READ, spread
from testlab.sync_source import HOST, PHASES, make_movie, source

def setup(stack,staged,mode,*,segments=16):
    from nvr import record,common as C,api,realtime,frame_time
    assert grid.HOST==HOST and segments in (4,16)
    assert mode in ('normal', 'delayed', 'without', 'queued')
    writer=Path(os.environ['VEO_TEST_WRITER']).resolve(strict=True)
    root=Path(stack.enter_context(tempfile.TemporaryDirectory(prefix='vvcs-',dir=os.environ.get('VEO_TEST_SHORT','/tmp')))).resolve()
    storage=root/'archive'
    storage.mkdir()
    temp=root/'movies'
    temp.mkdir()
    streams={cid:make_movie(temp,p,hz)for (cid,hz),p in zip(grid.TONES.items(),PHASES)}
    password=secrets.token_urlsafe(24)
    stack.enter_context(patch.dict(os.environ,VEO_WEBRTC='1',NVR_PASSWORD=password))
    stack.enter_context(patch.multiple(C,DATA_DIR=str(root),LIVE_DIR=str(root/'live'),
        KEY_PATH=str(root/'key'),CACHE_DIR=str(root/'cache'),DB_PATH=str(root/'test.db'),
        ALLOWED_ROOTS=[str(storage)],DEFAULTS={**C.DEFAULTS,'root':str(storage)},
        SEGMENT_SECONDS=segments,_local=threading.local()))
    stack.enter_context(patch.multiple(api, SESSIONS={}, WEB_DIR=str(grid.PROJECT/'web')))
    # Run the exact candidate writer; ancillary local encoders are not under test.
    spawn=C.spawn
    def launch(cmd,**kw):
        env=kw.get('env') or {}
        if env.get('VEOVEO_RTSP_BURST')=='1':
            cmd=[str(writer),*cmd[1:]]
            if mode=='without':env.pop('VEOVEO_PICTURE_CLOCK',None)
        return spawn(cmd,**kw)
    stack.enter_context(patch.object(C,'spawn',launch))
    stack.enter_context(patch.object(record,'native',SimpleNamespace(BUNDLED=True)))
    grid.bridge(stack,root)
    print('Unix socket length',len(realtime.tap_path('porch').encode()))
    db=C.init_db()
    stack.callback(C.close_db)
    api.bootstrap_user()
    routes={}
    for i,(cid,stream) in enumerate(streams.items()):
        srv=source(stack,stream,(0,.012,.024,.031)[i] if staged else 0)
        url=f'rtsp://{HOST}:{srv.server_address[1]}/main'
        db.execute("INSERT INTO cameras(id,name,url_main,audio,video_codec,audio_codec,width,height,added_ms) "
                   "VALUES (?,?,?,1,'h264','aac',2688,1520,?)",(cid,cid.title(),url,C.now_ms()))
        if mode=='queued':
            # One route holds every packet from the middle of a movie
            # onwards. Another recovers just before a later boundary.
            srv.queue_window={'hall':(24,90,.39),'porch':(30,45,.46)}.get(cid)
        routes[cid]=srv
    writers={r['id']:record.Recorder(r)for r in db.execute('select * from cameras')}
    samples=Counter()
    old=record.Recorder.progress
    def observe(self,line):
        before=len(getattr(self,'input_times',None) or [])
        old(self,line)
        if len(getattr(self,'input_times',None) or [])>before:samples[self.cam_id]+=1
    stack.enter_context(patch.object(record.Recorder,'progress',observe))
    def delayed(self,*args):
        # Deterministic downstream latency in one local output path, not
        # in the RTSP feed or in the stored file. Emulate a busy FIFO.
        before=len(self.arrivals)
        remember(self,*args)
        if len(self.arrivals)>before:
            key,wall=self.arrivals[-1]
            if key in streams['hall'].keys:
                self.arrivals[-1]=(key,wall+320)
    if mode in ('without','delayed'):
        remember=record.LiveTap.remember_picture
        stack.enter_context(patch.object(record.LiveTap,'remember_picture',delayed))
    server=grid.start_server(stack,api.ThreadingHTTPServer((HOST,0),api.Handler))
    index=record.Indexer()
    index.start()
    stack.callback(index.join,4)
    stack.callback(index.stop_flag.set)
    epoch=time.monotonic()+.65
    wall=C.now_ms()+650
    for srv in routes.values():srv.epoch=epoch
    for w in writers.values():
        w.start()
        stack.callback(w.stop)
    stack.callback(realtime.shutdown)
    print('Started',list(writers),[round(1000*s.wire)for s in routes.values()],mode,hashlib.sha256(writer.read_bytes()).hexdigest(),flush=True)
    return SimpleNamespace(epoch=epoch,wall=wall,storage=storage,db=db,streams=streams,writers=writers,
                           routes=routes,samples=samples,url=f'http://{HOST}:{server}/',password=password,mode=mode)


def summarize(group,label):
    if not group:return
    ordered=sorted(group)
    print(label,'n',len(group),'median p95 max',[round(x,2) for x in (
        statistics.median(group),ordered[int(len(ordered)*.95)],max(ordered))],flush=True)


def past(clock):
    from nvr import frame_time,filmstrip
    for w in clock.writers.values():w.stop_flag.set()
    for w in clock.writers.values():assert w.stop(timeout=10)
    time.sleep(1.4)
    offsets={}
    for cid,stream in clock.streams.items():
        rows=clock.db.execute('select path,start_ms,dur_ms from segments where cam=? order by start_ms',(cid,)).fetchall()
        srv=clock.routes[cid]
        results=[]
        if srv.queue_window:
            print('delayed video frames',cid,srv.queued)
            assert srv.queued>=275
        print('cam',cid,'acquisitions',srv.opens,'arrivals',clock.samples[cid],'clips',len(rows))
        summarize([round(err*1000,2)for _,err in srv.idrs],'sender lateness ms '+cid)
        # A shift in just one file creates an overlap and then an equal gap.
        # Check both directions. A new writer after a forced restart has its
        # own clock and the outage must remain visible.
        seams=[]
        previous=None
        for row in rows:
            start,dur=row['start_ms'],row['dur_ms']
            generation=Path(row['path']).stem.split('-')[1]
            if previous and previous[0]==generation:
                seams.append(start-previous[1])
            previous=(generation,start+dur)
            path=Path(row['path'])
            assert path.is_file() and path.resolve().is_relative_to(clock.storage)
            media=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_entries',
                'stream=codec_name,width,height,sample_rate:packet=stream_index,pts_time','-of','json',str(path)],timeout=15))
            v,a=media['streams']
            assert (v['codec_name'],v['width'],v['height'])==('h264',2688,1520)
            assert (a['codec_name'],a['sample_rate'])==('aac','16000')
            for channel in [0,1]:
                pts=[float(p['pts_time'])for p in media['packets'] if p['stream_index']==channel]
                assert pts and all(a<b for a,b in zip(pts,pts[1:]))
            with path.open('rb')as f:
                fix=filmstrip.timing_fix(f.fileno(),dur)
                assert not fix or not fix.rebuilt
                marks=list(frame_time._stamps(f.fileno(),fix.shift_ms if fix else 0))
            error=[]
            for digest,t in marks:
                n=stream.keys[digest]
                difference=(start+t-clock.wall-n*50+30000)%60000-30000
                error.append(difference)
            print('file',cid,start-clock.wall,dur,len(error),'error span ms',min(error,default=None),max(error,default=None))
            if dur>=11500:assert len(error)>=6
            if clock.mode!='without' and dur>=1000:
                assert error and max(abs(value)for value in error)<=85
            results.extend(error)
        assert results
        if seams:
            print('index boundaries ms',cid,len(seams),min(seams),max(seams))
            if clock.mode!='without':
                assert max(map(abs,seams))<=85,(cid,seams)
        offsets[cid]=results
        summarize(results,'recorded ms '+cid)
    span=max(map(statistics.median,offsets.values()))-min(map(statistics.median,offsets.values()))
    print('between-camera median spread ms',span)
    if clock.mode!='without':
        assert min(clock.samples.values())>=15
        assert span<=70
        for cid,values in offsets.items():
            assert abs(statistics.median(values)-1000*clock.routes[cid].wire)<=65
    return span


def live(stack,test,hls):
    from playwright.sync_api import sync_playwright
    pw=stack.enter_context(sync_playwright())
    webkit=os.environ.get('VEOVEO_TEST_WEBKIT')=='1'
    browser=(pw.webkit.launch()if webkit else pw.chromium.launch(channel='chrome',args=['--mute-audio']))
    stack.callback(browser.close)
    page=browser.new_page(viewport={'width':1440,'height':900})
    errors=[]
    page.on('pageerror',lambda e:errors.append(str(e)))
    page.set_default_timeout(16000)
    page.add_init_script("""const play=HTMLMediaElement.prototype.play;
            HTMLMediaElement.prototype.play=function(...args){
                this.volume=0;return play.apply(this,args);
            };
            document.addEventListener('click',()=>{
                window.testContext=new AudioContext();testContext.resume();
            },{capture:true,once:true});""")
    if hls:
        page.add_init_script("localStorage.setItem('veoveo.transport','hls')")
    page.goto(test.url)
    page.fill('input[name=password]',test.password)
    page.click('#login .primary')
    print('Engine',browser.browser_type.name,browser.version)
    try:
        if hls:
            page.wait_for_function("players.length===4 && players.every(p=>p.ready && p.delivery!=='rtc' && p.video.videoHeight===1520)",timeout=32000)
        else:
            page.wait_for_function("players.length===4 && players.every(p=>p.ready && p.delivery==='rtc')",timeout=32000)
        page.click('[data-do="sound:gate"]')
        if hls:
            page.wait_for_timeout(1800)
        else:
            grid.check_feeds(page,'audio before',14000)
    except Exception:
        print('clocks',[(key,w.state,w.stats.get('last_error'))for key,w in test.writers.items()])
        print('tiles',page.evaluate('players.map(p=>[p.c.id,p.ready,p.error,p.delivery,p.video.videoHeight,p.audioCodec,p.decodedFrames])'))
        raise
    root=READ.index('        out.push(')
    picture=READ[:root].replace('const wall=performance.now();','const wall=performance.now(),start=Date.now();')+"""
        if(!v._stampBound&&v.requestVideoFrameCallback){
            v._stampBound=true;
            const observe=(now,m)=>{
                v._sample=[Number.isFinite(m.rtpTimestamp),Math.round(now-m.captureTime),
                           Math.round(now-m.receiveTime),Math.round(m.expectedDisplayTime-now)];
                if(v.isConnected)v.requestVideoFrameCallback(observe);
            };
            v.requestVideoFrameCallback(observe);
        }
        out.push([p.c.id,code,p.delivery,p.recentBufferMs??null,p.presentationMs??null,
            Math.round(performance.now()-p.frameAt),v.videoHeight,p.ice?.source??null,v._sample??null,!!p.media.querySelector('.syncNotice'),p.liveTarget??null,
            Math.round(+p.hls?.playingDate || (+(v.getStartDate?.())+v.currentTime*1000)),
            Math.round(v.currentTime*1000), Math.round((v.seekable.length?v.seekable.end(v.seekable.length-1)-v.currentTime:0)*1000),v.playbackRate,p.engine]);
    }} finally { for(const cell of cells)cell.still?.close(); }
    return [start,wall,performance.now()-wall,out];
    }"""
    sets=[[],[],[]]
    cut=None
    started=time.monotonic()
    for _ in range(500):
        up=time.monotonic()-started
        if up>=47:break
        if cut is None and up>=17:
            print('Reopen yard in live wall',flush=True)
            if hasattr(test,'restore'):test.restore()
            test.routes['yard'].restart.set()
            cut=time.monotonic()
        row=page.evaluate(picture)
        sets[0 if cut is None else 1 if up<29 else 2].append(row)
        page.wait_for_timeout(154)
    print('last tiles',sets[2][-1])
    for label,samples in zip(('steady','outage','return'),sets):
        delays={cid:[]for cid in grid.TONES}
        delta=[]
        for row in samples:
            if row[2]>65:continue
            for cid,code,*_ in row[-1]:
                if code>=0:delays[cid].append((row[0]-test.wall-code*50+30000)%60000-30000)
            diff=spread(row)
            if diff is not None:delta.append(diff*50)
        print(label,'samples',len(samples))
        summarize(delta,label+' spread ms')
        for name,vals in delays.items():summarize(vals,'age ms '+name)
        if os.getenv('VEO_SYNC_TRACE')=='1':
            print('data',label,json.dumps(samples,separators=(',',':')))
        if label!='outage':
            assert len(delta)>len(samples)*.7, (label,len(delta))
            # Require independent clocks to converge. An unavailable feed
            # must be noticed; loss/reconnection time is reported separately.
            if not hasattr(test, 'restore') or label=='return':
                assert statistics.median(delta)<=(250 if hls else 100)
                assert sorted(delta)[int(.95*len(delta))]<=(450 if hls else 200)
                for name in delays:
                    stamps = [t[1] for row in samples for t in row[-1]
                              if t[0]==name and t[1]>=0]
                    assert len(set(stamps)) > len(samples)*.65
    if hasattr(test,'restore'):
        for j in (0,2):
            route=[(t[7],t[9]) for row in sets[j]for t in row[-1]if t[0]=='yard']
            print('Mix',j,Counter(route))
            if j==0:
                assert sum(s=='recorder' and b for s,b in route)>.75*len(route)
            else:assert sum(s=='tap' and not b for s,b in route)>.8*len(route)
            assert all(sum(t[9] for t in row[-1] if t[0]!='yard')==0 for row in sets[j])
    if hls:
        page.wait_for_function("players.length===4 && players.every(p=>p.ready && p.delivery!=='rtc' && p.video.videoHeight===1520 && !p.video.paused)",timeout=12000)
    else:
        grid.check_feeds(page,'audio after',16000)
    print('UI errors',errors)
    assert not errors


def clip_clock(movie, offset, tone):
    """Read the 20 fps time code from the decoded picture, including at edits."""
    import array
    import re
    import sys
    stats=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_entries',
        'stream=codec_name,width,height,sample_rate','-of','json',str(movie)],timeout=15))
    v,a=stats['streams']
    assert (v['codec_name'],v['width'],v['height'])==('h264',2688,1520)
    assert (a['codec_name'],a['sample_rate'])==('aac','16000')
    job=subprocess.run(['ffmpeg','-nostdin','-v','info','-threads','3','-filter_threads','1',
        '-copyts','-i',str(movie),'-an','-vf',
        'crop=192:16:0:0,scale=12:1:flags=neighbor,format=gray,showinfo',
        '-fps_mode','passthrough','-f','rawvideo','pipe:1'],check=True,capture_output=True,timeout=90)
    stamps=[round(float(m)*1000)for m in re.findall(rb' n:\s*\d+ pts:\s*-?\d+ pts_time:([-0-9.e+]+)',job.stderr)]
    assert len(stamps)>50 and len(job.stdout)==12*len(stamps),(len(stamps),len(job.stdout),job.stderr[-200:])
    actual=[]
    for i,at in enumerate(stamps):
        px=job.stdout[12*i:12*i+12]
        assert px[0]>180 and all(x<75 or x>180 for x in px)
        n=sum(int(x>180)<<bit for bit,x in enumerate(px[1:]))
        assert n<1200 and (not i or at>stamps[i-1])
        actual.append((at,n,(n*50-offset-at+30000)%60000-30000))
    audio=subprocess.check_output(['ffmpeg','-v','error','-nostdin','-i',str(movie),
        '-vn','-ac','1','-ar','16000','-f','s16le','pipe:1'],timeout=30)
    samples=array.array('h',audio)
    if sys.byteorder!='little':samples.byteswap()
    assert len(samples)>16000
    tones=[]
    for i in range(0,len(samples)-15999,16000):
        block=samples[i:i+16000]
        assert max(block)>500
        tones.append(sum(a<=0<b for a,b in zip(block,block[1:])))
    print('Export tone, Hz',tone,min(tones),max(tones),'samples',len(samples),flush=True)
    assert abs(statistics.median(tones)-tone)<12
    return actual


def check_exports(test,offset=5375,length=39000):
    from nvr import api
    errors=[]
    for cid,tone in grid.TONES.items():
        movie=api.build_clip(cid,test.wall+offset,length)
        assert movie
        mark=clip_clock(movie,offset,tone)
        print('Export',cid,len(mark),'first and last',mark[0],mark[-1],
              'phase ms by 5s',[round(statistics.median(z for _,_,z in mark[i:i+100]))
                              for i in range(0,len(mark),100)],flush=True)
        errors.append(max(abs(z) for _,_,z in mark))
        assert len(mark)>=length/50-4
    assert max(errors)<=110,errors


def replay(stack,test):
    """Check writer, index, playback service and visible frames together."""
    from playwright.sync_api import sync_playwright
    pw=stack.enter_context(sync_playwright())
    webkit=os.environ.get('VEOVEO_TEST_WEBKIT')=='1'
    browser=pw.webkit.launch() if webkit else pw.chromium.launch(channel='chrome',args=['--mute-audio'])
    stack.callback(browser.close)
    page=browser.new_page(viewport={'width':1440,'height':900})
    errors=[]
    page.on('pageerror',lambda e:errors.append(str(e)))
    page.set_default_timeout(16000)
    page.goto(test.url)
    page.fill('input[name=password]',test.password)
    page.click('#login .primary')
    page.wait_for_function('players.length===4 && ui.seek===null')
    print('Replay',browser.browser_type.name,browser.version)
    def hold(label):
        page.wait_for_function("""()=>players.length===4&&players.every(p=>p.ready&&!p.error&&p.video.paused&&
            !p.video.seeking&&p.video.readyState>=2&&p.video.videoHeight===1520)""")
        page.wait_for_timeout(250)
        row=page.evaluate(READ)
        offset=row[0]-test.wall
        codes=[c for _,c,*_ in row[-1]]
        differences=[(c*50-offset+30000)%60000-30000 for c in codes]
        print('At rest',label,offset,codes,'phase ms',differences,flush=True)
        assert spread(row) is not None and spread(row)<=2 and max(map(abs,differences))<=120
    def pause():
        page.locator('[data-do="play"]:visible').first.click()
    for offset in (4050,15975,16275,16475,23150,32025,32325,39225,13125):
        page.evaluate('ms=>goTo(ms,false)',test.wall+offset)
        hold('position')
    pause()
    page.wait_for_function('ui.playing&&players.every(p=>p.ready&&!p.video.paused)')
    samples=[]
    start=time.monotonic()
    while time.monotonic()-start<9:
        page.wait_for_timeout(122)
        samples.append(page.evaluate(READ))
    pause()
    hold('end')
    values=[spread(r) for r in samples if spread(r) is not None and r[2]<70]
    summarize(values,'Optical spread frames')
    print('Replay samples',len(values),len(samples),samples[-1][0]-samples[0][0],flush=True)
    assert len(values)>=len(samples)*.9 and sorted(values)[int(len(values)*.95)]<=3
    assert samples[-1][0]-samples[0][0]>=8100
    assert not errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('route', nargs='?', default='archive',
                        choices=('archive', 'rtc', 'hls', 'mixed', 'review'))
    parser.add_argument('--segments', type=int, choices=(4,16), default=16,
                        help='Target duration in seconds for each recording file.')
    args = parser.parse_args()
    with ExitStack() as stack:
        mode = os.getenv('VEO_PATH_CLOCK', 'delayed') if args.route in ('archive','review') else 'normal'
        test = setup(stack, True, mode, segments=args.segments)
        if args.route == 'review':
            while time.monotonic()-test.epoch<52:time.sleep(.2)
            past(test)
            assert all(len(s.opens)==1 for s in test.routes.values())
            with ExitStack() as client:
                replay(client,test)
            check_exports(test)
            print('PASS recorded mosaic and exports',mode)
            return
        if args.route == 'archive':
            elapsed = lambda: time.monotonic() - test.epoch
            cut = False
            while elapsed() < (61 if mode=='queued' else 47):
                if not cut and elapsed() > 19:
                    print('Reopen one camera', flush=True)
                    test.routes['yard'].restart.set()
                    cut = True
                time.sleep(.2)
        else:
            if args.route == 'mixed':
                from nvr import realtime
                fast = realtime._tap_input
                def available(cid):
                    return None if cid == 'yard' else fast(cid)
                cap = patch.object(realtime, '_tap_input', available)
                cap.start()
                test.restore = cap.stop
                stack.callback(cap.stop)
            with ExitStack() as client:
                live(client, test, args.route == 'hls')
        past(test)
        assert all(len(s.opens) == (2 if cid == 'yard' else 1)
                   for cid, s in test.routes.items())
        print('PASS synchronized recording and recovery', args.route, mode)


if __name__ == '__main__':
    main()
