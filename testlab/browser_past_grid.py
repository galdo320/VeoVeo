"""Four real, indexed MP4 feeds, with the export worker kept busy throughout.

Run python3 -m testlab.browser_past_grid, optionally with VEOVEO_TEST_WEBKIT=1
for WebKit or VEO_TEST_FULL_SIZE=1 for 2688×1520 at 20 fps.
Only synthetic recordings, a temporary database and a loopback server are used.
"""
from contextlib import ExitStack
from http.server import ThreadingHTTPServer
import json
import mmap
import os
from pathlib import Path
import secrets
import struct
import subprocess
from tempfile import TemporaryDirectory
import threading
from unittest.mock import patch

from nvr import record
from testlab.rtsp_smoke import api, C, HOST, PROJECT, start_server


DAY = 86_400_000
CAMERAS = {'north': 'red', 'south': 'lime', 'west': 'blue', 'east': 'yellow'}
WIDTH, HEIGHT, FPS = (2688, 1520, 20) if os.getenv('VEO_TEST_FULL_SIZE') == '1' else (320, 180, 10)
SECONDS = 60


def marked_video(color, yesterday):
    # The first two squares identify camera and date. The following eight
    # encode elapsed quarter-seconds in *this file*, least significant bit
    # first. This works without fonts and independently of video.currentTime.
    filters = [f'testsrc2=size={WIDTH}x{HEIGHT}:rate={FPS}',
               f'drawbox=x=0:y=0:w=24:h=24:c={color}:t=fill',
               'drawbox=x=24:y=0:w=216:h=24:c=black:t=fill']
    if yesterday:
        filters.append('drawbox=x=24:y=0:w=24:h=24:c=white:t=fill')
    for bit in range(8):
        counter = f'mod(floor(mod(n,{SECONDS*FPS})*4/{FPS*(1<<bit)}),2)'
        filters.append(f"drawbox=x={48+24*bit}:y=0:w=24:h=24:c=white:t=fill:enable='{counter}'")
    return ','.join(filters)


def minute_pair(folder, stamp, color='red', tone=440, *, yesterday=False):
    """Generate two consecutive recorder-style staging files in a temporary lab."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    pattern = str(folder / f'{stamp:013d}-{secrets.token_hex(8)}-%08d.part')
    # Bound full-size testsrc2 to camera bitrates instead of producing
    # multi-gigabyte fixtures at the encoder's default quality.
    rate = ['-b:v', '7M', '-maxrate', '8M', '-bufsize', '4M'] if HEIGHT == 1520 else []
    subprocess.run([C.FFMPEG, '-nostdin', '-v', 'error', '-f', 'lavfi', '-i', marked_video(color, yesterday),
                    '-f', 'lavfi', '-i', f'sine=frequency={tone}:sample_rate=48000',
                    '-map', '0:v:0', '-map', '1:a:0', '-t', str(2*SECONDS),
                    '-c:v', 'libx264', '-preset', 'ultrafast', *rate,
                    '-threads', '2', '-g', str(2*FPS), '-bf', '0', '-c:a', 'aac', '-b:a', '64k',
                    '-f', 'segment', '-segment_time', str(SECONDS), '-segment_time_delta', str(.5/FPS),
                    '-reset_timestamps', '1',
                    '-segment_format', 'mp4', '-segment_format_options',
                    'movflags=+frag_keyframe+empty_moov+default_base_moof:flush_packets=1',
                    pattern], check=True)
    return [Path(pattern % i) for i in range(2)]


def inflate_first_duration(path, extra=180):
    """Modify only the first file of a synthetic minute_pair, before indexing.

    AAC priming makes FFmpeg write explicit video durations in its first
    trun. Shift the remaining video fragments and their seek index by the
    same amount, leaving every encoded packet and the AAC timeline intact.
    """
    def boxes(start, end):
        while start < end:
            size, kind = struct.unpack_from('>I4s', data, start)
            assert 8 <= size <= end-start
            yield kind, start+8, start+size
            start += size

    def word(pos):
        return struct.unpack_from('>I', data, pos)[0]

    def shift(pos):
        value = struct.unpack_from('>Q', data, pos)[0]
        if value:
            struct.pack_into('>Q', data, pos, value+delta)

    scale = C.probe(str(path), rtsp=False)['streams'][0]['time_base']
    numerator, denominator = map(int, scale.split('/'))
    delta = extra*denominator//numerator
    with Path(path).open('r+b') as file, mmap.mmap(file.fileno(), 0) as data:
        for name, a, b in boxes(0, len(data)):
            if name == b'moof':
                for kind, x, y in boxes(a, b):
                    if kind != b'traf':
                        continue
                    parts = {k: pos for k, pos, end in boxes(x, y)}
                    head, base, run = (parts[k] for k in (b'tfhd', b'tfdt', b'trun'))
                    if word(head+4) != 1:  # video is the first mapped track
                        continue
                    assert data[base] == 1
                    if struct.unpack_from('>Q', data, base+4)[0]:
                        shift(base+4)
                    else:
                        # Validate the fixture layout before touching the
                        # default duration and the first explicit duration.
                        assert word(head) == 0x20038 and word(run) == 0x305
                        for pos in (head+8, run+16):
                            struct.pack_into('>I', data, pos, word(pos)+delta)
            elif name == b'mfra':
                for kind, x, y in boxes(a, b):
                    if kind == b'tfra' and word(x+4) == 1:
                        # Two 64-bit fields and three one-byte indices.
                        assert data[x] == 1 and word(x+8) == 0 and x+16+19*word(x+12) == y
                        for pos in range(x+16, y, 19):
                            shift(pos)

    # Verify the damaged fixture independently of the application's parser.
    packets = json.loads(subprocess.check_output([C.FFPROBE, '-v', 'error', '-of', 'json',
        '-show_entries', 'packet=stream_index,pts_time', str(path)], timeout=15))['packets']
    video, audio = ([float(p['pts_time']) for p in packets if p['stream_index'] == i] for i in (0, 1))
    assert len(video) == SECONDS*FPS and video[0] == 0 and extra < video[1] < extra+1
    assert all(abs(b-a-1/FPS) < .001 for a, b in zip(video[1:], video[2:]))
    assert abs(audio[-1]-SECONDS) < .1
    return round((video[-1]+1/FPS)*1000)


def recordings(db, target):
    index = record.Indexer()
    starts = {}
    for i, (cam, color) in enumerate(CAMERAS.items()):
        db.execute("INSERT INTO cameras(id,name,url_main,video_codec,audio_codec,width,height,added_ms) "
                   "VALUES (?,?,?,'h264','aac',?,?,?)", (cam, cam, '', WIDTH, HEIGHT, target-DAY-60000))
        incoming = Path(C.cam_dir(cam)) / '.incoming'
        # Long, non-keyframe seeks into minute-long files with different starts.
        start = target-54650+i*625
        files = (minute_pair(incoming, start, color, 440+i*110) +
                 minute_pair(incoming, start-DAY, color, 440+i*110, yesterday=True))
        for n, staging in enumerate(files):
            # One camera starts its next file late. Its first frame must
            # wait for the common playhead instead of skipping other feeds.
            at = start-(n//2)*DAY+(n%2)*SECONDS*1000
            if cam == 'north' and n%2:
                at += 1700
            inflated = inflate_first_duration(staging) if cam == 'south' and n == 2 else None
            path = record.finish_segment(cam, staging, at)
            assert path.stat().st_nlink == 1
            index.index_one({'id': cam}, path)
            if inflated:
                indexed = db.execute('SELECT dur_ms FROM segments WHERE path=?', (str(path),)).fetchone()[0]
                assert abs(indexed-SECONDS*1000) < 100, indexed
                # Also exercise an existing archive whose old index stored
                # the uncorrected duration, overlapping the following file.
                db.execute('UPDATE segments SET dur_ms=? WHERE path=?', (inflated, str(path)))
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
            const stamp=p.base+v.currentTime*(v.reviewScale||1)*1000;
            if(Math.abs(stamp-ui.seek)>(playing?700:250))return false;
            times.push(stamp);
          }
          return Math.max(...times)-Math.min(...times)<700;
        }""", arg=[starts[n], when, playing, WIDTH, HEIGHT, os.getenv('VEOVEO_TEST_WEBKIT') == '1'])
        # WebKit can report HAVE_ENOUGH_DATA before a video has a drawable
        # surface. A no-op draw on a fresh canvas leaves *every* byte zero.
        # Black pixels are opaque. Check each actual picture immediately,
        # including those in incomplete samples, and require a full mosaic.
        samples = page.evaluate("""async ()=>{
          await new Promise(requestAnimationFrame);
          await new Promise(requestAnimationFrame);
          const begin=performance.now(),samples=[];
          for(;;){
            const markers={};
            for(const p of players){
              const ctx=document.createElement('canvas').getContext('2d');
              ctx.drawImage(p.video,0,0,240,24,0,0,240,24);
              const row=ctx.getImageData(12,12,217,1).data;
              if(row.every(byte=>byte===0))continue;
              const [r,g,b,alpha]=row, white=i=>row[i*24*4]>128;
              let quarters=0;
              for(let i=0;i<8;i++)if(white(i+2))quarters|=1<<i;
              markers[p.c.id]=[(r>128)*4+(g>128)*2+(b>128),white(1),quarters,alpha];
            }
            const elapsed=performance.now()-begin;
            samples.push([ui.seek,markers,Math.round(elapsed)]);
            if(Object.keys(markers).length===4||!reviewWebKit()||samples.length>=7||elapsed>=120)break;
            await new Promise(requestAnimationFrame);
          }
          return samples;
        }""")
        for cursor, pixels, elapsed in samples:
            for cam, rgb in zip(CAMERAS, (4, 2, 1, 6)):
                if cam not in pixels:
                    continue
                assert pixels[cam][3] == 255 and pixels[cam][:2] == [rgb, n>=2], pixels
                frame_ms = pixels[cam][2]*250
                goal_ms = cursor-starts[n][cam]
                assert abs(frame_ms+125-goal_ms) < (850 if playing else 425), (cam, frame_ms, goal_ms)
        assert set(samples[-1][1]) == set(CAMERAS), samples
        if len(samples)>1:
            assert samples[-1][2]<=120, samples
            print('Initial empty canvas, complete picture after (ms)', samples[-1][2], flush=True)
        return samples[-1][0]

    try:
        page.evaluate('ms=>goTo(ms,false)', target)
        check(0, target)
        yesterday = target-DAY
        page.fill('#playDate', page.evaluate('ms=>dateOf(ms)', yesterday))
        check(2, yesterday)
        # Even with the old inflated index, ordinary playback must leave
        # this file exactly when the next minute starts.
        assert page.evaluate("players.find(p=>p.c.id==='south').end") == starts[3]['south']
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
        # Hold the state response for several clock ticks. The old players
        # must never drive the cursor after "See all at this time", even if
        # they were playing a different day, or all finished in a gap.
        page.evaluate("""()=>{
          const original=api;
          api=async (...args)=>{
            if(args[0]==='state')await new Promise(r=>setTimeout(r,850));
            return original(...args);
          };
        }""")

        def jump_from_alert(moment, segment):
            page.evaluate("""at=>{
              openedEvent={cam:'north',start_ms:at-6500};
              popup('Alert','<button id="showMoment" data-moment="'+at+'"></button>'+
                pill('jump','See all','history'));
            }""", moment)
            page.click('#modal [data-do="jump"]')
            cursor = check(segment, moment+1300, playing=True)
            assert cursor < moment+5500, 'The previous video replaced the matched alert time'

        page.locator('[data-do="play"]:visible').first.click()
        check(1, target+11600, playing=True)
        jump_from_alert(yesterday-21000, 2)
        page.evaluate('ms=>goTo(ms,false)', target-3600000)
        page.wait_for_function('players.length===4 && players.every(p=>p.finished&&!p.error)')
        jump_from_alert(target-18000, 0)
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
    from playwright.sync_api import sync_playwright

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
              'pixel clocks, inflated initial frame, silent stall recovery, staggered boundaries, '
              'rapid seeks and slow alert navigation')


if __name__ == '__main__':
    main()
