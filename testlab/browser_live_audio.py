"""Exercise real rolling HLS and a recording writer, with no external camera."""
from contextlib import ExitStack
from http.server import ThreadingHTTPServer
import os
from pathlib import Path
import secrets
import subprocess
from tempfile import TemporaryDirectory
import threading
import time
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from nvr import api, common as C, record
from testlab.rtsp_smoke import HOST, PROJECT, start_server


def main():
    with ExitStack() as stack:
        root = Path(stack.enter_context(TemporaryDirectory()))
        storage = root / 'recordings'
        storage.mkdir()
        source = root / 'source.mp4'
        # Atypical camera audio clock and two-second H.264 keyframe spacing.
        # Silence avoids any sound from the test machine. browser_audio.py
        # checks the content of an independently generated, non-silent track.
        subprocess.run([C.FFMPEG, '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                        'testsrc2=size=320x180:rate=20,pad=2688:1520:0:0:color=gray',
                        '-f', 'lavfi', '-i', 'anullsrc=r=8000:cl=mono', '-t', '14',
                        '-c:v', 'libx264', '-preset', 'ultrafast', '-threads', '2', '-bf', '0',
                        '-g', '40', '-c:a', 'aac', '-b:a', '24k', str(source)], check=True)
        stack.enter_context(patch.multiple(C, DATA_DIR=str(root), LIVE_DIR=str(root/'live'),
            CACHE_DIR=str(root/'cache'), KEY_PATH=str(root/'key'), DB_PATH=str(root/'test.db'),
            ALLOWED_ROOTS=[str(storage)], DEFAULTS={**C.DEFAULTS, 'root': str(storage)},
            SEGMENT_SECONDS=4, _local=threading.local()))
        stack.enter_context(patch.object(C, 'input_args',
            side_effect=lambda url: ['-nostdin', '-re', '-stream_loop', '-1', '-i', url]))
        stack.enter_context(patch.multiple(api, SESSIONS={}, WEB_DIR=str(PROJECT/'web')))
        db = C.init_db()
        stack.callback(db.close)
        password = secrets.token_urlsafe(16)
        with patch.dict(os.environ, NVR_PASSWORD=password):
            api.bootstrap_user()
        db.execute("INSERT INTO cameras(id,name,url_main,audio,video_codec,audio_codec,width,height,added_ms) "
                   "VALUES ('gate','Gate',?,1,'h264','aac',2688,1520,?)", (str(source), C.now_ms()))
        writer = record.Recorder(db.execute('SELECT * FROM cameras').fetchone())
        writer.start()
        stack.callback(writer.stop)
        port = start_server(stack, ThreadingHTTPServer((HOST, 0), api.Handler))
        pw = stack.enter_context(sync_playwright())
        browser = pw.webkit.launch()
        stack.callback(browser.close)
        page = browser.new_page(is_mobile=True, has_touch=True, viewport={'width':390,'height':844})
        native = os.environ.get('VEOVEO_TEST_NATIVE_HLS') == '1'
        if native:
            page.route('**/vendor/hls.light.min.js*',
                       lambda route: route.fulfill(body='', content_type='application/javascript'))
        errors, main_requests = [], []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.on('request', lambda req: main_requests.append(req.url) if '/live/gate/main/' in req.url else None)
        deadline = time.monotonic()+25
        while time.monotonic() < deadline and len(list(storage.rglob('*.mp4'))) < 2:
            time.sleep(.15)
        before = len(list(storage.rglob('*.mp4')))
        assert before >= 2
        pid = writer.proc.pid
        page.goto(f'http://{HOST}:{port}/')
        page.fill('input[name=password]', password)
        page.tap('#login .primary')
        page.wait_for_function("""native=>{
            const p=players[0];
            return p?.ready && p.video.videoHeight===1520 &&
                (native ? !p.hls && p.video.audioTracks?.length>0 : p.audioAt>0);
        }""", arg=native)
        page.evaluate("window.original=players[0];window.firstTime=original.video.currentTime")
        sound = page.locator('[data-do="sound:gate"]')
        for seconds, enabled in [(16, True), (19, False), (24, True)]:
            sound.tap()
            page.wait_for_function("""([seconds,enabled])=>{
                const p=players[0], v=p.video;
                if(p!==original||p.error||p.delivery!=='picture')throw Error('Player restarted');
                const audio=p.hls ? p.audioEnd>v.currentTime && performance.now()-p.audioAt<4000 :
                    v.audioTracks[0]?.enabled;
                return !v.paused && p.ready && v.muted!==enabled && v.videoHeight===1520 &&
                    v.currentTime>firstTime+seconds && audio && performance.now()-p.frameAt<500;
            }""", arg=[seconds,enabled], timeout=26000)
            assert sound.get_attribute('aria-pressed')==str(enabled).lower()
        page.tap('[data-do="more:gate"]')
        page.tap('[data-do="diagnose:gate"]')
        result = page.locator('#diagnostics').inner_text()
        assert 'MPEG-TS' in result and (native or 'Audio buffered' in result) and 'Enabled' in result, result
        assert not errors and not main_requests, (errors,main_requests)
        after = len(list(storage.rglob('*.mp4')))
        assert after>=before+5 and writer.proc.pid==pid and writer.stats['reconnects']==0
        print('PASS ·', 'Native HLS' if native else 'Hls.js',
              '· 24 s rolling 1520p + AAC, three sound toggles, same player,',
              after-before, 'new MP4 files, one writer')


if __name__=='__main__':
    main()
