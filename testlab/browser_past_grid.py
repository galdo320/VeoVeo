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


def recordings(db, target):
    index = record.Indexer()
    starts = {}
    for i, (cam, color) in enumerate(CAMERAS.items()):
        db.execute("INSERT INTO cameras(id,name,url_main,video_codec,audio_codec,width,height,added_ms) "
                   "VALUES (?,?,?,'h264','aac',?,?,?)", (cam, cam, '', WIDTH, HEIGHT, target-DAY-60000))
        incoming = Path(C.cam_dir(cam)) / '.incoming'
        incoming.mkdir(parents=True)
        # Each camera crosses the segment boundary at a different moment.
        # Two colored swatches identify the camera and date in decoded pixels.
        seconds = 10+i
        start = target-8000+i*125
        pattern = str(incoming / f'{start}-{secrets.token_hex(8)}-%08d.part')
        video = (f'testsrc2=size={WIDTH}x{HEIGHT}:rate={FPS},drawbox=x=0:y=0:w=24:h=24:c={color}:t=fill,'
                 'drawbox=x=24:y=0:w=24:h=24:c=black:t=fill,'
                 f"drawbox=x=24:y=0:w=24:h=24:c=white:t=fill:enable='gte(t,{2*seconds})'")
        subprocess.run([C.FFMPEG, '-nostdin', '-v', 'error', '-f', 'lavfi', '-i', video,
                        '-f', 'lavfi', '-i', f'sine=frequency={440+i*110}:sample_rate=48000',
                        '-map', '0:v:0', '-map', '1:a:0', '-t', str(4*seconds),
                        '-c:v', 'libx264', '-preset', 'ultrafast',
                        '-threads', '2', '-g', str(FPS), '-bf', '0', '-c:a', 'aac', '-b:a', '64k',
                        '-f', 'segment', '-segment_time', str(seconds), '-segment_time_delta', str(.5/FPS),
                        '-reset_timestamps', '1',
                        '-segment_format', 'mp4', '-segment_format_options',
                        'movflags=+frag_keyframe+empty_moov+default_base_moof:flush_packets=1',
                        pattern], check=True)
        for n in range(4):
            # One camera starts its next file late. Its first frame must
            # wait for the common playhead instead of skipping other feeds.
            at = start-(n//2)*DAY+(n%2)*seconds*1000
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
    page.goto(url)
    page.fill('input[name=password]', password)
    page.click('#login .primary')
    page.wait_for_function('players.length===4 && ui.seek===null')

    def check(n, when, playing=False):
        page.wait_for_function("""([starts,when,playing,width,height])=>{
          if(ui.playing!==playing || (playing?ui.seek<when:ui.seek!==when) ||
             players.length!==4 || new Set(players.map(p=>p.c.id)).size!==4)return false;
          const times=[];
          for(const p of players){
            const v=p.video;
            if(!p.ready||p.dead||p.error||p.finished||p.base!==starts[p.c.id]||
               v.seeking||v.paused===playing||v.readyState<2||
               v.videoWidth!==width||v.videoHeight!==height)return false;
            const src=new URL(v.currentSrc);
            if(src.pathname!=='/api/playback.mp4'||src.searchParams.get('cam')!==p.c.id||
               Number(src.searchParams.get('start'))!==p.base)return false;
            const stamp=p.base+v.currentTime*1000;
            if(Math.abs(stamp-ui.seek)>(playing?700:250))return false;
            times.push(stamp);
          }
          return Math.max(...times)-Math.min(...times)<700;
        }""", arg=[starts[n], when, playing, WIDTH, HEIGHT])
        pixels = page.evaluate("""()=>{
          const ctx=document.createElement('canvas').getContext('2d');
          const markers={};
          for(const p of players){
            ctx.drawImage(p.video,0,0);
            const [r,g,b]=ctx.getImageData(12,12,1,1).data;
            const yesterday=ctx.getImageData(36,12,1,1).data[0]>128;
            markers[p.c.id]=[(r>128)*4+(g>128)*2+(b>128),yesterday];
          }
          return markers;
        }""")
        assert pixels == {cam: [rgb, n>=2] for cam, rgb in zip(CAMERAS, (4, 2, 1, 6))}, pixels

    try:
        page.evaluate('ms=>goTo(ms,false)', target)
        check(0, target)
        yesterday = target-DAY
        page.fill('#playDate', page.evaluate('ms=>dateOf(ms)', yesterday))
        check(2, yesterday)
        assert len(attempts) >= 2, 'The paused tile did not recover after a 503'
        page.locator('[data-do="play"]:visible').first.click()
        page.wait_for_function("""()=>players.some(p=>p.c.id==='north'&&p.ready&&
            p.base>ui.seek+400&&p.video.paused)&&players.some(p=>!p.video.paused)""")
        check(3, max(starts[3].values())+1000, playing=True)
        page.locator('[data-do="play"]:visible').first.click()
        page.wait_for_function('!ui.playing && players.every(p=>p.video.paused)')
        page.evaluate('''async stamps=>{
            for(const ms of stamps){
              goTo(ms,false);
              await new Promise(requestAnimationFrame);
            }
        }''',
                      [target, yesterday+8500, target-4000, yesterday, target+7500])
        check(1, target+7500)
        page.evaluate('ms=>goTo(ms,false)', target-3600000)
        page.wait_for_function('players.length===4 && players.every(p=>p.finished&&!p.error)')
        page.evaluate('ms=>goTo(ms,false)', target)
        check(0, target)
        assert not exports, 'Playback used the FFmpeg export route'
        assert not errors, errors
    except Exception:
        print('Diagnostics', errors, page.evaluate("""()=>({seek:ui.seek, playing:ui.playing,
          media:players.map(p=>[p.c.id,p.base,p.ready,p.error,p.video.currentTime,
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
              'staggered boundaries and rapid seeks')


if __name__ == '__main__':
    main()
