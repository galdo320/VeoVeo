"""Four private loopback sources, real FFmpeg workers and Chrome. No NAS required.

Run from the project root. --sample-only works on 0.5.0 for a comparison.
Each generated substream contains a machine-readable frame number. The fake
camera records its send time. Chrome samples that number on decoded pixels.
"""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch

sys.path.insert(0, os.getcwd())
from playwright.sync_api import sync_playwright
from testlab.rtsp_smoke import (C, api, fakecam, HOST, Lab, start_server, stop_worker,
                                source, ThreadingHTTPServer)


def wait(condition, seconds=35):
    deadline = time.monotonic()+seconds
    while time.monotonic()<deadline:
        if condition():
            return
        time.sleep(.25)
    raise AssertionError(condition)


def marker(root):
    path = root/'counter.h264'
    # One full cycle every 25.6 seconds. Big blocks survive chroma subsampling.
    graph = 'color=c=black:s=640x360:r=10,'+','.join(
        f"drawbox=x={i*60}:y=0:w=52:h=70:c=white:t=fill:enable='mod(floor((t*10+.1)/{2**i}),2)'"
        for i in range(8))
    subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i',graph,'-frames:v','256',
                    '-c:v','libx264','-preset','ultrafast','-threads','1','-bf','0',
                    '-g','10','-pix_fmt','yuv420p','-f','h264',str(path)], check=True)
    return fakecam.Stream(path,10)


def sample(root, args, results):
    streams = {'main':source(root,2688,20),'sub':marker(root)}
    counter = {id(au):i for i,au in enumerate(streams['sub'].aus)}
    assert len(counter)==256
    sender=threading.local()
    packetize=fakecam.rtp_packets

    class TimedHandler(fakecam.Handler):
        def pump(self):
            sender.times=self.server.times
            super().pump()

    def send(au,*args):
        if id(au) in counter:
            sender.times[counter[id(au)]]=time.time_ns()//1000000
        return packetize(au,*args)

    with ExitStack() as stack:
        stack.enter_context(patch.object(fakecam,'rtp_packets',send))
        recordings=root/'video'
        recordings.mkdir()
        data, live=root/'config', root/'live'
        stack.enter_context(patch.multiple(C, DATA_DIR=str(data), LIVE_DIR=str(live),
            DB_PATH=str(data/'veoveo.db'), KEY_PATH=str(data/'secret.key'),CACHE_DIR=str(live/'cache'),
            SEGMENT_SECONDS=5,ALLOWED_ROOTS=[str(recordings)],_local=threading.local(),
            DEFAULTS={**C.DEFAULTS,'root':str(recordings)}))
        stack.enter_context(patch.multiple(api,SESSIONS={},WEB_DIR=str(Path.cwd()/'web')))
        db=C.init_db()
        stack.callback(db.close)
        C.set_setting('retention_mode','never')
        password=os.urandom(20).hex()
        with patch.dict(os.environ,NVR_PASSWORD=password):
            api.bootstrap_user()
        sources={}
        for i in range(4):
            server=fakecam.Server((HOST,0),TimedHandler)
            server.cam=fakecam.Cam(streams,4)
            server.epoch=time.time()
            server.times={}
            url='rtsp://127.0.0.1:'+str(start_server(stack,server))
            cid='gate'+str(i)
            db.execute('INSERT INTO cameras(id,name,url_main,url_sub,width,height,video_codec,added_ms) '
                       'VALUES(?,?,?,?,?,?,?,?)',(cid,cid,url+'/main',url+'/sub',2688,1520,'h264',C.now_ms()+i))
            C.set_setting('stream_meta_'+cid,json.dumps(dict(main=dict(height=1520,width=2688,video_codec='h264'),
                                                          sub=dict(height=360,width=640,video_codec='h264'),source='rtsp')))
            sources[cid]=server
        lab=Lab(start_server(stack,ThreadingHTTPServer((HOST,0),api.Handler)),password)
        lab.request('/api/login',{'user':'admin','password':password})
        settings={k:v for k,v in os.environ.items() if not k.startswith('NVR_')}
        settings.update(NVR_ROOTS=str(recordings),NVR_DATA=str(data),NVR_LIVE=str(live),NVR_SEGMENT_SECONDS='5')
        workers={}
        def boot(role):
            workers[role]=subprocess.Popen([sys.executable,'-B','-m','nvr.main',role],
                env=settings,start_new_session=True,stdout=subprocess.DEVNULL)
            stack.callback(lambda p: stop_worker(p) if p.poll() is None else None,workers[role])

        pw=stack.enter_context(sync_playwright())
        chrome=pw.chromium.launch(channel='chrome')
        stack.callback(chrome.close)
        errors=[]
        def view(cold=False):
            page=chrome.new_page(viewport={'width':1340,'height':900},timezone_id='Asia/Tokyo')
            page.on('pageerror',lambda exc:errors.append(str(exc)))
            page.add_init_script('window.cold='+str(cold).lower())
            page.add_init_script("""window.first={};window.readyFrames={};

                const append=Element.prototype.append;
                Element.prototype.append=function(...args){
                  const result=append.apply(this,args);
                  for(const v of args)if(v instanceof HTMLVideoElement){
                    const cid=this.closest('.feed')?.dataset.cam, t=performance.now();
                    v.requestVideoFrameCallback((n,m)=>{
                      if(cid&&v.isConnected&&(window.cold||v.videoWidth===640)){
                        window.first[cid]??=Math.round(n-t);
                        window.readyFrames[cid]??=[Math.round(n-window.openTime),v.videoWidth];
                      }
                    });
                  }
                  return result;
                }""")
            page.goto(lab.url)
            page.fill('input[name=password]',password)
            page.evaluate('window.openTime=performance.now()')
            page.click('#login .primary')
            page.wait_for_function('Object.keys(first).length===4',timeout=40000)
            return page
        started=time.perf_counter()
        for role in ['recorder','motion']:
            boot(role)
        if args.cold_view:
            cold=view(True)
            results['login_to_first_frame_ms_width']=cold.evaluate('readyFrames')
            results['player_first_frame_ms']=cold.evaluate('first')
            cold.wait_for_function('players.length===4 && players.every(p=>p.ready&&!p.error&&p.video.videoWidth===640)',timeout=35000)
            wait(lambda:all(c['recording'] for c in api.full_state()['cameras']))
            sources['gate1'].cam.outage_until=time.time()+12
            until=sources['gate1'].cam.outage_until
            wait(lambda:not next(c for c in api.full_state()['cameras'] if c['id']=='gate1')['recording'])
            wait(lambda:time.time()>until)
            wait(lambda:all(c['recording'] for c in api.full_state()['cameras']),60)
            results['recording_after_restore_s']=round(time.time()-until,1)
            cold.wait_for_function("""players.length===4 && players.every(p=>
                p.ready&&!p.error&&p.video.videoWidth===640&&!p.video.paused&&performance.now()-p.frameAt<500)""", timeout=50000)
            results['grid_recovered_by_s']=round(time.time()-until,1)
            assert not errors,errors
            print('PASS',results,flush=True)
            cold.close()
            return
        published={}
        def timed():
            for cid in sources:
                for q in streams:
                    if (live/'live'/cid/q/'index.m3u8').is_file():
                        published.setdefault(cid+'-'+q,round((time.perf_counter()-started)*1000))
            return len(published)==8
        wait(timed)
        results.update(cold_playlist_ms=published)
        wait(lambda:all(c['recording'] for c in api.full_state()['cameras']))
        time.sleep(7)
        page=view()
        results['warm_first_frame_ms']=page.evaluate('first')
        codes={cid:set() for cid in sources}
        values={cid:[] for cid in sources}
        for _ in range(6):
            page.wait_for_timeout(650)
            stamps=page.evaluate("""()=>Array.from(document.querySelectorAll('.feed'),el=>{
              const v=el.querySelector('video'),canvas=document.createElement('canvas');
              canvas.width=640;canvas.height=360;
              const ctx=canvas.getContext('2d');ctx.drawImage(v,0,0,640,360);
              let n=0;
              for(let i=0;i<8;i++)if(ctx.getImageData(i*60+25,35,1,1).data[0]>120)n|=1<<i;
              return [el.dataset.cam,n,Date.now()];
            })""")
            for cid,n,stamp in stamps:
                codes[cid].add(n)
                values[cid].append(stamp-sources[cid].times[n])
        assert all(len(s)>1 for s in codes.values()),codes
        assert all(len(set(v))>1 and 0<min(v)<max(v)<22000 for v in values.values()),values
        results.update(frame_age_ms=values,median_age_ms={c:statistics.median(v) for c,v in values.items()})
        print(json.dumps(results),flush=True)
        if args.sample_only:
            page.close()
            return
        saved=lab.request('/api/settings',dict(time_format='12',display_zone='America/Puerto_Rico',
                     alert_delay=10,alert_storage=False,allow_fallback=True),method='PATCH')
        assert saved['time_format']=='12'
        second=view()
        if args.soak_seconds:
            latest=lambda:dict(db.execute('SELECT cam,max(start_ms) FROM segments GROUP BY cam'))
            since=time.monotonic()
            initial=latest()
            samples=0
            while time.monotonic()-since<args.soak_seconds:
                page.wait_for_timeout(5000)
                assert all(c['recording'] for c in api.full_state()['cameras'])
                for tab in (page,second):
                    assert tab.evaluate('players.length===4&&players.every(p=>p.ready&&!p.error&&!p.video.paused)')
                samples+=1
            assert all(latest()[k]>t for k,t in initial.items())
            results.update(soak_seconds=round(time.monotonic()-since,1),soak_samples=samples)

        for _ in range(6):
            page.click('[data-do="nav:events"]')
            page.wait_for_selector('#eventDay')
            page.click('[data-do="nav:live"]')
            page.wait_for_function('players.length===4 && players.every(p=>p.ready&&!p.error)')
        assert all(s.cam.clients==2 for s in sources.values())
        results['open_close_cycles']=6
        assert all(c['recording'] for c in api.full_state()['cameras'])
        second.close()
        page.close()
        def ends():
            return dict(db.execute('SELECT cam,MAX(start_ms+dur_ms) FROM segments GROUP BY cam'))
        wait(lambda:len(ends())==4)
        old=ends()
        pressure=subprocess.Popen([sys.executable,'-c',
           'import time,hashlib; a=bytearray(b"x")*(64*1024**2); end=time.time()+8\nwhile time.time()<end: hashlib.sha256(a).digest()'])
        try:
            for cid in sources:
                a=db.execute('SELECT MIN(start_ms) FROM segments WHERE cam=?',(cid,)).fetchone()[0]
                clip=lab.request(f'/api/clip.mp4?cam={cid}&start={a}&dur=10000&download=1',raw=True)
                dest=root/(cid+'.mp4')
                dest.write_bytes(clip)
                assert C.stream_info(str(dest))['width']==2688
                subprocess.run(['ffmpeg','-v','error','-xerror','-i',str(dest),'-f','null','-'],check=True)
            pressure.wait(12)
        finally:
            if pressure.poll() is None:
                pressure.terminate()
                pressure.wait()
        wait(lambda:all(ends()[k]>old[k] for k in sources))
        results['exports_during_recording']=4
        a=db.execute('SELECT MAX(a) FROM (SELECT MIN(start_ms) a FROM segments GROUP BY cam)').fetchone()[0]+1000
        wait(lambda:min(ends().values())>a+55000,70)
        third=view()
        third.evaluate('a=>{ui.speed=4;goTo(a,true)}',a)
        third.wait_for_function('a=>ui.seek>a+46500&&players.length===4&&players.every(p=>p.ready&&!p.error&&p.base<=ui.seek&&p.end>ui.seek)',arg=a,timeout=35000)
        skew=third.evaluate('()=>players.map(p=>Math.round(p.base+p.video.currentTime*(p.video.reviewScale||1)*1000-ui.seek))')
        results['playback_skew_ms']=skew
        assert max(skew)-min(skew)<1000
        third.close()
        old=ends()
        assert all(c['recording'] for c in api.full_state()['cameras'])
        assert not db.execute('SELECT * FROM gaps WHERE end_ms IS NOT NULL AND end_ms-start_ms>4000').fetchall()
        sources['gate1'].cam.outage_until=time.time()+8
        wait(lambda:not next(c for c in api.full_state()['cameras'] if c['id']=='gate1')['recording'])
        wait(lambda:all(c['recording'] for c in api.full_state()['cameras']),60)
        wait(lambda:all(ends()[k]>old[k] for k in sources))
        gaps=list(db.execute('SELECT cam,end_ms-start_ms FROM gaps WHERE end_ms-start_ms>4000'))
        assert gaps and set(r[0] for r in gaps)=={'gate1'},[tuple(x) for x in gaps]
        results['gaps_after_outage']=[tuple(x) for x in gaps]
        stop_worker(workers['recorder'])
        wait(lambda:all(s.cam.clients<=1 for s in sources.values()))
        old=ends()
        boot('recorder')
        wait(lambda:all(ends()[k]>old[k]+5000 for k in sources))
        results['recorder_restart']=True
        for role in workers:
            stop_worker(workers[role])
        wait(lambda:not any(s.cam.clients for s in sources.values()))
        old=ends()
        for role in workers:
            boot(role)
        wait(lambda:all(ends()[k]>old[k]+5000 for k in sources))
        wait(lambda:all(c['recording'] and c['live']['sub'] for c in api.full_state()['cameras']))
        results['media_services_restart']=True
        assert lab.request('/api/state')['settings']['time_format']=='12'
        assert db.execute('PRAGMA quick_check').fetchone()[0]=='ok'
        assert not errors,errors
        results['seconds']=round(time.perf_counter()-started,1)
        results['indexed_count']=db.execute('SELECT COUNT(*) FROM segments').fetchone()[0]
        print('PASS',results,flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--cold-view',action='store_true')
    parser.add_argument('--sample-only',action='store_true')
    parser.add_argument('--json',type=Path)
    parser.add_argument('--soak-seconds',type=int,default=0)
    args=parser.parse_args()
    results={'version':api.VERSION}
    try:
        with tempfile.TemporaryDirectory() as location:
            sample(Path(location),args,results)
    finally:
        if args.json:
            args.json.write_text(json.dumps(results,indent=2))
