"""Four real, indexed MP4 feeds, with the export worker kept busy throughout.

Run python3 -m testlab.browser_past_grid, optionally with VEOVEO_TEST_WEBKIT=1
for WebKit or VEO_TEST_FULL_SIZE=1 for 2688×1520 at 20 fps.
Only synthetic recordings, a temporary database and a loopback server are used.
"""
from contextlib import ExitStack
from http.server import ThreadingHTTPServer
import os
from pathlib import Path
import secrets
import subprocess
from tempfile import TemporaryDirectory
import threading
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from nvr import record
from testlab.rtsp_smoke import api, C, HOST, PROJECT, start_server


DAY = 86_400_000
CAMERAS = {'north': 'red', 'south': 'lime', 'west': 'blue', 'east': 'yellow'}
WIDTH, HEIGHT, FPS = (2688, 1520, 20) if os.getenv('VEO_TEST_FULL_SIZE') == '1' else (320, 180, 10)
SECONDS = 60


def marked_video(color):
    # The first two squares identify camera and date. The following eight
    # encode elapsed quarter-seconds in *this file*, least significant bit
    # first. This works without fonts and independently of video.currentTime.
    filters = [f'testsrc2=size={WIDTH}x{HEIGHT}:rate={FPS}',
               f'drawbox=x=0:y=0:w=24:h=24:c={color}:t=fill',
               'drawbox=x=24:y=0:w=216:h=24:c=black:t=fill',
               f"drawbox=x=24:y=0:w=24:h=24:c=white:t=fill:enable='gte(n,{2*SECONDS*FPS})'"]
    for bit in range(8):
        counter = f'mod(floor(mod(n,{SECONDS*FPS})*4/{FPS*(1<<bit)}),2)'
        filters.append(f"drawbox=x={48+24*bit}:y=0:w=24:h=24:c=white:t=fill:enable='{counter}'")
    return ','.join(filters)


def recordings(db, target):
    index = record.Indexer()
    starts = {}
    # Bound full-size testsrc2 to camera bitrates instead of producing
    # multi-gigabyte fixtures at the encoder's default quality.
    rate = ['-b:v', '7M', '-maxrate', '8M', '-bufsize', '4M'] if HEIGHT == 1520 else []
    for i, (cam, color) in enumerate(CAMERAS.items()):
        db.execute("INSERT INTO cameras(id,name,url_main,video_codec,audio_codec,width,height,added_ms) "
                   "VALUES (?,?,?,'h264','aac',?,?,?)", (cam, cam, '', WIDTH, HEIGHT, target-DAY-60000))
        incoming = Path(C.cam_dir(cam)) / '.incoming'
        incoming.mkdir(parents=True)
        # Long, non-keyframe seeks into minute-long files with different starts.
        start = target-54650+i*625
        pattern = str(incoming / f'{start}-{secrets.token_hex(8)}-%08d.part')
        subprocess.run([C.FFMPEG, '-nostdin', '-v', 'error', '-f', 'lavfi', '-i', marked_video(color),
                        '-f', 'lavfi', '-i', f'sine=frequency={440+i*110}:sample_rate=48000',
                        '-map', '0:v:0', '-map', '1:a:0', '-t', str(4*SECONDS),
                        '-c:v', 'libx264', '-preset', 'ultrafast', *rate,
                        '-threads', '2', '-g', str(2*FPS), '-bf', '0', '-c:a', 'aac', '-b:a', '64k',
                        '-f', 'segment', '-segment_time', str(SECONDS), '-segment_time_delta', str(.5/FPS),
                        '-reset_timestamps', '1',
                        '-segment_format', 'mp4', '-segment_format_options',
                        'movflags=+frag_keyframe+empty_moov+default_base_moof:flush_packets=1',
                        pattern], check=True)
        for n in range(4):
            # One camera starts its next file late. Its first frame must
            # wait for the common playhead instead of skipping other feeds.
            at = start-(n//2)*DAY+(n%2)*SECONDS*1000
            if cam == 'north' and n%2:
                at += 1700
            path = record.finish_segment(cam, Path(pattern % n), at)
            assert path.stat().st_nlink == 1
            index.index_one({'id': cam}, path)
            starts.setdefault(n, {})[cam] = at
    assert db.execute('SELECT COUNT(*) FROM segments').fetchone()[0] == 16
    return starts


def lab(stack):
    root = Path(stack.enter_context(TemporaryDirectory()))
    storage = root / 'recordings'
    storage.mkdir()
    # A noon recorder keeps "30 minutes ago" on today's date even at midnight.
    clock = C.now_ms
    offset = DAY//2-clock()%DAY
    stack.enter_context(patch.multiple(C, DATA_DIR=str(root), LIVE_DIR=str(root/'live'),
        CACHE_DIR=str(root/'cache'), KEY_PATH=str(root/'key'), DB_PATH=str(root/'test.db'),
        ALLOWED_ROOTS=[str(storage)], DEFAULTS={**C.DEFAULTS, 'root': str(storage)},
        now_ms=lambda: clock()+offset, _local=threading.local()))
    stack.enter_context(patch.multiple(api, SESSIONS={}, WEB_DIR=str(PROJECT/'web')))
    db = C.init_db()
    stack.callback(db.close)
    C.set_setting('display_zone', 'UTC')
    password = secrets.token_urlsafe(18)
    with patch.dict(os.environ, NVR_PASSWORD=password):
        api.bootstrap_user()
    target = C.now_ms()//1000*1000-30*60000
    starts = recordings(db, target)
    attempts = []
    exports = []

    class Handler(api.Handler):
        def api_get(self, path, q):
            if path == '/api/clip.mp4':
                exports.append(path)
            if (path == '/api/playback.mp4' and q.get('cam') == ['west']
                    and q.get('start') == [str(starts[2]['west'])]):
                attempts.append(path)
                if len(attempts) == 1:
                    return self.send_error_json(503, 'Temporary read failure')
            return super().api_get(path, q)

    port = start_server(stack, ThreadingHTTPServer((HOST, 0), Handler))
    return f'http://{HOST}:{port}/', password, target, starts, attempts, exports


def exercise(page, url, password, target, starts, attempts, exports):
    errors = []
    page.on('pageerror', lambda exc: errors.append(str(exc)))
    page.set_default_timeout(15000)
    # Wrap callbacks before any player subscribes, including the callback
    # already pending when the silent decoder failure is injected below.
    page.add_init_script("""(()=>{
      const proto=HTMLVideoElement.prototype, request=proto.requestVideoFrameCallback;
      if(request)proto.requestVideoFrameCallback=function(callback){
        return request.call(this,(...args)=>{
          if(window.fault?.video===this&&!fault.cleared)return;
          callback.apply(this,args);
        });
      };
    })()""")
    page.goto(url)
    page.fill('input[name=password]', password)
    page.click('#login .primary')
    page.wait_for_function('players.length===4 && ui.seek===null')

    def check(n, when, playing=False):
        page.wait_for_function("""([starts,when,playing,width,height,webkit])=>{
          if(ui.playing!==playing || (playing?ui.seek<when:ui.seek!==when) ||
             players.length!==4 || new Set(players.map(p=>p.c.id)).size!==4)return false;
          const times=[];
          for(const p of players){
            const v=p.video;
            if(!p.ready||p.dead||p.error||p.finished||p.segmentStart!==starts[p.c.id]||
               v.seeking||v.paused===playing||v.readyState<2||
               v.videoWidth!==width||v.videoHeight!==height)return false;
            const src=new URL(v.currentSrc);
            if(p.flat){
              if(src.protocol!=='blob:'||p.base<p.segmentStart||p.end-p.base>12000)return false;
            }else if(webkit||src.pathname!=='/api/playback.mp4'||src.searchParams.get('cam')!==p.c.id||
                     Number(src.searchParams.get('start'))!==p.base)return false;
            const stamp=p.base+v.currentTime*1000;
            if(Math.abs(stamp-ui.seek)>(playing?700:250))return false;
            times.push(stamp);
          }
          return Math.max(...times)-Math.min(...times)<700;
        }""", arg=[starts[n], when, playing, WIDTH, HEIGHT, os.getenv('VEOVEO_TEST_WEBKIT') == '1'])
        # seeked/canplay can run just before WebKit presents the new picture.
        # Never let a no-op draw inherit the previous camera's marker.
        cursor, pixels = page.evaluate("""async ()=>{
          await new Promise(requestAnimationFrame);
          await new Promise(requestAnimationFrame);
          const markers={};
          for(const p of players){
            const ctx=document.createElement('canvas').getContext('2d');
            ctx.drawImage(p.video,0,0,240,24,0,0,240,24);
            const row=ctx.getImageData(12,12,217,1).data;
            const [r,g,b]=row, white=i=>row[i*24*4]>128;
            let quarters=0;
            for(let i=0;i<8;i++)if(white(i+2))quarters|=1<<i;
            markers[p.c.id]=[(r>128)*4+(g>128)*2+(b>128),white(1),quarters];
          }
          return [ui.seek,markers];
        }""")
        for cam, rgb in zip(CAMERAS, (4, 2, 1, 6)):
            assert pixels[cam][:2] == [rgb, n>=2], pixels
            frame_ms = pixels[cam][2]*250
            goal_ms = cursor-starts[n][cam]
            assert abs(frame_ms+125-goal_ms) < (850 if playing else 425), (cam, frame_ms, goal_ms)
        return cursor

    try:
        page.evaluate('ms=>goTo(ms,false)', target)
        check(0, target)
        yesterday = target-DAY
        page.fill('#playDate', page.evaluate('ms=>dateOf(ms)', yesterday))
        check(2, yesterday)
        assert len(attempts) >= 2, 'The paused tile did not recover after a 503'
        page.locator('[data-do="play"]:visible').first.click()
        first = check(2, yesterday+1100, playing=True)
        check(2, first+2000, playing=True)
        page.wait_for_function("""()=>players.some(p=>p.c.id==='north'&&p.ready&&
            p.base>ui.seek+400&&p.video.paused)&&players.some(p=>!p.video.paused)""")
        check(3, max(starts[3].values())+1000, playing=True)
        # Freeze one real picture without a reported pause or media error.
        # With frame callbacks, even its media clock keeps advancing. A clock-
        # only watchdog must not be enough to pass this case.
        frozen = page.evaluate("""()=>{
          const v=players[0].video;
          const stamp=v.currentTime, since=performance.now();
          window.fault={id:players[0].c.id,video:v,others:players.slice(1).map(p=>p.video),cleared:false};
          v.pause();
          Object.defineProperties(v,{
            paused:{configurable:true,get:()=>false},
            currentTime:{configurable:true,set:()=>{},get:()=>stamp+
              (v.requestVideoFrameCallback?(performance.now()-since)/1000:0)},
            play:{configurable:true,value:()=>Promise.resolve()}
          });
          v.addEventListener('emptied',()=>{
            delete v.paused;delete v.currentTime;delete v.play;
            fault.cleared=true;
          },{once:true});
          return ui.seek;
        }""")
        # A normal 12-second window rollover must not be mistaken for recovery.
        page.wait_for_function("""()=>fault.cleared||players.every(p=>p.video!==fault.video)""",
                               timeout=8000)
        assert page.evaluate("""()=>fault.others.every(v=>players.some(p=>p.video===v))"""), \
            'A healthy camera was restarted with the stalled one'
        resumed = check(3, frozen+2000, playing=True)
        assert page.evaluate('players.find(p=>p.c.id===fault.id).flat'), 'Stalled tile did not switch to flat MP4'
        check(3, resumed+2000, playing=True)
        check(3, max(starts[3].values())+13500, playing=True)
        page.locator('[data-do="play"]:visible').first.click()
        page.wait_for_function('!ui.playing && players.every(p=>p.video.paused)')
        page.evaluate('''async stamps=>{
            for(const ms of stamps){
              goTo(ms,false);
              await new Promise(requestAnimationFrame);
            }
        }''',
                      [target, yesterday+8500, target-4000, yesterday, target+11050])
        check(1, target+11050)
        page.evaluate('ms=>goTo(ms,false)', target-3600000)
        page.wait_for_function('players.length===4 && players.every(p=>p.finished&&!p.error)')
        page.evaluate('ms=>goTo(ms,false)', target)
        check(0, target)
        assert not exports, 'Playback used the FFmpeg export route'
        assert not errors, errors
    except Exception:
        print('Diagnostics', errors, page.evaluate("""()=>({seek:ui.seek, playing:ui.playing,
          media:players.map(p=>[p.c.id,p.segmentStart,p.base,p.end,p.flat,p.ready,p.error,p.video.currentTime,
            p.video.readyState,p.video.paused,p.video.error?.code,p.media.innerText])})"""))
        raise


def main():
    with ExitStack() as stack:
        fixture = lab(stack)
        pw = stack.enter_context(sync_playwright())
        if os.getenv('VEOVEO_TEST_WEBKIT') == '1':
            browser = pw.webkit.launch()
        else:
            brave = os.getenv('VEO_TEST_BRAVE')
            options = {'executable_path': brave} if brave else {'channel': 'chrome'}
            browser = pw.chromium.launch(args=['--mute-audio'], **options)
        stack.callback(browser.close)
        page = browser.new_page(viewport={'width': 1550, 'height': 900}, timezone_id='Asia/Tokyo')
        with api._clip_lock:
            exercise(page, *fixture)
        print(f'PASS · four {WIDTH}×{HEIGHT} MP4 feeds at {FPS} fps, past date, paused retry, '
              'pixel clocks, silent stall recovery, staggered boundaries and rapid seeks')


if __name__ == '__main__':
    main()
