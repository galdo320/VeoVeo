"""Four RTSP profiles and one local recorder. Run with python3 -m testlab.browser_profiles."""
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time
import unittest
from unittest.mock import patch

from nvr import api, common as C, motion, onboarding, preview, record
from testlab import fakecam, test_api
from testlab.rtsp_smoke import HOST, source
from testlab.test_onboarding import CHANNELS, sample
from testlab.test_profiles import wait


class ProfilePlayback(unittest.TestCase):
    post = test_api.APIContract.post

    def setUp(self):
        test_api.APIContract.setUp(self)
        self.browser = {'user': 'admin'}
        self.handler.session = lambda: self.browser
        self.addCleanup(preview.shutdown)

    def gate(self):
        return C.db().execute("SELECT * FROM cameras WHERE id='gate'").fetchone()

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg required')
    def test_live_sessions_share_extra_profiles_and_leave_recording_intact(self):
        server = fakecam.Server((HOST, 0), fakecam.Handler)
        self.addCleanup(server.server_close)
        server.cam = fakecam.Cam({'ch%d' % i:source(Path(C.DATA_DIR),width,20)
                                  for i, (width, _) in enumerate(CHANNELS,1)}, 4)
        server.epoch = time.time()
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        base = 'rtsp://%s:%d/ch' % server.server_address
        rows = [(base+str(i),dict(sample(*size),fps=20,audio_codec='')) for i,size in enumerate(CHANNELS,1)]
        onboarding.save({'name':'Gate'},rows[0][0],rows[-1][0],rows[0][1],rows[-1][1],'rtsp',profiles=rows)
        def read_hls(quality):
            folder = Path(C.live_dir('gate',quality))
            chunk = next(n for n in (folder/'index.m3u8').read_text().splitlines() if n.endswith('.m4s'))
            output = Path(C.DATA_DIR) / ('part-' + quality + '.mp4')
            output.write_bytes((folder/'init.mp4').read_bytes()+(folder/chunk).read_bytes())
            return C.stream_info(str(output))['height']
        def request(quality, viewer, release=False):
            status, result = self.post('/api/cameras/gate/preview',dict(quality=quality,viewer=viewer,release=release))
            self.assertEqual(status,200)
            return result['ready']
        with patch.object(C,'SEGMENT_SECONDS',3):
            camera = self.gate()
            recorder = record.Recorder(camera)
            recorder.start()
            self.addCleanup(recorder.stop)
            worker = motion.MotionWorker(camera)
            worker.start()
            self.addCleanup(worker.stop)
            self.addCleanup(preview.shutdown)
            wait(lambda:recorder.state=='recording' and record.fresh_playlist('gate','sub'),20)
            pid = recorder.proc.pid
            self.assertEqual((read_hls('main'),read_hls('sub')), (1520,360))
            for quality, height in [('p1',1080),('p2',720)]:
                request(quality,'phone')
                wait(lambda:request(quality,'desktop'))
                self.assertEqual(read_hls(quality),height)
                self.assertTrue(preview.allowed('gate',quality))
                self.assertEqual(recorder.proc.pid,pid)
            self.assertEqual(server.cam.clients,4)
            self.assertEqual(len(preview._workers),2)
            for quality in ('p1','p2'):
                request(quality,'phone',True)
                self.assertTrue(request(quality,'desktop'))
                request(quality,'desktop',True)
            wait(lambda:not preview._workers and server.cam.clients==2)
            if os.environ.get('VEOVEO_BROWSER') == '1':
                self.browsers(server.cam)
            def closed():
                return sorted(self.root.rglob('*.mp4'))
            count = len(closed())
            wait(lambda:len(closed())>count)
            parts = closed()
            timings = []
            for part in parts:
                info = C.probe(str(part), rtsp=False)
                self.assertEqual(info['streams'][0]['height'],1520)
                timings.append((record.segment_start_ms(part), round(1000 * float(info['format']['duration']))))
                subprocess.run([C.FFMPEG,'-v','error','-xerror','-i',str(part),'-f','null','-'],check=True)
            self.assertEqual(recorder.proc.pid,pid)
            self.assertEqual(recorder.state,'recording')
            self.assertEqual(C.db().execute('SELECT COUNT(*) FROM gaps').fetchone()[0],0)
            # Stream copy cuts on actual keyframes, so the first file can be
            # longer than the target. Compare each boundary with decoded extent.
            self.assertTrue(all(abs(start + duration - nxt) <= 100
                                for (start, duration), (nxt, _) in zip(timings,timings[1:])),timings)
            print(f'Validated {len(parts)} consecutive 1520p MP4 files, one continuous recorder PID',flush=True)



    def browsers(self, camera):
        from playwright.sync_api import sync_playwright
        from contextlib import ExitStack
        from http.server import ThreadingHTTPServer
        from testlab.rtsp_smoke import start_server
        with ExitStack() as stack:
            stack.enter_context(patch.dict(os.environ, {'NVR_PASSWORD':'temporary-lab-password'}))
            api.bootstrap_user()
            server = ThreadingHTTPServer((HOST,0),api.Handler)
            port = start_server(stack,server)
            pw = stack.enter_context(sync_playwright())
            brave = os.getenv('VEO_TEST_BRAVE')
            desktop = pw.chromium.launch(executable_path=str(Path(brave).resolve(strict=True)),
                                         args=['--mute-audio']) if brave else pw.chromium.launch(channel='chrome')
            stack.callback(desktop.close)
            webkit = pw.webkit.launch()
            stack.callback(webkit.close)
            laptop = desktop.new_page(viewport={'width':1320,'height':900})
            phone = webkit.new_page(viewport={'width':390,'height':844},is_mobile=True,has_touch=True)
            errors = []

            def check(page, quality, height):
                page.select_option('.liveQuality',quality)
                page.wait_for_function('''expected=>{
                    const p=players[0];
                    if(!p?.ready || p.video.videoHeight!==expected || p.error || p.firstMs==null)return false;
                    if(!p.video.dataset.first)p.video.dataset.first=p.video.currentTime;
                    if(p.video.currentTime - Number(p.video.dataset.first)<0.3)return false;
                    const canvas=document.createElement('canvas');
                    canvas.width=canvas.height=16;
                    const ctx=canvas.getContext('2d');
                    ctx.drawImage(p.video,0,0,16,16);
                    return ctx.getImageData(0,0,16,16).data.some((v,i)=>i%4!==3&&v>20);
                }''',arg=height)
                print('Phone' if page==phone else 'Desktop',quality,height,'first frame (ms)',page.evaluate('players[0].firstMs'),flush=True)

            for page in (laptop,phone):
                page.set_default_timeout(20000)
                page.on('pageerror',lambda error:errors.append(str(error)))
                page.goto(f'http://{HOST}:{port}')
                page.fill('#login input[name=password]','temporary-lab-password')
                page.click('#login .primary')
                page.wait_for_selector('.liveQuality')
                self.assertEqual(page.locator('.liveQuality option').count(),6)
                self.assertEqual(page.input_value('.liveQuality'),'main')
                names=page.locator('.liveQuality option').all_text_contents()
                self.assertEqual([name.split(' · ')[0] for name in names[2:]],['1520p','1080p','720p','360p'])
                self.assertIn('Recording',names[2])
                self.assertTrue(page.locator('.liveQuality').evaluate('''el=>{
                    const r=el.getBoundingClientRect();
                    return document.elementFromPoint(r.left+r.width/2,r.top+r.height/2)===el;
                }'''))
                check(page,'main',1520)
                check(page,'max',1520)
                check(page,'p1',1080)
            self.assertEqual(camera.clients,3)
            for page in (laptop,phone):
                for quality,height in [('p2',720),('main',1520),('sub',360),('p1',1080)]:
                    check(page,quality,height)
                page.reload()
                page.wait_for_selector('.liveQuality')
                self.assertEqual(page.input_value('.liveQuality'),'p1')
                check(page,'main',1520)
            self.assertFalse(errors,errors)
            # Reload may discard the prior document before the best-effort
            # release arrives. The server must expire it independently.
            wait(lambda:not preview._workers and camera.clients==2,preview.LEASE + 5)


if __name__ == '__main__':
    unittest.main()
