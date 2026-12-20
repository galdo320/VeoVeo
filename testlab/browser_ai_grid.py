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
import threading
import time

from playwright.sync_api import sync_playwright

from nvr import ai, ai_vision, common as C, motion, record, record_check, record_health
from testlab.browser_rtc_grid import TONES, check_feeds, lab


def grid(stack, image):
    if hashlib.sha256(image.read_bytes()).hexdigest() != (
            '88431cd9653ccd539741b555fb0a46b61558b301d4110412b5bc28b5e3ea6cb5'):
        raise ValueError('Use the public test fixture only')
    pw = stack.enter_context(sync_playwright())
    browser = pw.webkit.launch() if os.environ.get('VEOVEO_TEST_WEBKIT') == '1' else (
        pw.chromium.launch(channel='chrome', args=['--mute-audio']))
    stack.callback(browser.close)
    print(browser.browser_type.name, browser.version, flush=True)
    page = browser.new_page(viewport={'width': 1440, 'height': 900})
    url, password, writers = lab(stack, backdrop=image)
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
                if(original.get(p.c.id)!==p.video || p.delivery!=='rtc' || p.video.muted!==(p.c.id!=='gate') ||
                    p.video.videoHeight!==1520 || p.video.videoWidth!==2688 ||
                    p.video.paused || p.audioCodec!=='Opus') window.badFeed=true;
                maxAge=Math.max(maxAge, performance.now()-p.frameAt);
            }
        },100);
    }""")
    return page, url, errors, writers, processes


def recording_checks(page, errors, writers, processes, since):
    check_feeds(page, 'Final received tones (Hz)', 12000)
    assert not errors, errors
    age = page.evaluate('Math.round(maxAge)')
    assert age < 1500 and not page.evaluate('Boolean(window.badFeed)'), age
    assert all(w.proc is proc and proc.poll() is None and w.verified
               for w, proc in zip(writers, processes))
    print('Peak displayed frame age (ms)', age, flush=True)
    for cid in TONES:
        data = record_check.check(cid)
        sample = data['sample']
        assert data['gaps']['count'] == data['recorder_gaps']['count'] == 0, data
        assert sample['status'] == 'ok' and sample['start_ms'] >= since, data
        assert (sample['width'], sample['height']) == (2688, 1520), data
        assert sample['video_codec'] == 'h264' and sample['audio_codec'] == 'aac', data
        assert sample['video_frames'] > 1 and sample['audio_packets'] > 1, data
        intervals = C.db().execute(
            'SELECT start_ms, dur_ms FROM segments WHERE cam=? ORDER BY start_ms', (cid,)).fetchall()
        assert len(intervals) >= 3
        max_gap = max(0, max(b[0] - a[0] - a[1] for a, b in zip(intervals, intervals[1:])))
        assert max_gap <= 100, (cid, max_gap)
        print('Recorded', cid, len(intervals), 'closed MP4s, max gap (ms)', max_gap,
              'H.264 frames', sample['video_frames'], 'AAC packets', sample['audio_packets'], flush=True)


def analyze(stack, page, url, directory, image):
    from nvr.ai_worker import Analysis
    engine = ai_vision.Vision(directory, faces=True)
    jpeg = engine.cv.imencode('.jpg', engine.cv.imread(str(image)))[1].tobytes()
    ai.save_people({'fixture': dict(name='Fixture', vector=engine.enroll(jpeg))})
    for key in ai.FLAGS:
        C.set_setting('ai_'+key, '1')
    worker = Analysis(detector=engine, gemma_dir=Path(os.environ['VEO_TEST_AI_GEMMA']).resolve(strict=True),
                      executable=shutil.which('llama-mtmd-cli'))
    stop = threading.Event()
    thread = threading.Thread(target=worker.run, args=(stop,), daemon=True)
    thread.start()
    stack.callback(thread.join, 10)
    stack.callback(stop.set)
    start = time.monotonic()
    recognized, described = set(), set()
    while time.monotonic()-start < 220:
        assert thread.is_alive(), 'Analysis exited'
        assert all(record_health.read(cid)['valid'] for cid in TONES)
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
            return
        page.wait_for_timeout(500)
    raise AssertionError(('AI results incomplete', recognized, described))


def main():
    directory = Path(os.environ['VEO_TEST_AI_VISION']).resolve(strict=True)
    image = directory / 'sample.png'
    with ExitStack() as stack:
        page, url, errors, writers, processes = grid(stack, image)
        since = C.now_ms()
        analyze(stack, page, url, directory, image)
        recording_checks(page, errors, writers, processes, since)
    print('PASS local analysis, unbroken recording, four simultaneous 1520p H.264 + Opus streams')


if __name__ == '__main__':
    main()
