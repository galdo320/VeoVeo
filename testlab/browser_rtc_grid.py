"""Four real loopback WebRTC receivers, one isolated publisher outage.

Run with VEO_TEST_MEDIAMTX pointing to a local MediaMTX executable. As in
browser_realtime, set VEOVEO_TEST_WEBKIT=1 for WebKit or VEO_TEST_BRAVE for
a Chromium alternative. All recordings, browser data and ports are ephemeral.
"""
from contextlib import ExitStack
import os
from pathlib import Path
import secrets
import socket
import subprocess
import tempfile
import threading
import time
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from nvr import api, common as C, realtime, record
from testlab.browser_realtime import port, start_relay
from testlab.rtsp_smoke import HOST, PROJECT, start_server, stop_worker


TONES = {'gate': 500, 'hall': 750, 'porch': 1000, 'yard': 1250}


def bridge(stack, root):
    assert HOST == '127.0.0.1'
    binary = Path(os.environ['VEO_TEST_MEDIAMTX']).resolve(strict=True)
    pub, signal, media = port(), port(), port(socket.SOCK_DGRAM)
    assert pub != signal
    config = (PROJECT / 'deploy/mediamtx.yml').read_text()
    for original, temporary in [(18554, pub), (18889, signal), (8189, media)]:
        listener = f'{HOST}:{original}'
        assert config.count(listener) == 1
        config = config.replace(listener, f'{HOST}:{temporary}')
    cfg = root / 'grid.yml'
    cfg.write_text(config)
    gateway = subprocess.Popen([binary, cfg], cwd=root, start_new_session=True,
                               env={'MTX_WEBRTCADDITIONALHOSTS': HOST})
    stack.callback(stop_worker, gateway)
    for _ in range(100):
        assert gateway.poll() is None
        try:
            with socket.create_connection((HOST, pub), timeout=.25):
                break
        except OSError:
            time.sleep(.1)
    else:
        raise AssertionError('MediaMTX did not listen on loopback')
    start_relay(stack, media)
    stack.enter_context(patch.multiple(realtime, PUBLISH_PORT=pub, SIGNAL_PORT=signal))
    return pub


def lab(stack, *, backdrop=None, publishers=None):
    root = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix='veoveo-grid-')))
    storage = root / 'recordings'
    storage.mkdir()
    pub = bridge(stack, root)
    password = secrets.token_urlsafe(20)
    stack.enter_context(patch.dict(os.environ, VEO_WEBRTC='1', NVR_PASSWORD=password))
    stack.enter_context(patch.multiple(C, DATA_DIR=str(root), LIVE_DIR=str(root / 'live'),
        CACHE_DIR=str(root / 'cache'), KEY_PATH=str(root / 'key'), DB_PATH=str(root / 'test.db'),
        ALLOWED_ROOTS=[str(storage)], DEFAULTS={**C.DEFAULTS, 'root': str(storage)},
        SEGMENT_SECONDS=4, _local=threading.local()))
    stack.enter_context(patch.multiple(api, SESSIONS={}, WEB_DIR=str(PROJECT / 'web')))
    db = C.init_db()
    stack.callback(db.close)
    api.bootstrap_user()
    sources = []
    for number, (cid, tone) in enumerate(TONES.items()):
        url = f'rtsp://{HOST}:{pub}/veo_{number:024x}'
        video = ['-vf', 'pad=2688:1520:0:0']
        if backdrop is not None:
            # The AI lab adds a fixed public fixture and a moving region
            # which starts and stops without interrupting the camera feed.
            video = ['-protocol_whitelist', 'file', '-i', str(backdrop),
                     '-filter_complex_threads', '1', '-filter_complex',
                     '[0:v]pad=2688:1520:0:0[base];[2:v]scale=1520:1520[pic];'
                     '[base][pic]overlay=x=(main_w-overlay_w)/2:y=0,'
                     "drawbox=x=0:y=400:w=520:h=800:c=white:t=fill:"
                     "enable='between(t,14,24)*lt(mod(t,1),0.5)'[scene]",
                     '-map', '[scene]', '-map', '1:a']
        source = subprocess.Popen([C.FFMPEG, '-nostdin', '-v', 'error', '-re',
            '-f', 'lavfi', '-i', 'testsrc2=size=320x180:rate=20',
            '-f', 'lavfi', '-i', f'sine=frequency={tone}:sample_rate=48000',
            *video, '-threads', '2', '-c:v', 'libx264',
            '-preset', 'ultrafast', '-tune', 'zerolatency', '-pix_fmt', 'yuv420p',
            '-g', '40', '-c:a', 'aac', '-b:a', '64k', '-muxdelay', '0.01',
            '-rtsp_transport', 'tcp', '-f', 'rtsp', url], start_new_session=True)
        stack.callback(stop_worker, source)
        sources.append(source)
        if publishers is not None:
            publishers[cid] = source
        db.execute("INSERT INTO cameras(id,name,url_main,audio,video_codec,audio_codec,width,height,added_ms) "
                   "VALUES (?,?,?,1,'h264','aac',2688,1520,?)", (cid, cid.title(), url, C.now_ms()))
    time.sleep(1)
    assert all(source.poll() is None for source in sources)
    writers = [record.Recorder(row) for row in db.execute('SELECT * FROM cameras')]
    for writer in writers:
        writer.start()
        stack.callback(writer.stop)
    stack.callback(realtime.shutdown)
    for _ in range(200):
        if all(record.fresh_playlist(cid, 'picture') for cid in TONES):
            break
        time.sleep(.1)
    else:
        raise AssertionError('Recorder playlists are not ready')
    web = start_server(stack, api.ThreadingHTTPServer((HOST, 0), api.Handler))
    return f'http://{HOST}:{web}/', password, writers


class Signaling:
    """Observe timing and inject failures without replacing the media path."""
    def __init__(self):
        self.request = realtime.request
        self.offers = []
        self.fail_once = False
        self.failed = threading.Event()
        self.renewed = threading.Event()
        self.unavailable = False

    def __call__(self, cid, session, data):
        action = data.get('action')
        if action == 'offer':
            self.offers.append((cid, time.monotonic()))
        if cid == 'gate' and action == 'renew' and self.fail_once:
            self.fail_once = False
            self.failed.set()
            return 503, 'unavailable'
        if cid == 'gate' and self.unavailable and action in ('offer', 'renew'):
            return 503, 'unavailable'
        status, result = self.request(cid, session, data)
        if cid == 'gate' and action == 'renew' and status == 200 and self.failed.is_set():
            self.renewed.set()
        return status, result


def check_feeds(page, label, timeout):
    page.wait_for_function("""() => players.length===4 && players.every(p=>
        p.ready && p.delivery==='rtc' && p.quality==='main' && !p.video.paused &&
        p.video.videoWidth===2688 && p.video.videoHeight===1520 &&
        p.decodedFrames>10 && p.audioPackets>0 && p.audioCodec==='Opus' &&
        performance.now()-p.frameAt<1500)""", timeout=timeout)
    # Decode each distinct tone from its actual incoming track. No audio is
    # sent to the speakers, even when checking the selected tile's mute state.
    page.evaluate("""async tones=>{
        const ctx=window.testContext;
        await ctx.resume();
        window.meters=players.map(p=>{
            const input=ctx.createMediaStreamSource(p.video.srcObject);
            const meter=ctx.createAnalyser(), output=ctx.createGain();
            output.gain.value=0;
            meter.fftSize=4096;
            meter.smoothingTimeConstant=0;
            input.connect(meter).connect(output).connect(ctx.destination);
            const bins=new Float32Array(meter.frequencyBinCount);
            const first=p.frameAt;
            return {input,output,id:p.c.id,measure(){
                meter.getFloatFrequencyData(bins);
                const peak=Math.max(...bins);
                this.hz=Math.round(bins.indexOf(peak)*ctx.sampleRate/meter.fftSize);
                return !p.dead && p.frameAt>first+500 && peak>-50 && Math.abs(this.hz-tones[p.c.id])<20;
            }};
        });
    }""", TONES)
    try:
        page.wait_for_function('meters.every(m=>m.measure())', timeout=6000)
    finally:
        print(label, page.evaluate("""meters.map(m=>{
            m.input.disconnect();m.output.disconnect();return [m.id,m.hz];
        })"""), flush=True)


def exercise(page, signaling):
    page.wait_for_function("players.length===4 && players.every(p=>p.ready && p.delivery==='rtc')",
                           timeout=35000)
    initial = list(signaling.offers)
    assert len(initial) == 4 and {cid for cid, _ in initial} == TONES.keys(), initial
    first = initial[0][1]
    print('Initial offers (s)', [(cid, round(t-first, 2)) for cid, t in initial], flush=True)
    assert all(realtime._pool[cid].origin == 'tap' for cid in TONES)
    assert page.evaluate('players.every(p=>p.video.muted)')
    page.click('[data-do="sound:gate"]')
    check_feeds(page, 'Initial decoded tones (Hz)', 14000)
    # The fourth offer should not have to wait for a previous keyframe.
    # Allow scheduling slack on busy machines running four 1520p encoders.
    assert initial[-1][1]-first < 2, initial
    page.evaluate('window.original=new Map(players.map(p=>[p.c.id,p.video]))')
    signaling.fail_once = True
    assert signaling.failed.wait(10), 'No renewal received'
    assert signaling.renewed.wait(6), 'Transient renewal error was not retried'
    assert signaling.offers == initial
    assert page.evaluate('players.every(p=>p.video===original.get(p.c.id))')
    print('PASS transient renewal, all four players retained', flush=True)

    # End one real publisher. Keep the bridge unavailable for this feed until
    # HLS plays and a subsequent automatic offer fails as well.
    signaling.unavailable = True
    realtime.stop_camera('gate')
    page.wait_for_function("""() => players.some(p=>p.c.id==='gate' && p.ready &&
        p.delivery!=='rtc' && p.video.videoHeight===1520 && !p.video.muted)""", timeout=35000)
    engine = page.evaluate("""() => {
        const p=players.find(p=>p.c.id==='gate');
        window.fallback={video:p.video,frame:p.frameAt};
        return p.engine;
    }""")
    print('Full-resolution fallback', engine, flush=True)
    if os.getenv('VEOVEO_TEST_WEBKIT') == '1':
        assert engine == 'Native HLS'
    before = len(signaling.offers)
    deadline = time.monotonic()+35
    while len(signaling.offers) == before and time.monotonic()<deadline:
        page.wait_for_timeout(200)
    assert len(signaling.offers)>before, 'Healthy HLS playback never retried RTC'
    page.wait_for_function("""() => players.some(p=>p.c.id==='gate' && p.video===fallback.video &&
        !p.cancelProbe && !p.video.muted && p.frameAt>fallback.frame+500)""", timeout=5000)
    print('PASS failed WebRTC retry retained the playing 1520p HLS element and audio focus', flush=True)
    signaling.unavailable = False
    resumed = time.monotonic()
    check_feeds(page, 'Recovered decoded tones (Hz)', 60000)
    assert page.evaluate("""() => ui.sound==='gate' && players.every(p=>
        p.c.id==='gate' ? !p.video.muted : p.video.muted && original.get(p.c.id)===p.video)""")
    assert all(cid == 'gate' for cid, _ in signaling.offers[4:]), signaling.offers
    print('PASS automatic WebRTC return in %.1f s, audio focus and three peers retained' %
          (time.monotonic()-resumed), flush=True)


def simultaneous_outage(page):
    """Drop all four publishers, keeping the recorder inputs and the browser up."""
    page.wait_for_function("""() => players.length===4 && players.every(p=>
        p.ready && p.ice?.source==='tap' && p.audioPackets>0 && p.frameAt)""", timeout=24000)
    page.evaluate("""() => {
        window.beforeCut=new Map(players.map(p=>[p.c.id,p.video]));
        window.cutAt=performance.now();
        window.recovered={};
    }""")
    for cid in TONES:
        realtime.stop_camera(cid)
    page.wait_for_function("""() => {
        for(const p of players){
            const v=p.video;
            if(p.ready && p.delivery==='rtc' && v!==beforeCut.get(p.c.id) &&
                p.frameAt>cutAt && performance.now()-p.frameAt<500 &&
                v.videoHeight===1520 && v.videoWidth===2688 && !v.paused &&
                v.srcObject?.getAudioTracks().some(t=>t.readyState==='live'&&!t.muted))
                recovered[p.c.id]??=Math.round(performance.now()-cutAt);
        }
        return Object.keys(recovered).length===4;
    }""", timeout=20000)
    print('Four simultaneous losses to moving video + live audio track (ms)', page.evaluate('recovered'), flush=True)
    page.wait_for_function("""() => players.length===4 && players.every(p=>
        p.ready && p.delivery==='rtc' && p.ice?.source==='tap' && p.rtcRecoveryMs>0)""", timeout=30000)
    check_feeds(page, 'All four decoded tones after recovery (Hz)', 15000)
    assert page.evaluate("""() => ui.sound==='gate' && players.every(p=>
        p.video.muted===(p.c.id!=='gate') && p.ice.source==='tap')""")
    page.click('[data-do="more:gate"]')
    page.click('[data-do="diagnose:gate"]')
    page.click('#wallMetrics summary')
    page.wait_for_function("""() => {
        const rows=[...document.querySelectorAll('#liveReport .diagLine')];
        return rows.length===4 && rows.every(item=>/2688 × 1520/.test(item.textContent)
            && /Opus/.test(item.textContent) && /[1-9][0-9]* audio packets/.test(item.textContent));
    }""", timeout=10000)
    print('PASS simultaneous live diagnostics for all four cameras', flush=True)


def main():
    with ExitStack() as stack:
        url, password, writers = lab(stack)
        processes = [w.proc for w in writers]
        signaling = Signaling()
        stack.enter_context(patch.object(realtime, 'request', signaling))
        pw = stack.enter_context(sync_playwright())
        brave = os.getenv('VEO_TEST_BRAVE')
        if os.getenv('VEOVEO_TEST_WEBKIT') == '1':
            browser = pw.webkit.launch()
        elif brave:
            browser = pw.chromium.launch(executable_path=str(Path(brave).resolve(strict=True)),
                                         args=['--mute-audio'])
        else:
            browser = pw.chromium.launch(channel='chrome', args=['--mute-audio'])
        stack.callback(browser.close)
        print(browser.browser_type.name, browser.version, flush=True)
        page = browser.new_page(viewport={'width': 1440, 'height': 900})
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
        page.fill('input[name=password]', password)
        page.click('#login .primary')
        try:
            exercise(page, signaling)
            simultaneous_outage(page)
        except Exception:
            print('Players', page.evaluate("""players.map(p=>[p.c.id,p.delivery,p.ready,p.quality,
                p.video.videoHeight,p.video.muted,p.decodedFrames,p.audioPackets,p.audioCodec,
                rtcFailures.get(p.c.id)?.reason])"""), errors, flush=True)
            raise
        assert not errors, errors
        assert all(w.proc is proc and proc.poll() is None and w.verified
                   for w, proc in zip(writers, processes))
        print('PASS four independent 2688 × 1520 H.264 + Opus receivers, same recorders')


if __name__ == '__main__':
    main()
