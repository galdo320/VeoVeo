"""Local HLS and MP4 audio across seeks. Routes synthetic output through zero gain."""
from contextlib import ExitStack
from http.server import ThreadingHTTPServer
import os
from pathlib import Path
import secrets
import shutil
import subprocess
from tempfile import TemporaryDirectory
import threading
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from testlab.rtsp_smoke import api, C, HOST, PROJECT, start_server


def lab(stack):
    root = Path(stack.enter_context(TemporaryDirectory()))
    storage = root/'recordings'
    storage.mkdir()
    stack.enter_context(patch.multiple(C, DATA_DIR=str(root), LIVE_DIR=str(root/'live'),
        CACHE_DIR=str(root/'cache'), KEY_PATH=str(root/'key'), DB_PATH=str(root/'test.db'),
        ALLOWED_ROOTS=[str(storage)], DEFAULTS={**C.DEFAULTS, 'root': str(storage)},
        SEGMENT_SECONDS=60, _local=threading.local()))
    stack.enter_context(patch.multiple(api, SESSIONS={}, WEB_DIR=str(PROJECT/'web'),
                                       fresh_output=os.path.isfile))
    db = C.init_db()
    stack.callback(db.close)
    password = secrets.token_urlsafe(18)
    with patch.dict(os.environ, NVR_PASSWORD=password):
        api.bootstrap_user()
    stamp = C.now_ms()
    for name, tone in [('left', 1000), ('right', 440)]:
        source = storage/(name+'.mp4')
        subprocess.run([C.FFMPEG, '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                        'testsrc2=size=320x180:rate=10', '-f', 'lavfi', '-i',
                        f'sine=frequency={tone}:sample_rate=48000', '-t', '60',
                        '-c:v', 'libx264', '-preset', 'ultrafast', '-threads', '2', '-bf', '0',
                        '-g', '10', '-c:a', 'aac', '-b:a', '64k', str(source)], check=True)
        picture = Path(C.live_dir(name,'picture'))
        picture.mkdir(parents=True)
        subprocess.run([C.FFMPEG, '-nostdin', '-v', 'error', '-i', str(source), '-c', 'copy',
                        '-hls_time', '2', '-hls_list_size', '0', '-hls_segment_filename',
                        str(picture/'s%d.ts'), str(picture/'index.m3u8')], check=True)
        db.execute("INSERT INTO cameras(id,name,url_main,audio,video_codec,audio_codec,width,height,added_ms) "
                   "VALUES (?,?,?,1,'h264','aac',320,180,?)", (name,name,str(source),stamp))
        folder = storage/name/'2025-01-02'/'12'
        folder.mkdir(parents=True)
        for i in range(2,12):
            part = folder/f'{i:04d}.mp4'
            shutil.copyfile(source,part)
            db.execute('INSERT INTO segments(cam,path,start_ms,dur_ms,size) VALUES(?,?,?,?,?)',
                       (name,str(part),stamp-i*60000,60000,part.stat().st_size))
    port = start_server(stack, ThreadingHTTPServer((HOST,0),api.Handler))
    return f'http://{HOST}:{port}/', password


# Inspect the real media element selected by the UI. Capture each new player
# before it can emit a sound, without changing the machine's output settings.
PROBE = """
  // Only the test page intercepts the final output. Measuring the live
  // signal before the zero-gain sink catches a silent or wrong microphone.
  const original=AudioNode.prototype.connect;
  const meters=new WeakMap();
  AudioNode.prototype.connect=function(to,...args){
    if(to!==this.context.destination)return original.call(this,to,...args);
    if(!meters.has(this.context)){
      const g=this.context.createGain();
      const meter=this.context.createAnalyser();
      meter.fftSize=2048;
      meter.smoothingTimeConstant=0;
      g.gain.value=0;
      original.call(meter,g);
      original.call(g,to);
      meters.set(this.context,meter);
    }
    return original.call(this,meters.get(this.context),...args);
  };
  window.playedTone=ctx=>{
    const meter=meters.get(ctx);
    if(!meter)return -1;
    const x=new Float32Array(meter.frequencyBinCount);
    meter.getFloatFrequencyData(x);
    let best=0;
    for(let i=1;i<x.length;i++)if(x[i]>x[best])best=i;
    return x[best]>-70?Math.round(best*ctx.sampleRate/meter.fftSize):0;
  };
  const context = new AudioContext();
  const sink=context.createGain();
  sink.gain.value=0;
  sink.connect(context.destination);
  document.addEventListener('click',()=>context.resume(),true);
  // Headless WebKit can return silence from MediaElementAudioSourceNode for
  // MSE. Decode only the AAC appended to this particular player's buffer.
  const sources=new Map(), aac=new WeakMap();
  const makeURL=URL.createObjectURL;
  URL.createObjectURL=function(media){
    const url=makeURL.call(this,media);
    if(media?.addSourceBuffer)sources.set(url,media);
    return url;
  };
  const MSE=window.MediaSource||window.ManagedMediaSource;
  const add=MSE.prototype.addSourceBuffer;
  MSE.prototype.addSourceBuffer=function(type){
    const sb=add.call(this,type);
    if(type.startsWith('audio/')){
      const parts=[], append=sb.appendBuffer;
      aac.set(this,parts);
      sb.appendBuffer=function(data){
        const part=new Uint8Array(data).slice();
        append.call(this,data);
        parts.push(part);
      };
    }
    return sb;
  };
  window.decodedHz=async p=>{
    const v=p.video;
    const media=v.srcObject||sources.get(v.currentSrc)||sources.get(v.src);
    const bytes=p.base===null ? await new Blob(aac.get(media)).arrayBuffer()
                              : await (await fetch(v.currentSrc)).arrayBuffer();
    const track=await context.decodeAudioData(bytes);
    const samples=track.getChannelData(0);
    let crossings=0;
    for(let i=1;i<samples.length;i++)if(samples[i-1]<=0&&samples[i]>0)crossings++;
    return Math.max(...samples.slice(0,32768))>.01 ? Math.round(crossings/track.duration) : 0;
  };
  const monitor=v=>{
    if(v instanceof HTMLMediaElement){
      const source=context.createMediaElementSource(v);
      const analyser=context.createAnalyser();
      analyser.smoothingTimeConstant=0;
      source.connect(analyser).connect(sink);
      const bins=new Float32Array(analyser.frequencyBinCount);
      v.tone=()=>{
        analyser.getFloatFrequencyData(bins);
        const peak=Math.max(...bins);
        return peak>-55 ? Math.round(bins.indexOf(peak)*context.sampleRate/analyser.fftSize) : 0;
      };
    }
    return v;
  };
  const create=document.createElement;
  document.createElement=function(...args){return monitor(create.apply(this,args));};
  const make=window.Audio;
  window.Audio=function(...args){return monitor(new make(...args));};
  window.speakerTone=p=>p.reviewSpeaker?.ctx?playedTone(p.reviewSpeaker.ctx):
      (p.reviewSpeaker?.audio??p.video).tone();
"""


def exercise(browser, url, password, touch):
    page = browser.new_page(viewport={'width': 844, 'height': 390} if touch else
                            {'width': 1280, 'height': 850}, is_mobile=touch,has_touch=touch)
    errors=[]
    page.on('pageerror',lambda e:errors.append(str(e)))
    page.add_init_script('(()=>{'+PROBE+'})()')
    page.set_default_timeout(12000)
    page.goto(url)
    page.fill('input[name=password]',password)
    page.click('#login .primary')

    def act(name):
        control = page.locator(f'[data-do="{name}"]:visible').first
        control.tap() if touch else control.click()

    def check(step, live=False, sound=True):
        page.wait_for_function("""([live,sound,touch])=>players.length===2&&
          ui.sound===(sound?'left':'')&&players.every(p=>{
            const v=p.video, on=sound&&p.c.id==='left';
            const batch=touch&&!live&&ui.speed>=2;
            if(!p.ready||p.error||p.dead||(p.base===null)!==live||v.videoHeight!==180||v.currentTime<.35||
              (batch?(!v.paused||!p.scanCanvas?.isConnected||p.scannedAt!==ui.seek):
                     (v.paused||v.readyState<2)))return false;
            if(!on)return v.muted&&!p.reviewSpeaker;
            if(touch&&!live){
              const s=p.reviewSpeaker;
              if(!v.muted||!s||(s.ctx?(!s.node||s.ctx.state!=='running'):s.audio.paused))return false;
            }else if(v.muted||p.reviewSpeaker)return false;
            return touch&&live ? v.audioTracks[0]?.enabled : Math.abs(speakerTone(p)-1000)<40;
          })""",arg=[live,sound,touch])
        assert page.locator('[data-do="sound:left"]').get_attribute('aria-pressed')==str(sound).lower()
        assert page.locator('[data-do="sound:right"]').get_attribute('aria-pressed')=='false'
        if touch and live and sound:
            hz=page.evaluate("decodedHz(players.find(p=>p.c.id==='left'))")
            assert abs(hz-1000)<40,hz
            print(step,'selected AAC decoded',hz,'Hz',flush=True)
        else:
            print(step,page.evaluate("players.map(p=>[p.c.id,speakerTone(p),p.video.muted,!!p.reviewSpeaker?.ctx])"),flush=True)

    try:
        page.wait_for_function("players.length===2&&players.every(p=>p.ready)")
        act('sound:left')
        check('Live',live=True)
        act('play')
        check('Last two minutes')
        for step in ['skip:10','skip:-10']:
            before=page.evaluate('ui.seek')
            act(step)
            check(step)
            delta=page.evaluate('ui.seek')-before
            assert abs(delta-int(step.split(':')[1])*1000)<3000,delta
        for _ in range(2):
            act('scale:1')
        ruler=page.locator('.ruler')
        ruler.click(position={'x':int(ruler.bounding_box()['width']*.42),'y':10})
        check('Timeline')
        act('play')
        act('skip:-10')
        page.wait_for_function("!ui.playing&&ui.sound==='left'&&players.every(p=>p.ready&&p.video.paused)")
        act('play')
        check('Resume after paused seek')
        page.evaluate("""()=>{
          window.nextBase=players[0].end;
          ui.seek=nextBase-1500;
          for(const p of players)p.video.currentTime=(ui.seek-p.base)/1000/(p.video.reviewScale||1);
        }""")
        # The next WebKit window may start slightly before the boundary to
        # include a keyframe. Check presentation time on both new players.
        page.wait_for_function("""players.every(p=>p.ready&&p.end>nextBase&&
            p.base+p.video.currentTime*(p.video.reviewScale||1)*1000>=nextBase&&
            Math.abs(p.base+p.video.currentTime*(p.video.reviewScale||1)*1000-ui.seek)<700)""")
        check('Next MP4 window')
        for rate in (1.5, 2, 2.5, 3, 4, .5, 1):
            act('speed')
            act(f'rate:{rate}')
            page.wait_for_function("""([r,touch])=>ui.speed===r&&players.every(p=>p.ready&&
                (r>=2&&touch ? p.scanCanvas?.isConnected&&p.scannedAt===ui.seek&&!p.scanHidden :
                 !p.video.paused&&p.video.playbackRate*(p.video.reviewScale||1)===r))""",arg=[rate,touch])
            page.wait_for_timeout(600)
            check(f'Audio at {rate}×')
        act('live')
        check('Back to live',live=True)
        act('skip:-10')
        check('Rewind from live')
        # Reject only the next play on the audible MP4. A cancelled request
        # should keep sound, while a denied autoplay should offer a real tap.
        if touch:
            # Force the real HTML audio fallback on every replacement.
            page.evaluate("window.AudioContext=undefined")
        for reason in ('AbortError', 'NotAllowedError'):
            page.evaluate("""reason=>{
              const play=HTMLMediaElement.prototype.play;
              HTMLMediaElement.prototype.play=function(){
                if(!this.muted&&(this instanceof HTMLAudioElement||this.playbackObject||this.src.includes('/api/playback.mp4'))){
                  HTMLMediaElement.prototype.play=play;
                  return Promise.reject(new DOMException('Simulated playback refusal',reason));
                }
                return play.call(this);
              };
            }""",reason)
            act('skip:-10')
            if reason=='NotAllowedError':
                check('Autoplay blocked',sound=False)
                restore=page.locator('[data-cam="left"] .audioResume')
                restore.tap() if touch else restore.click()
            check('Recovered '+reason)
        act('sound:left')
        act('skip:-10')
        check('Muted seek',sound=False)
        act('live')
        check('Muted live',live=True,sound=False)
        assert not errors,errors
    except Exception:
        print('Diagnostics',errors,page.evaluate("""()=>({sound:ui.sound,playing:ui.playing,seek:ui.seek,
          media:players.map(p=>[p.c.id,p.base,p.error,p.ready,p.video.currentTime,p.video.duration,p.video.muted,
            p.video.paused,p.video.audioTracks?.[0]?.enabled,speakerTone(p),p.reviewSpeaker?.ctx?.state,p.reviewSpeaker?.audio?.paused,p.media.innerText])})"""))
        raise
    finally:
        page.close()


def main():
    with ExitStack() as stack:
        url,password=lab(stack)
        pw=stack.enter_context(sync_playwright())
        brave=os.getenv('VEO_TEST_BRAVE')
        for name,engine in [('Brave' if brave else 'Chromium',pw.chromium),('WebKit',pw.webkit)]:
            print(name,flush=True)
            options={} if engine==pw.webkit else {'args':['--mute-audio']}
            if engine==pw.chromium and brave:
                options['executable_path']=str(Path(brave).resolve(strict=True))
            browser=engine.launch(**options)
            stack.callback(browser.close)
            exercise(browser,url,password,engine==pw.webkit)
            browser.close()


if __name__=='__main__':
    main()
