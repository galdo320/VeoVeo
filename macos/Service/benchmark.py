"""Short, isolated hardware check. Uses only bundled charts and loopback."""
from array import array
from functools import lru_cache
import json
import os
from pathlib import Path
import secrets
import subprocess
import time


def sources(service, tools, core):
    commands = {}
    db = core.db()
    port = int(os.environ['VEO_PUBLISH_PORT'])
    for i in range(4):
        path = service.parent / 'Trial' / f'{i}.mp4'
        if not path.is_file():
            raise RuntimeError('Missing test video')
        url = f'rtsp://127.0.0.1:{port}/veo_{secrets.token_hex(12)}'
        cid = f'sample{i}'
        commands[cid] = [str(tools/'ffmpeg'), '-nostdin', '-v', 'error', '-re', '-stream_loop', '-1',
                         '-i', str(path), '-map', '0:v', '-map', '0:a', '-c', 'copy',
                         '-muxdelay', '0.01', '-rtsp_transport', 'tcp', '-f', 'rtsp', url]
        db.execute("INSERT INTO cameras(id,name,url_main,audio,video_codec,audio_codec,width,height,added_ms) "
                   "VALUES(?,?,?,1,'h264','aac',2688,1520,?)", (cid, str(i+1), url, core.now_ms()+i))
    db.commit()
    return commands


@lru_cache(maxsize=16)
def healthy(probe, ffmpeg, path, camera):
    try:
        raw = subprocess.check_output([probe, '-v', 'error', '-protocol_whitelist', 'file', '-count_packets',
            '-show_entries', 'stream=codec_name,width,height,nb_read_packets:format=duration',
            '-of', 'json', path], timeout=3, stderr=subprocess.DEVNULL)
        result = json.loads(raw)
        streams = {s['codec_name']: s for s in result['streams']}
        video, audio = streams['h264'], streams['aac']
        duration = float(result['format']['duration'])
        if not (video['width'] == 2688 and video['height'] == 1520 and 10 <= duration <= 16
                and int(video['nb_read_packets']) >= 18*duration and int(audio['nb_read_packets']) >= 40*duration):
            return False
        # Verify that each saved track actually contains its own signal. Only
        # decode a fraction of a second. No capture device or speaker is used.
        pcm = array('h', subprocess.check_output([ffmpeg, '-nostdin', '-v', 'error',
            '-protocol_whitelist', 'file', '-ss', '1', '-i', path, '-map', '0:a:0',
            '-t', '0.5', '-ar', '8000', '-ac', '1', '-f', 's16le', '-'],
            timeout=5, stderr=subprocess.DEVNULL))
        crossings = sum(a <= 0 < b for a,b in zip(pcm,pcm[1:]))
        return (len(pcm) >= 3800 and max(pcm) > 100 and
                abs(crossings * 8000 / len(pcm) - (600 + 75 * camera)) < 16)
    except (KeyError, ValueError, TypeError, subprocess.SubprocessError, OSError):
        return False


def check(core):
    db = core.db()
    # A common playback interval matters more than four unrelated valid files.
    good = []
    for i in range(4):
        rows = db.execute("SELECT path,start_ms,dur_ms FROM segments WHERE cam=? ORDER BY start_ms DESC LIMIT 4",
                          (f'sample{i}',))
        good.append([r for r in rows if core.root_ok(r['path']) and
                     healthy(core.FFPROBE, core.FFMPEG, r['path'], i)])
    for row in good[0]:
        start = int(row['start_ms']) + 4000
        if all(any(s['start_ms'] <= start - 500 and s['start_ms'] + s['dur_ms'] >= start+5000
                   for s in group) for group in good):
            return dict(clips=4, playback=start)
    return dict(clips=sum(bool(g) for g in good), playback=0)


class TrialLoad:
    """Pause like the DVR on transient pressure, without extending the UI trial indefinitely."""

    def __init__(self, analysis, cameras):
        self.analysis = analysis
        self.cameras = cameras
        self.deadline = time.monotonic() + 145
        self.reason = ''

    def cancel(self):
        # The engine calls cancel before pause, including every suspended poll.
        # Sample once per poll so the two callbacks see the same health state.
        self.reason = self.analysis.pressure(self.cameras)
        return self.reason == 'memory' or time.monotonic() >= self.deadline

    def pause(self):
        return bool(self.reason)


def test_caption(service, model, library):
    """One offline opt-in workload. Do not read an account, camera or user image."""
    from nvr import ai_assets, ai_gemma, ai_worker, native
    os.nice(15)
    try:
        import cv2
        cv2.setNumThreads(1)
        if library.is_symlink() or not library.is_dir() or not library.is_absolute():
            return 'missing', 0
        if model not in ai_gemma.BUNDLES:
            return 'missing', 0
        if ai_worker.reserve() < (ai_gemma.MIN_GIB[model] << 30):
            return 'memory', 0
        if not all(ai_assets.valid(library/name, spec, full=True)
                   for name,spec in ai_gemma.BUNDLES[model].items()):
            return 'missing', 0
        image = cv2.imread(str(service/'web/demo/drive.jpg'), cv2.IMREAD_REDUCED_COLOR_4)
        ok, encoded = cv2.imencode('.jpg', image)
        if not ok:
            return 'error', 0
        check = ai_worker.Analysis(None, model=model)
        cameras = [dict(id=f'sample{i}', recording=True) for i in range(4)]
        load = TrialLoad(check, cameras)
        start = time.monotonic()
        text = ai_gemma.describe(encoded.tobytes(), library, model=model, language='es-PR',
                  timeout=120, executable=native.executable('llama-mtmd-cli'),
                  cancel=load.cancel, pause=load.pause)
        if text:
            return 'passed', round((time.monotonic()-start)*1000)
    except ai_gemma.GemmaError as exc:
        if exc.code == 'cancelled':
            return 'busy', 0
    except (OSError, ValueError, RuntimeError):
        pass
    return 'error', 0
