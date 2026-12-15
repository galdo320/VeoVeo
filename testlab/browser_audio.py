"""Check audio focus and measure a decoded AAC tone without sending it to speakers."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess
import time
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

WEB = Path(__file__).resolve().parents[1] / 'web'


def check_maximum(page, touch):
    page.wait_for_function("""() => {
        const p=players[0];
        return p?.ready && p.delivery==='picture' && p.video.muted && p.video.videoHeight===1520;
    }""", timeout=15000)
    # Analyse the same element the user controls. The analyser precedes the
    # zero-gain output so the test can verify actual decoded samples silently.
    page.evaluate("""() => {
        const p=players[0], v=p.video;
        const context=new AudioContext(), source=context.createMediaElementSource(v);
        const analyser=context.createAnalyser(), silence=context.createGain();
        analyser.smoothingTimeConstant=0;
        silence.gain.value=0;
        source.connect(analyser).connect(silence).connect(context.destination);
        document.addEventListener('click',()=>context.resume(), {capture:true,once:true});
        const pixels=document.createElement('canvas').getContext('2d');
        const bins=new Float32Array(analyser.frequencyBinCount);
        window.probe={p,v,context,source,analyser,silence,
            tone:()=>{
                analyser.getFloatFrequencyData(bins);
                const peak=Math.max(...bins);
                const hz=bins.indexOf(peak)*context.sampleRate/analyser.fftSize;
                probe.lastTone={hz,peak};
                return peak>-50 && Math.abs(hz-1000)<40;
            },
            frame:()=>{
                pixels.drawImage(v,0,0,320,180,0,0,32,18);
                return pixels.getImageData(0,0,32,18).data.join(',');
            }};
    }""")
    control=page.locator('[data-do="sound:left"]')
    assert control.get_attribute('aria-pressed')=='false'
    for muted in (False, True, False, True):
        page.evaluate("""() => {
            probe.start=probe.v.currentTime;
            probe.frameAtStart=probe.frame();
        }""")
        control.tap() if touch else control.click()
        page.wait_for_function("""muted=>{
            const {p,v}=probe;
            if (p!==players[0] || v!==p.video || p.error || p.dead || p.delivery!=='picture')
                throw Error('Toggling sound replaced or interrupted the MPEG-TS player');
            return p.ready && !v.paused && v.muted===muted && v.videoHeight===1520 &&
                v.videoWidth===2688 && v.currentTime>probe.start+0.65 &&
                probe.frame()!==probe.frameAtStart && (muted ||
                    (window.aacPieces ? v.audioTracks[0]?.enabled : probe.tone()));
        }""", arg=muted)
        assert control.get_attribute('aria-pressed')==str(not muted).lower()
        assert page.evaluate("""() => {
            const p=players[0];
            return p.audioAt>0 && p.audioEnd>p.video.currentTime;
        }""")
    if touch:
        # Headless WebKit's MediaElementAudioSourceNode yielded only silence
        # with MSE. Decode the bytes actually accepted by its SourceBuffer.
        hz,peak=page.evaluate("""async () => {
            const data=await new Blob(window.aacPieces).arrayBuffer();
            const track=await probe.context.decodeAudioData(data);
            const samples=track.getChannelData(0);
            let crossings=0;
            for(let i=1;i<samples.length;i++) if(samples[i-1]<=0&&samples[i]>0)crossings++;
            return [crossings/track.duration,Math.max(...samples.slice(0,32768))];
        }""")
        assert abs(hz-1000)<40 and peak>.01,(hz,peak)
        print(f'WebKit · Decoded appended audio at {hz:.1f} Hz')
    else:
        print('Chrome · Live analyser',page.evaluate('probe.lastTone'))
    print('PASS · MPEG-TS player retained AAC and 1520p frames through four toggles',flush=True)


def main():
    touch=os.getenv('VEOVEO_TEST_WEBKIT')=='1'
    with TemporaryDirectory() as folder, sync_playwright() as pw:
        root=Path(folder)
        subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-f','lavfi','-i',
                        'testsrc2=size=640x360:rate=15','-f','lavfi','-i','anullsrc=r=44100:cl=mono',
                        '-t','18','-c:v','libx264','-preset','ultrafast','-g','30','-c:a','aac',
                        '-hls_segment_type','fmp4','-hls_time','2','-hls_list_size','0',
                        str(root/'index.m3u8')],check=True)
        picture=root/'picture'
        picture.mkdir()
        subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-f','lavfi','-i',
                        'testsrc2=size=320x180:rate=20,pad=2688:1520:0:0:color=gray',
                        '-f','lavfi','-i','sine=frequency=1000:sample_rate=48000',
                        '-t','18','-c:v','libx264','-threads','2','-preset','ultrafast','-g','40',
                        '-c:a','aac','-profile:a','aac_low','-b:a','64k','-hls_time','2','-hls_list_size','0',
                        str(picture/'index.m3u8')],check=True)
        browser=pw.webkit.launch() if touch else pw.chromium.launch(channel='chrome')
        page=browser.new_page(is_mobile=touch,has_touch=touch,
                              viewport={'width':390,'height':844} if touch else {'width':1280,'height':840})
        page.set_default_timeout(8000)
        errors=[]
        broken_requests=[]
        page.on('pageerror',lambda e:errors.append(str(e)))
        cams=[dict(id=name,name=name,status='online',recording=True,live=dict(main=True,sub=False,snapshot=False),
                   motion=dict(zones=[]),audio=True,audio_codec='aac',width=640,height=360) for name in ('left','right')]

        def handle(route):
            url=urlsplit(route.request.url)
            if url.scheme=='blob' and url.path.startswith('http://audio.invalid/'):
                return route.continue_()
            assert url.netloc=='audio.invalid'
            if url.path=='/api/state':
                return route.fulfill(json=dict(now=int(time.time()*1000),cameras=cams,version='0.6.3',
                    health=dict(ok=True,system={}),storage=dict(available=False),
                    settings=dict(timezone='America/Puerto_Rico',segment_seconds=60)))
            if url.path=='/api/timeline':
                return route.fulfill(json=dict(segments=[],events=[]))
            if url.path=='/api/events':
                return route.fulfill(json=[])
            if url.path.startswith('/live/'):
                if '/picture/' in url.path:
                    return route.fulfill(path=picture/Path(url.path).name,
                        content_type='application/vnd.apple.mpegurl' if url.path.endswith('.m3u8') else 'video/mp2t')
                if len(cams)==1:
                    broken_requests.append(url.path)
                    return route.fulfill(status=503)
                return route.fulfill(path=root/Path(url.path).name,
                    content_type='application/vnd.apple.mpegurl' if url.path.endswith('.m3u8') else 'video/mp4')
            return route.fulfill(path=WEB/(url.path.lstrip('/') or 'index.html'))

        page.route('**/*',handle)
        page.goto('http://audio.invalid/')
        page.wait_for_function('players.length===2 && players.every(p=>p.ready && p.video.currentTime>0.1)')
        for name,muted in [('left',[False,True]),('right',[True,False]),('right',[True,True])]:
            button=page.locator(f'[data-do="sound:{name}"]')
            if touch and not button.is_visible():
                page.set_viewport_size({'width':844,'height':390})
            button.tap() if touch else button.click()
            page.wait_for_function('expected=>players.every((p,i)=>p.video.muted===expected[i]&&!p.video.paused)',
                                   arg=muted)
        print('PASS · Two HLS streams with silent AAC, mute, unmute and switch audio focus ·',
              'WebKit' if touch else 'Chrome')
        cams.pop()
        cams[0].update(width=2688, height=1520, video_codec='h264')
        cams[0]['live']['picture']=True
        if touch:
            page.add_init_script("""{
                window.aacPieces=[];
                const MSE=window.MediaSource||window.ManagedMediaSource;
                const add=MSE.prototype.addSourceBuffer;
                MSE.prototype.addSourceBuffer=function(type){
                    const sb=add.call(this,type);
                    if(type.startsWith('audio/')){
                        const append=sb.appendBuffer;
                        sb.appendBuffer=function(data){
                            const copy=new Uint8Array(data).slice();
                            append.call(this,data);
                            aacPieces.push(copy);
                        };
                    }
                    return sb;
                };
            }""")
        page.reload()
        try:
            check_maximum(page,touch)
        except Exception:
            print('Playback diagnostics', page.evaluate("""() => {
                const p=players[0], v=p.video, a=window.probe;
                return {engine:p.engine, audioAt:p.audioAt, audioTracks:v.audioTracks?.length,
                    paused:v.paused, time:v.currentTime, muted:v.muted, context:a?.context.state,
                    tone:a?.lastTone, pixelsChanged:a?.frame()!==a?.frameAtStart};
            }"""), flush=True)
            raise
        assert not broken_requests,broken_requests
        assert not errors,errors
        browser.close()


if __name__=='__main__':
    main()
