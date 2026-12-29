"""Exercise the real UDP relay and measure generation-to-browser delay locally.

Set VEO_TEST_MEDIAMTX to a MediaMTX executable. Use VEOVEO_TEST_WEBKIT=1 for
WebKit or set VEO_TEST_BRAVE to the Brave executable for an isolated profile.
Use VEO_TEST_TAP=1 to require the recorder's live tap instead of a second
camera reader. VEO_STRESS=1 adds high-detail keyframes and a moving pattern.
Only temporary recordings, login credentials and loopback ports are used.
"""
from contextlib import ExitStack
import json
from pathlib import Path
import os
import secrets
import statistics
import socket
import subprocess
import tempfile
import threading
import time
from unittest.mock import patch

from playwright.sync_api import sync_playwright
from deploy import lan_proxy
from nvr import common as C, api, realtime, record
from testlab.rtsp_smoke import start_server, stop_worker, HOST, PROJECT


def port(kind=socket.SOCK_STREAM):
    with socket.socket(socket.AF_INET, kind) as sock:
        sock.bind((HOST, 0))
        return sock.getsockname()[1]


def clock(proc):
    # 16 columns of 40 pixels encode time in centiseconds modulo 65536.
    frame = 0
    start = time.monotonic()
    while proc.poll() is None:
        time.sleep(max(0, start+frame/20-time.monotonic()))
        tick = int(time.time()*100)
        line = b''.join(bytes([230 if tick >> i & 1 else 20])*40 for i in range(16))
        try:
            proc.stdin.write(line*360)
        except (BrokenPipeError, ValueError):
            break
        frame += 1


def source_video(stress):
    """Keep the top-left optical clock intact while varying the stream load."""
    if not stress:
        gop = os.getenv('VEO_TEST_GOP', '10')
        assert gop in ('10', '40')
        return ['-vf', 'pad=2688:1520:0:0', '-g', gop]
    # Seeded static luma texture creates large IDRs, while the moving
    # pattern generates a sustained load between them. A two-second GOP
    # makes damaged reference frames visible over multiple samples.
    return ['-f', 'lavfi', '-i', 'testsrc2=size=960x540:rate=20',
            '-filter_complex_threads', '2', '-filter_complex',
            '[0:v]pad=2688:1520:0:0,format=yuv420p,noise=c0s=12:c0f=u:c0_seed=86[base];'
            '[base][2:v]overlay=x=640:y=360:shortest=1[v]',
            '-map', '[v]', '-map', '1:a:0', '-g', '40', '-qp', '28']


def check_stress_recording(storage):
    # Check the stream actually recorded rather than the encoder settings.
    files = sorted(storage.rglob('*.mp4'))
    assert len(files) >= 2
    packets = json.loads(subprocess.check_output([
        C.FFPROBE, '-v', 'error', '-select_streams', 'v:0', '-show_entries',
        'packet=size,flags,dts_time', '-of', 'json', str(files[-1])], timeout=10))['packets']
    keys = [i for i, p in enumerate(packets) if 'K' in p['flags']]
    assert len(keys) >= 2 and keys[1]-keys[0] == 40, keys
    start, end = keys[:2]
    seconds = float(packets[end]['dts_time']) - float(packets[start]['dts_time'])
    assert abs(seconds-2) < .05, seconds
    mbps = sum(int(p['size']) for p in packets[start:end])*8/seconds/1e6
    key_bytes = int(packets[start]['size'])
    print(f'STRESS measured {mbps:.2f} Mb/s · {key_bytes} B keyframe · 20 fps · GOP 40', flush=True)
    assert 2 <= mbps <= 4 and key_bytes >= 130000, (mbps, key_bytes)


class _ToneSocket(socket.socket):
    """Drop only the negotiated tone packets on a single loopback test peer."""
    drop = None
    dropped = 0

    def sendto(self, data, dest):
        if (self.drop and (dest, data[1] & 127) == self.drop
                and len(data) >= 12 and data[0] >> 6 == 2 and not 192 <= data[1] <= 223):
            self.dropped += 1
            return len(data)
        return super().sendto(data, dest)


def start_relay(stack, media):
    # Docker normally maps host UDP 8189 to the relay's internal UDP 18189.
    # A single host namespace needs two distinct ephemeral loopback ports.
    stack.enter_context(patch.dict(os.environ, VEO_LAN_IP=HOST, VEO_LAN_CIDR='loopback'))
    stack.enter_context(patch.multiple(lan_proxy, LISTEN=(HOST, 0), MEDIA_PORT=media))
    if os.getenv('VEO_TEST_AUDIO_RECOVERY') == '1':
        with patch.object(socket, 'socket', _ToneSocket):
            relay = lan_proxy.Relay()
    else:
        relay = lan_proxy.Relay()
    stack.callback(relay.close)
    front = relay.front.getsockname()[1]
    assert front != media
    exchange = realtime._exchange

    def local_port(method, path, sdp=None):
        status, location, answer = exchange(method, path, sdp)
        if method == 'POST' and status == 201:
            candidate = f'{HOST} {media} typ host'.encode()
            assert candidate in answer
            answer = answer.replace(candidate, f'{HOST} {front} typ host'.encode())
        return status, location, answer

    stack.enter_context(patch.object(realtime, '_exchange', local_port))
    done = threading.Event()

    def pump():
        while not done.is_set():
            relay.step(.05)

    thread = threading.Thread(target=pump, daemon=True)
    thread.start()
    stack.callback(thread.join, 1)
    stack.callback(done.set)
    return relay


def check_tone(page, label, rtc=True):
    page.evaluate("""async rtc => {
        const video = players[0].video;
        if(!window.toneContext)window.toneContext=new AudioContext();
        const ctx=window.toneContext;
        ctx.resume();
        if(!window.meter||meter.video!==video||meter.rtc!==rtc){
            if(window.meter)meter.source.disconnect();
            const source=rtc ? ctx.createMediaStreamSource(video.srcObject) : ctx.createMediaElementSource(video);
            const analyser=ctx.createAnalyser(), gain=ctx.createGain();
            analyser.smoothingTimeConstant=0;
            analyser.fftSize=4096;
            gain.gain.value=0;
            source.connect(analyser).connect(gain).connect(ctx.destination);
            window.meter={source,analyser,gain,video,rtc};
        }
        const {analyser}=meter;
        const bins=new Float32Array(analyser.frequencyBinCount);
        meter.t0=video.currentTime;
        meter.measure=()=>{
            if(video!==players[0].video||video.paused||video.muted||!players[0].ready||
               video.videoHeight!==1520||video.videoWidth!==2688||video.currentTime<=meter.t0+.25)return false;
            analyser.getFloatFrequencyData(bins);
            const db=Math.max(...bins),hz=bins.indexOf(db)*ctx.sampleRate/analyser.fftSize;
            meter.latest={hz,db,delivery:players[0].delivery,width:video.videoWidth,height:video.videoHeight};
            return db>-50&&Math.abs(hz-1000)<20;
        };
    }""",rtc)
    try:
        page.wait_for_function('meter.measure()',timeout=6000)
    except Exception:
        print('Failed tone',label,page.evaluate('[meter.latest,toneContext.state,players[0]?.delivery]'),flush=True)
        raise
    print('TONE',label,page.evaluate('meter.latest'),flush=True)
    if rtc:
        codec, latest = page.evaluate("""async ()=>{
            const peer=tonePeer;
            const stats=await peer.getStats();
            const inbound=[...stats.values()].find(item=>item.type==='inbound-rtp'&&item.kind==='audio');
            if(!inbound || peer!==tonePeer || meter.video!==players[0].video)
                throw Error('Missing or changed audio receiver during tone check');
            return [stats.get(inbound.codecId).mimeType.toLowerCase(), peer===latestPeer];
        }""")
        print('Received',codec,'on newest peer' if latest else 'on retained peer',flush=True)
        assert codec=='audio/opus'


def check_webkit_hls(page):
    # Headless WebKit returns silence for MediaElementAudioSourceNode with MSE.
    # Check playback and decode the actual AAC bytes passed to its SourceBuffer.
    page.wait_for_function("""() => {
        const p=players[0], v=p.video;
        return p.ready && !v.muted && !v.paused && v.videoWidth===2688 && v.videoHeight===1520 &&
            v.audioTracks?.[0]?.enabled && v.currentTime>0.5 && p.audioEnd>v.currentTime &&
            performance.now()-p.audioAt<4000 && aacPieces.length>=3;
    }""", timeout=10000)
    hz, peak = page.evaluate("""async () => {
        const data=await new Blob(aacPieces).arrayBuffer();
        const track=await toneContext.decodeAudioData(data);
        const samples=track.getChannelData(0);
        let crossings=0;
        for(let i=1;i<samples.length;i++)if(samples[i-1]<=0&&samples[i]>0)crossings++;
        return [crossings/track.duration, Math.max(...samples.slice(0,32768))];
    }""")
    assert abs(hz-1000)<40 and peak>.01, (hz, peak)
    print(f'WebKit · Decoded HLS recovery audio from the AAC buffer at {hz:.1f} Hz')


def main():
    assert HOST == '127.0.0.1'
    tap = os.getenv('VEO_TEST_TAP') == '1'
    stress = os.getenv('VEO_STRESS') == '1'
    reuse = os.getenv('VEO_TEST_REUSE_PREVIEW') == '1'
    assert not (tap and reuse), 'Choose live tap or completed preview recovery, not both'
    binary = Path(os.environ['VEO_TEST_MEDIAMTX']).resolve(strict=True)
    with ExitStack() as stack:
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        storage = root / 'recordings'
        storage.mkdir()
        pub, signal, media = port(), port(), port(socket.SOCK_DGRAM)
        assert pub != signal
        conf = (PROJECT/'deploy/mediamtx.yml').read_text()
        for original, temporary in [(18554, pub), (18889, signal), (8189, media)]:
            listener = f'{HOST}:{original}'
            assert conf.count(listener) == 1
            conf = conf.replace(listener, f'{HOST}:{temporary}')
        cfg = root/'lab.yml'
        cfg.write_text(conf)
        gateway = subprocess.Popen([binary, cfg], cwd=root, start_new_session=True,
                                   env={'MTX_WEBRTCADDITIONALHOSTS': HOST})
        stack.callback(stop_worker, gateway)
        for attempt in range(100):
            assert gateway.poll() is None, gateway.returncode
            try:
                with socket.create_connection((HOST,pub),timeout=.25):
                    break
            except OSError:
                time.sleep(.1)
        else:
            raise RuntimeError('RTSP loopback listener did not start')
        relay = start_relay(stack, media)
        url = f'rtsp://127.0.0.1:{pub}/veo_'+'a'*24
        source = subprocess.Popen([C.FFMPEG,'-nostdin','-v','error','-f','rawvideo','-pixel_format','gray',
            '-video_size','640x360','-framerate','20','-i','pipe:0','-f','lavfi','-i','sine=frequency=1000:sample_rate=48000',
            *source_video(stress),'-threads','2','-c:v','libx264','-preset','ultrafast','-tune','zerolatency','-pix_fmt','yuv420p',
            '-c:a','aac','-b:a','64k','-muxdelay','0.01','-rtsp_transport','tcp','-f','rtsp',url],
            stdin=subprocess.PIPE,start_new_session=True)
        stack.callback(stop_worker,source)
        threading.Thread(target=clock,args=(source,),daemon=True).start()
        password = secrets.token_urlsafe(20)
        stack.enter_context(patch.dict(os.environ, VEO_WEBRTC='1', NVR_PASSWORD=password))
        stack.enter_context(patch.multiple(realtime,PUBLISH_PORT=pub,SIGNAL_PORT=signal))
        stack.enter_context(patch.multiple(C,DATA_DIR=str(root),LIVE_DIR=str(root/'live'),
            CACHE_DIR=str(root/'cache'),KEY_PATH=str(root/'key'),DB_PATH=str(root/'test.db'),
            ALLOWED_ROOTS=[str(storage)],DEFAULTS={**C.DEFAULTS,'root':str(storage)},SEGMENT_SECONDS=4,
            _local=threading.local()))
        stack.enter_context(patch.multiple(api,SESSIONS={}, WEB_DIR=str(PROJECT/'web')))
        db=C.init_db()
        stack.callback(db.close)
        api.bootstrap_user()
        db.execute("INSERT INTO cameras(id,name,url_main,audio,video_codec,audio_codec,width,height,added_ms) "
                   "VALUES ('gate','Gate',?,1,'h264','aac',2688,1520,?)",(url,C.now_ms()))
        time.sleep(1)
        assert source.poll() is None
        writer = record.Recorder(db.execute('SELECT * FROM cameras').fetchone())
        writer.start()
        stack.callback(writer.stop)
        stack.callback(realtime.shutdown)
        if tap:
            # Fail on any attempt to open a second RTSP reader, even if
            # the player would recover through a different route.
            direct = stack.enter_context(patch.object(realtime, '_command',
                side_effect=AssertionError('Unexpected second camera connection')))
        else:
            stack.enter_context(patch.object(realtime, '_tap_input', lambda cid: None))
        if reuse or tap:
            for _ in range(120):
                if record.fresh_playlist('gate','picture'):
                    break
                time.sleep(.1)
            assert record.fresh_playlist('gate','picture')
        if reuse:
            # Only the second reader receives this unavailable local path.
            # The recorder keeps its real stream and FFmpeg process.
            command = realtime._command
            def deny_second_reader(row, path):
                cmd = command(row, path)
                cmd[cmd.index('-i')+1] = url.replace('a'*24, 'b'*24)
                return cmd
            stack.enter_context(patch.object(realtime, '_command', deny_second_reader))
        web = start_server(stack,api.ThreadingHTTPServer((HOST,0),api.Handler))
        pw = stack.enter_context(sync_playwright())
        wk=os.getenv('VEOVEO_TEST_WEBKIT')=='1'
        native=wk and os.getenv('VEOVEO_TEST_NATIVE_HLS')=='1'
        brave=os.getenv('VEO_TEST_BRAVE')
        if brave:
            assert not wk
            browser=pw.chromium.launch(executable_path=str(Path(brave).resolve(strict=True)),
                                       args=['--mute-audio'])
            print('Brave · disposable browser profile',flush=True)
        else:
            browser=pw.webkit.launch() if wk else pw.chromium.launch(channel='chrome',args=['--mute-audio'])
        stack.callback(browser.close)
        page = browser.new_page()
        if wk:
            if not native:
                # Exercise the MSE recovery path independently of native HLS.
                page.add_init_script("""const supports=HTMLMediaElement.prototype.canPlayType;
                    HTMLMediaElement.prototype.canPlayType=function(type){
                      return type.includes('mpegurl')?'':supports.call(this,type);
                    };""")
            # Silence this isolated page, preserving the system volume and
            # the player's mute flag. The RTC analyser reads the stream itself.
            page.add_init_script("""const playMedia=HTMLMediaElement.prototype.play;
                HTMLMediaElement.prototype.play=function(...args){
                    this.volume=0;
                    return playMedia.apply(this,args);
                };
                window.aacPieces=[];
                const mse=window.MediaSource||window.ManagedMediaSource;
                const add=mse.prototype.addSourceBuffer;
                mse.prototype.addSourceBuffer=function(type){
                    const buffer=add.call(this,type);
                    if(type.startsWith('audio/')){
                        const append=buffer.appendBuffer;
                        buffer.appendBuffer=function(data){
                            const copy=new Uint8Array(data).slice();
                            append.call(this,data);
                            aacPieces.push(copy);
                        };
                    }
                    return buffer;
                };""")
        # A reconnect probe can fail while the original player keeps its audio.
        # Check the receiver that owns the audible track, even during a probe.
        page.add_init_script("""(() => {
            const owners=new WeakMap();
            window.RTCPeerConnection = class extends RTCPeerConnection {
                constructor(...args){
                    super(...args);
                    window.latestPeer=this;
                    this.addEventListener('track',({track})=>owners.set(track,this));
                }
            };
            Object.defineProperty(window,'tonePeer',{get(){
                return owners.get(players[0]?.video.srcObject?.getAudioTracks()[0]);
            }});
        })();""")
        errors=[]
        page.on('pageerror',lambda e:errors.append(str(e)))
        page.on('response',lambda r:print('signaling',r.status,flush=True) if '/webrtc' in r.url else None)
        page.goto(f'http://{HOST}:{web}/')
        page.fill('input[name=password]', password)
        page.click('#login .primary')
        try:
            page.wait_for_function("players[0]?.ready && players[0].delivery==='rtc'",timeout=12500)
        except Exception:
            print('player', page.evaluate('[typeof RTCPeerConnection,players[0]?.engine,players[0]?.delivery,liveFailures.get("gate")]'),errors)
            raise
        origin = 'tap' if tap else 'recorder' if reuse else 'camera'
        assert realtime._pool['gate'].origin == origin
        assert page.evaluate('players[0].ice.source') == origin
        if tap:
            direct.assert_not_called()
        page.click('[data-do="sound:gate"]')
        check_tone(page,'before enlarge')
        page.evaluate('window.originalToneVideo=players[0].video')
        page.click('[data-do="enlarge:gate"]')
        check_tone(page,'enlarged')
        assert page.evaluate('originalToneVideo===players[0].video')
        page.wait_for_timeout(1200)
        delays, distinct=page.evaluate("""async()=>{
          const v=players[0].video, canvas=document.createElement('canvas');
          canvas.width=640;canvas.height=360;
          const g=canvas.getContext('2d',{willReadFrequently:true}), samples=[],ticks=new Set();
          for(let j=0;j<40;j++){
            await new Promise(resolve=>setTimeout(resolve,100));
            g.drawImage(v,0,0);
            const data=g.getImageData(0,150,640,1).data;
            let tick=0;
            for(let i=0;i<16;i++)if(data[(i*40+20)*4]>128)tick|=1<<i;
            ticks.add(tick);
            samples.push((Math.floor(Date.now()/10)-tick+65536)%65536*10);
          }
          return [samples,ticks.size];
        }""")
        print('Generation to display, ms',origin, len(delays),'samples · median',statistics.median(delays),
              'p95',sorted(delays)[37], 'max', max(delays), 'distinct frames', distinct, flush=True)
        if stress:
            print('STRESS inbound video', page.evaluate("""async()=>{
                const stats=await tonePeer.getStats();
                const video=[...stats.values()].find(x=>x.type==='inbound-rtp'&&x.kind==='video');
                const {packetsLost,packetsReceived,keyFramesDecoded,framesDecoded,nackCount,pliCount}=video;
                return {packetsLost,packetsReceived,keyFramesDecoded,framesDecoded,nackCount,pliCount};
            }"""), flush=True)
            assert distinct >= 35, distinct
        if reuse:
            # Completed TS fragments add delay. Keep the direct test's budget separate.
            assert realtime._pool['gate'].origin == 'recorder'
            assert max(delays) < 8500
        else:
            assert statistics.median(delays)<1000 and sorted(delays)[37]<1000
            if stress:
                assert max(delays)<1000, delays
        assert page.evaluate("""()=>{const p=players[0];return p.ready&&!!enlarged&&!p.video.muted&&
          p.video.srcObject.getAudioTracks().some(t=>!t.muted&&t.readyState==='live')&&p.video.videoHeight===1520}""")
        page.click('[data-do="exitZoom"]')
        assert page.evaluate('!players[0].video.muted')
        check_tone(page,'after restore')
        assert page.evaluate('originalToneVideo===players[0].video')
        # Exercise the frame watchdog twice. A short test can miss WebKit
        # switching to HLS ten seconds after its first RTC frame.
        for _ in range(12):
            page.wait_for_timeout(1200)
            assert page.evaluate("""()=>{const p=players[0];
              return p.video===originalToneVideo && p.ready && !p.video.muted &&
                p.delivery==='rtc' && performance.now()-p.frameAt<1500}""")
        check_tone(page,'sustained playback')
        if stress:
            check_stress_recording(storage)
        assert relay.peers
        print('PASS relay active',len(relay.peers))
        page.wait_for_function('players[0].videoPackets>0 && players[0].audioPackets>0',timeout=10000)
        page.click('[data-do="more:gate"]')
        page.click('[data-do="diagnose:gate"]')
        assert page.locator('#retryRTC').is_hidden()
        assert '2688 × 1520' in page.inner_text('#diagnostics')
        assert 'Enabled · Opus' in page.inner_text('#diagnostics')
        assert 'dBFS' in page.inner_text('#diagnostics')
        page.click('[data-do="close"]')
        pid=writer.proc.pid
        page.wait_for_function("players[0].c.live.picture",timeout=18000)
        if tap and os.getenv('VEO_TEST_AUDIO_RECOVERY') == '1':
            from testlab.browser_relay_recovery import check_audio_recovery
            check_audio_recovery(page, relay)
            assert writer.proc.pid == pid
            direct.assert_not_called()
            check_tone(page, 'after an audio-only interruption')
            assert not errors, errors
            return
        if tap and os.getenv('VEO_TEST_BUFFER_RECOVERY') == '1':
            from testlab.browser_relay_recovery import check_buffer_recovery
            check_buffer_recovery(page)
            assert writer.proc.pid == pid
            direct.assert_not_called()
            check_tone(page,'after reducing the playback buffer')
            assert not errors, errors
            return
        if not reuse and os.getenv('VEO_TEST_FROZEN_PEER') == '1':
            from testlab.browser_relay_recovery import check_frozen_peer
            check_frozen_peer(page, writer, check_tone, origin)
            if tap:
                direct.assert_not_called()
            assert not errors, errors
            return
        if not reuse:
            # Stop the first publisher after sustained playback. The same
            # camera must recover over WebRTC without a new user gesture.
            assert page.evaluate('players[0].ice.source') == origin
            # Simulate the tap itself going away, not just retirement of
            # its publisher. Otherwise a healthy tap can rejoin directly.
            with patch.object(realtime, '_tap_input', lambda cid: None):
                realtime.stop_camera('gate')
                page.wait_for_function("""() => {
                    const p = players[0];
                    return p.ready && p.delivery==='rtc' && p.ice?.source==='recorder' &&
                        p.video.videoHeight===1520 && !p.video.muted && p.audioPackets>0;
                }""", timeout=28000)
                check_tone(page,'automatic RTC from recorder')
            assert writer.proc.pid == pid
            print(f'PASS {origin} WebRTC → recorder WebRTC at 1520p with audio', flush=True)
        # Only a failure of the recorder peer should now switch to HLS.
        realtime.stop_camera('gate')
        page.wait_for_function("players[0].ready && players[0].delivery==='picture'",timeout=22500)
        assert page.evaluate("players[0].video.videoHeight===1520 && !players[0].video.muted")
        if native:
            page.wait_for_function("""() => {
                const p=players[0],v=p.video;
                return p.engine==='Native HLS' && v.audioTracks?.[0]?.enabled &&
                    !v.paused && !v.muted && v.currentTime>1 && performance.now()-p.frameAt<1000;
            }""",timeout=10000)
            print('PASS native HLS fallback with enabled audio track')
        elif wk:
            check_webkit_hls(page)
        else:
            check_tone(page,'HLS recovery',rtc=False)
        page.click('[data-do="more:gate"]')
        page.click('[data-do="diagnose:gate"]')
        assert 'WebRTC' in page.inner_text('#diagnostics')
        page.click('#retryRecorderRTC' if reuse else '#retryRTC')
        page.wait_for_function("players[0]?.ready && players[0].delivery==='rtc'",timeout=14000)
        check_tone(page,'manual RTC retry')
        if tap:
            direct.assert_not_called()
            assert page.evaluate('players[0].ice.source') == 'tap'
            assert realtime._pool['gate'].origin == 'tap'
            print('PASS live tap, no second camera reader, recorder recovery and retry',flush=True)
            page.evaluate("window.beforeRetry=players[0].video;rtcBackoff.set('gate',performance.now()+120000)")
            previous = C.setting('reconnect_gate')
            page.click('[data-do="more:gate"]')
            page.click('[data-do="retryLive:gate"]')
            page.wait_for_function("""() => players[0]?.video!==beforeRetry &&
                players[0].ready && players[0].ice?.source==='tap'""", timeout=14000)
            check_tone(page, 'reconnect viewer')
            assert previous == C.setting('reconnect_gate')
            direct.assert_not_called()
        assert pid==writer.proc.pid and len(list(storage.rglob('*.mp4')))>=2
        assert not errors,errors
        print('PASS WebRTC H.264 + Opus, audio focus, HLS recovery, recording unchanged')


if __name__=='__main__':
    main()
