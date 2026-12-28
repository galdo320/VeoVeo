"""Full local AI, motion, recording and playback integration lab.

Set VEO_TEST_MEDIAMTX, VEO_TEST_AI_VISION and VEO_TEST_AI_GEMMA to the local
bridge, vision directory and Gemma directory respectively. Put llama-mtmd-cli
on PATH. Set VEOVEO_TEST_WEBKIT=1 for WebKit. No assets are downloaded.
The vision directory must also contain sample.png, a renamed copy of
https://raw.githubusercontent.com/scikit-image/scikit-image/v0.24.0/skimage/data/astronaut.png
(a public-domain fixture). Nothing in the temporary installation is retained.
"""
from contextlib import ExitStack
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time

from playwright.sync_api import sync_playwright

from nvr import ai, ai_vision, common as C, motion, record, record_check, record_health
from testlab.browser_rtc_grid import TONES, check_feeds, lab
from testlab.rtsp_smoke import stop_worker


def grid(stack, image, publishers):
    if hashlib.sha256(image.read_bytes()).hexdigest() != (
            '88431cd9653ccd539741b555fb0a46b61558b301d4110412b5bc28b5e3ea6cb5'):
        raise ValueError('Use the public test fixture only')
    pw = stack.enter_context(sync_playwright())
    browser = pw.webkit.launch() if os.environ.get('VEOVEO_TEST_WEBKIT') == '1' else (
        pw.chromium.launch(channel='chrome', args=['--mute-audio']))
    stack.callback(browser.close)
    print(browser.browser_type.name, browser.version, flush=True)
    page = browser.new_page(viewport={'width': 1440, 'height': 900})
    url, password, writers = lab(stack, backdrop=image, publishers=publishers)
    stack.callback(page.close)
    processes = [w.proc for w in writers]
    indexer = record.Indexer()
    indexer.start()
    stack.callback(indexer.join, 5)
    stack.callback(indexer.stop_flag.set)
    for row in C.db().execute('SELECT * FROM cameras'):
        task = motion.MotionWorker(row)
        task.start()
        stack.callback(task.stop)
    errors = []
    page.on('pageerror', lambda exc: errors.append(str(exc)))
    page.add_init_script("""const play=HTMLMediaElement.prototype.play;
    HTMLMediaElement.prototype.play=function(...args){
        this.volume=0;return play.apply(this,args);
    };
    document.addEventListener('click',()=>{
        window.testContext=new AudioContext();testContext.resume();
    },{capture:true,once:true});""")
    page.goto(url)
    print('Login form loaded', flush=True)
    page.fill('input[name=password]', password)
    started = time.monotonic()
    page.click('#login .primary')
    print('Waiting for all four receivers', flush=True)
    try:
        page.wait_for_function("players.length===4 && players.every(p=>p.ready && p.delivery==='rtc')",
                               timeout=35000)
        page.click('[data-do="sound:gate"]')
        page.wait_for_function("window.testContext?.state==='running'", timeout=5000)
        check_feeds(page, 'Initial received tones (Hz)', 35000)
    except Exception:
        print('Players', page.evaluate("""players.map(p=>[p.c.id,p.delivery,p.ready,p.quality,
            p.video.videoHeight,p.video.muted,p.decodedFrames,p.audioPackets,p.audioCodec,
            rtcFailures.get(p.c.id)?.reason])"""), errors[:3], flush=True)
        raise
    print('Login through four tone checks (s)', round(time.monotonic()-started, 2), flush=True)
    page.evaluate("""() => {
        window.original = new Map(players.map(p=>[p.c.id,p.video]));
        window.maxAge = 0;
        setInterval(()=>{
            for(const p of players){
                if(p.c.id===window.interruptedCamera) continue;
                if(original.get(p.c.id)!==p.video || p.delivery!=='rtc' || p.video.muted!==(p.c.id!=='gate') ||
                    p.video.videoHeight!==1520 || p.video.videoWidth!==2688 ||
                    p.video.paused || p.audioCodec!=='Opus' || !Number.isFinite(p.frameAt)){
                    window.badFeed??=[p.c.id, Math.round(performance.now()), p.delivery,
                        original.get(p.c.id)===p.video, p.video.paused, p.video.muted,
                        p.video.videoWidth, p.video.videoHeight, p.audioCodec,
                        p.recovery?.bufferSwitches, p.recovery?.audioSwitches];
                }
                if(Number.isFinite(p.frameAt))maxAge=Math.max(maxAge, performance.now()-p.frameAt);
            }
        },100);
    }""")
    return page, url, errors, writers, processes


def recording_checks(page, errors, writers, processes, since, interrupted):
    check_feeds(page, 'Final received tones (Hz)', 12000)
    assert not errors, errors
    age = page.evaluate('Math.round(maxAge)')
    change = page.evaluate('window.badFeed')
    assert age < 1500 and not change, (age, change)
    assert all((w.proc is not proc) == (w.cam_id == interrupted) and w.proc.poll() is None and w.verified
               for w, proc in zip(writers, processes))
    print('Peak displayed frame age (ms)', age, flush=True)
    for cid in TONES:
        data = record_check.check(cid)
        sample = data['sample']
        if cid == interrupted:
            assert data['recorder_gaps']['count'] > 0, data
        else:
            assert data['gaps']['count'] == data['recorder_gaps']['count'] == 0, data
        assert sample['status'] == 'ok' and sample['start_ms'] >= since, data
        assert (sample['width'], sample['height']) == (2688, 1520), data
        assert sample['video_codec'] == 'h264' and sample['audio_codec'] == 'aac', data
        assert sample['video_frames'] > 1 and sample['audio_packets'] > 1, data
        intervals = C.db().execute(
            'SELECT start_ms, dur_ms FROM segments WHERE cam=? ORDER BY start_ms', (cid,)).fetchall()
        assert len(intervals) >= 3
        seams = [b[0] - a[0] - a[1] for a, b in zip(intervals, intervals[1:])]
        max_gap, overlap = max(0, max(seams)), max(0, -min(seams))
        if cid != interrupted:
            assert max(max_gap, overlap) <= 100, (cid, max_gap, overlap)
        print('Recorded', cid, len(intervals), 'closed MP4s, max gap (ms)', max_gap,
              'H.264 frames', sample['video_frames'], 'AAC packets', sample['audio_packets'],
              'max overlap (ms)', overlap, flush=True)


def analyze(stack, page, url, directory, image, outage):
    from nvr.ai_worker import Analysis

    class InterruptedAnalysis(Analysis):
        """Simulate a writer alarm only in the AI worker. Keep measuring real files."""
        paused_task = None
        resumed = False

        def pressure(self, cameras):
            actual = super().pressure(cameras)
            if actual or not self._active() or self.resumed:
                return actual
            elapsed = time.monotonic() - self.caption_started
            if elapsed < 1:
                return actual
            if self.paused_task is None:
                self.paused_task = self.task
                print('Simulating an eight-second recording alarm during inference', flush=True)
            assert self.paused_task is self.task and not self.interrupt.is_set()
            if elapsed < 9:
                return 'recording'
            assert self.throttle.is_set() and self.task.is_alive()
            self.resumed = True
            return actual

    engine = ai_vision.Vision(directory, faces=True)
    jpeg = engine.cv.imencode('.jpg', engine.cv.imread(str(image)))[1].tobytes()
    ai.save_people({'fixture': dict(name='Fixture', vector=engine.enroll(jpeg))})
    for key in ai.FLAGS:
        C.set_setting('ai_'+key, '1')
    slow = os.environ.get('VEO_TEST_AI_PAUSE') == '1'
    assert not (slow and outage), 'Choose either the simulated alarm or the RTSP outage'
    worker_class = InterruptedAnalysis if slow else Analysis
    worker = worker_class(detector=engine, gemma_dir=Path(os.environ['VEO_TEST_AI_GEMMA']).resolve(strict=True),
                          executable=shutil.which('llama-mtmd-cli'))
    stop = threading.Event()
    thread = threading.Thread(target=worker.run, args=(stop,), daemon=True)
    thread.start()
    stack.callback(thread.join, 10)
    stack.callback(stop.set)
    start = time.monotonic()
    recognized, described = set(), set()
    paused = restored = None
    while time.monotonic()-start < 220:
        assert thread.is_alive(), 'Analysis exited'
        assert all(record_health.read(cid)['valid'] for cid in TONES if not outage or cid != outage[0])
        if outage and paused is None and worker._active() and recognized == TONES.keys():
            paused = worker.task
            source = outage[1]
            page.evaluate('id => window.interruptedCamera=id', outage[0])
            stop_worker(source)
            assert worker.throttle.wait(12) and paused.is_alive(), 'Gemma did not pause'
            assert not record_health.read(outage[0])['valid']
            page.wait_for_timeout(5000)
            assert worker.task is paused and paused.is_alive()
            restored = time.monotonic()
            replacement = subprocess.Popen(source.args, start_new_session=True)
            stack.callback(stop_worker, replacement)
            print('Restored one RTSP publisher after a writer interruption', flush=True)
        if restored and not worker.throttle.is_set():
            assert record_health.read(outage[0])['valid']
            assert worker.task is paused
            print('Gemma resumed after writer recovery (s)', round(time.monotonic()-restored, 2), flush=True)
            restored = None
        response = page.request.get(url+'api/events')
        assert response.ok, response.status
        before = len(recognized), len(described)
        for event in response.json():
            result = event.get('ai') or {}
            if 'person' in result.get('labels', []) and 'Fixture' in result.get('people', []):
                recognized.add(event['cam'])
                if result.get('description', '').strip():
                    described.add(event['cam'])
        if before != (len(recognized), len(described)):
            print('YOLOX and SFace', len(recognized), 'cameras, Gemma descriptions', len(described),
                  'elapsed (s)', round(time.monotonic()-start, 2), flush=True)
        if recognized == described == TONES.keys():
            if outage:
                assert paused is not None and restored is None
            if slow:
                assert worker.resumed and worker.caption_result['caption_count'] >= 4
                print('Same job resumed and four cameras have saved captions', flush=True)
            return
        page.wait_for_timeout(500)
    raise AssertionError(('AI results incomplete', recognized, described))


def main():
    directory = Path(os.environ['VEO_TEST_AI_VISION']).resolve(strict=True)
    image = directory / 'sample.png'
    with ExitStack() as stack:
        publishers = {}
        page, url, errors, writers, processes = grid(stack, image, publishers)
        outage = ('porch', publishers['porch']) if os.environ.get('VEO_TEST_AI_OUTAGE') == '1' else None
        since = C.now_ms()
        analyze(stack, page, url, directory, image, outage)
        recording_checks(page, errors, writers, processes, since, outage and outage[0])
    print('PASS local analysis, four 1520p streams with audio,',
          'isolated input recovery' if outage else 'unbroken recording')


if __name__ == '__main__':
    main()
