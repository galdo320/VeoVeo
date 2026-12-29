"""Traditional motion detection — frame differencing on the low-resolution stream.

No AI of any kind: this compares each frame with a slowly adapting background
and measures how much of the picture changed. It never identifies people,
vehicles, animals or packages.

The worker generates snapshots and, when configured, low-resolution HLS.
Without a working substream it reads the recorder's local HLS outputs
instead of competing for another full-resolution connection.

This process is deliberately separate from the recorder: if it crashes,
recording is untouched.
"""
import os, select, stat, subprocess, threading, time
import numpy as np
from . import common as C, event_video, record_health, ai_vision
from .record import clear_playlist, end_process, fresh_playlist, hls_output

W, H, FPS = 320, 180, 4
END_GAP = 2.0            # seconds of stillness that close an event


def zone_mask(zones):
    m = np.ones((H, W), dtype=bool)
    for z in zones or []:
        try:
            x0 = int(max(0.0, min(1.0, float(z['x']))) * W)
            y0 = int(max(0.0, min(1.0, float(z['y']))) * H)
            x1 = int(max(0.0, min(1.0, float(z['x']) + float(z['w']))) * W)
            y1 = int(max(0.0, min(1.0, float(z['y']) + float(z['h']))) * H)
            m[y0:y1, x0:x1] = False
        except (KeyError, TypeError, ValueError):
            continue
    return m


def thresholds(sensitivity):
    """sensitivity 0-100 → (pixel difference threshold, fraction of picture)."""
    s = max(0, min(100, int(sensitivity))) / 100.0
    return 42 - 30 * s, 0.020 - 0.0165 * s


class MotionWorker(threading.Thread):
    role = 'motion'

    def __init__(self, cam):
        super().__init__(daemon=True, name='mo-' + cam['id'])
        self.cam_id = cam['id']
        self.stop_flag = threading.Event()
        self.proc = None

    def cam(self):
        return C.db().execute('SELECT * FROM cameras WHERE id=?', (self.cam_id,)).fetchone()

    def local_playlist(self, cam, failed=None):
        # A live fMP4 manifest can advance even when its decoder fails.
        # H.264 recorders publish the same video as MPEG-TS for Safari.
        order = ('picture', 'main') if failed == 'main' else ('main', 'picture')
        for quality in order:
            if quality == 'picture' and (cam['video_codec'] or '').lower() not in ('h264', 'avc'):
                continue
            if fresh_playlist(self.cam_id, quality):
                return quality
        return None

    def build_cmd(self, cam, local=False, *, use_picture=False):
        main, sub = C.cam_urls(cam)
        local = local or not sub or sub == main
        clear_playlist(self.cam_id, 'sub')
        snap = os.path.join(C.LIVE_DIR, 'live', self.cam_id, 'snapshot.jpg')
        cmd = [C.FFMPEG, '-hide_banner', '-loglevel', 'warning', '-threads', '1', '-filter_threads', '1']
        if local:
            quality = 'picture' if use_picture else 'main'
            cmd += ['-nostdin', '-protocol_whitelist', 'file', '-re', '-live_start_index', '-1',
                    '-m3u8_hold_counters', '8', '-analyzeduration', '1000000', '-f', 'hls',
                    '-i', os.path.join(C.live_dir(self.cam_id, quality), 'index.m3u8')]
        else:
            cmd += C.input_args(sub)
        # A missing H.264 slice can become a perfectly valid JPEG with
        # repeated rows. Drop damaged packets before preview decoding.
        cmd[cmd.index('-i'):cmd.index('-i')] = ['-fflags', '+discardcorrupt', '-err_detect', 'explode']
        cmd += ['-map', '0:v:0', '-vf', 'fps=%d,scale=%d:%d' % (FPS, W, H), '-pix_fmt', 'gray',
                '-threads', '1', '-f', 'rawvideo', 'pipe:1']
        cmd += ['-map', '0:v:0', '-vf', 'fps=1,scale=640:-2', '-q:v', '6',
                '-threads', '1', '-f', 'image2', '-update', '1', '-atomic_writing', '1', '-y', snap]
        if not local:
            import json
            streams = json.loads(C.setting('stream_meta_' + self.cam_id, '{}') or '{}') or {}
            cmd += ['-map', '0:v:0', '-c:v', 'copy', '-an']
            if (streams.get('sub') or {}).get('video_codec') in ('hevc', 'h265'):
                cmd += ['-tag:v', 'hvc1']
            cmd += hls_output(self.cam_id, 'sub')
        return cmd

    def run(self):
        try:
            self.supervise()
        finally:
            C.close_db()

    def main_receiving(self, cam):
        if not cam['url_sub']:
            return False
        sample = record_health.read(self.cam_id)
        return (sample['state'] in ('starting','recording','streaming') and
                sample['last_frame_ms'] >= sample['started_ms'] and
                0 <= C.now_ms() - sample['last_frame_ms'] < 3000)

    def supervise(self):
        backoff = 2
        retry_sub_at = 0
        sub_backoff = 30
        waiting = False
        failed_playlist = None
        while not self.stop_flag.is_set():
            cam = self.cam()
            if not cam or not cam['enabled']:
                break
            # A stale playlist can linger after the main input disconnects.
            # Only gate new substream sessions. Keep a working motion reader
            # and allow local fallback without another camera connection.
            playlist = self.local_playlist(cam, failed_playlist)
            ready = playlist
            if cam['url_sub'] and time.monotonic() >= retry_sub_at:
                ready = self.main_receiving(cam) or (playlist and not record_health.reserving_input(self.cam_id))
            if not ready:
                if not waiting:
                    C.set_worker_state(self.cam_id, self.role, 'waiting')
                    waiting = True
                self.stop_flag.wait(.25 if cam['url_sub'] else .5)
                continue
            waiting = False
            started = time.monotonic()
            try:
                main, sub = C.cam_urls(cam)
                separate = bool(sub and sub != main)
                local = started < retry_sub_at or not separate
                cmd = self.build_cmd(cam, local, use_picture=playlist == 'picture')
                self.proc = C.spawn(cmd, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, bufsize=0)
                C.set_worker_state(self.cam_id, self.role, 'starting')
                self.detect_loop(retry_sub_at if separate and local else 0)
                if self.stop_flag.is_set():
                    break
                if not local:
                    if time.monotonic() - started > 60:
                        sub_backoff = 30
                    retry_sub_at = time.monotonic() + sub_backoff
                    sub_backoff = min(sub_backoff * 2, 300)
                    C.log(cam['name'], 'Substream disconnected, using local main video for motion', '', 'warn')
                elif separate and time.monotonic() >= retry_sub_at:
                    # A healthy fallback must not suppress the native grid stream forever.
                    backoff = 2
                    continue
                else:
                    failed_playlist = playlist
            except Exception as e:
                C.log(cam['name'], 'Motion detection error (recording not affected)', type(e).__name__, 'warn')
            finally:
                end_process(self.proc)
                if self.proc:
                    self.proc.stdout.close()
            if self.stop_flag.is_set():
                break
            C.set_worker_state(self.cam_id, self.role, 'reconnecting')
            self.stop_flag.wait(backoff)
            backoff = 2 if time.monotonic() - started > 60 else min(backoff * 2, 60)

    def read_exact(self, n):
        """A pipe read can return a partial frame; keep reading until we have one."""
        buf = bytearray()
        deadline = time.monotonic() + 15
        while len(buf) < n and not self.stop_flag.is_set():
            if time.monotonic() >= deadline:
                C.log(self.cam_id, 'Motion frame timeout', '', 'warn')
                return None
            if not select.select([self.proc.stdout], [], [], .5)[0]:
                continue
            chunk = os.read(self.proc.stdout.fileno(), n - len(buf))
            if not chunk:
                return None
            buf.extend(chunk)
        return buf if len(buf) == n else None

    def detect_loop(self, retry_sub_at=0):
        self.analysis_marker()
        size = W * H
        bg = None
        background_rows = 0
        mask, mask_key = None, None
        in_event = False
        cand_since = None
        last_motion = 0.0
        peak = 0.0
        event_start = 0
        cooldown_until = 0.0
        settings_checked = 0
        previous, changed_at, static = None, time.monotonic(), False
        cam = self.cam()
        while not self.stop_flag.is_set():
            buf = self.read_exact(size)
            if buf is None:
                break
            now = time.time()
            if now - settings_checked > 3:
                cam = self.cam()
                settings_checked = now
                if not cam or not cam['enabled']:
                    break
                if retry_sub_at and time.monotonic() >= retry_sub_at and not in_event:
                    break
                key = (cam['zones'], cam['sensitivity'])
                if key != mask_key:
                    import json
                    mask = zone_mask(json.loads(cam['zones'] or '[]'))
                    mask_key = key
            # A camera can repeat the same frame while its PTS advances.
            # Report prolonged exact duplicates, never reboot a static scene.
            if previous != buf:
                changed_at = time.monotonic()
                previous = buf
            same = time.monotonic() - changed_at >= 120
            if same != static:
                static = same
                C.set_worker_state(self.cam_id, self.role, 'static' if same else 'running')
                C.log(cam['name'], 'Preview unchanged for two minutes' if same else
                      'Preview frames changing again', '', 'warn' if same else 'info')
            frame = np.frombuffer(buf, dtype=np.uint8).reshape(H, W).astype(np.float32)
            # A strip at the bottom must not suppress motion elsewhere.
            # Exclude the affected blocks and one block at the seam.
            bad = ai_vision.smear_start(frame[:, ::2], thumbnail=True)
            rows = H if bad is None else max(0, bad // 4 * 4 - 4)
            if bg is None:
                bg = np.zeros_like(frame)
                C.set_worker_state(self.cam_id, self.role, 'running', 'analysing %dx%d @ %d fps' % (W, H, FPS))
            # Newly visible rows need a clean baseline. Do not treat the
            # removal of a damaged strip as a moving object.
            if rows > background_rows:
                bg[background_rows:rows] = frame[background_rows:rows]
            background_rows = rows
            if not cam['motion_enabled'] and not in_event:
                bg[:rows] = frame[:rows]
                cand_since = None
                continue
            diff = np.abs(frame - bg)
            pix_thr, area_thr = thresholds(cam['sensitivity'])
            changed = (diff > pix_thr) & mask
            changed[rows:] = False
            # 4x4 block vote: ignores single-pixel sensor noise
            blocks = changed.reshape(H // 4, 4, W // 4, 4).sum(axis=(1, 3))
            ratio = float((blocks >= 6).sum()) / blocks.size
            moving = cam['motion_enabled'] and ratio > area_thr and now > cooldown_until
            # adapt the background slowly, and much more slowly while something moves
            bg[:rows] += (frame[:rows] - bg[:rows]) * (0.01 if (moving or in_event) else 0.06)

            if moving:
                last_motion = now
                peak = max(peak, ratio)
                if cand_since is None:
                    cand_since = now
                elif not in_event and now - cand_since >= max(1, cam['min_duration']):
                    in_event = True
                    event_start = int((cand_since) * 1000)
                    self.save_thumb(event_start)
                    self.analysis_marker(event_start)
            else:
                cand_since = None if not in_event else cand_since
                if in_event and now - last_motion > END_GAP:
                    self.close_event(cam, event_start, int(last_motion * 1000), peak)
                    in_event, cand_since, peak = False, None, 0.0
                    cooldown_until = now + max(0, cam['cooldown'])

        if in_event and cam:
            self.close_event(cam, event_start, int(last_motion * 1000), peak)

    def save_thumb(self, start_ms):
        self.pending_thumb = None
        src = os.path.join(C.LIVE_DIR, 'live', self.cam_id, 'snapshot.jpg')
        dst_dir = os.path.join(C.recording_root(), C.THUMB_DIRNAME, self.cam_id)
        if not C.root_ok(dst_dir):
            return
        dst = os.path.join(dst_dir, '%d.jpg' % start_ms)
        try:
            if not os.path.isdir(C.recording_root()):
                return
            os.makedirs(dst_dir, exist_ok=True)
            # Read timestamp and bytes from the same atomic snapshot. A
            # stale JPEG left by the previous connection cannot identify
            # this event. The web reader can fall back to its recording.
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            with os.fdopen(os.open(src, flags), 'rb') as f:
                info = os.fstat(f.fileno())
                if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or
                        info.st_mtime_ns < start_ms * 1_000_000 or
                        not 0 <= time.time() - info.st_mtime < 5 or
                        not 0 < info.st_size <= event_video._MAX_FRAME):
                    return
                data = f.read(event_video._MAX_FRAME + 1)
                if len(data) != info.st_size:
                    return
                ai_vision.jpeg_size(data)
            with open(dst, 'xb') as out:
                out.write(data)
            self.pending_thumb = dst
        except (ValueError, OSError):
            self.pending_thumb = None

    def analysis_marker(self, start_ms=None):
        # A tiny signal in the live volume. Never wait for inference or copy video.
        path = os.path.join(C.LIVE_DIR, 'live', self.cam_id, 'ai-motion')
        try:
            if start_ms is None:
                os.unlink(path)
            else:
                with open(path, 'w') as f:
                    f.write(str(start_ms))
        except OSError:
            pass

    def close_event(self, cam, start_ms, end_ms, peak):
        if end_ms - start_ms < 500:
            self.analysis_marker()
            return
        thumb = getattr(self, 'pending_thumb', None)
        C.db().execute('INSERT INTO events(cam, start_ms, end_ms, peak, thumb) VALUES (?,?,?,?,?)',
                       (self.cam_id, start_ms, end_ms, round(peak, 4), thumb))
        self.analysis_marker()
        C.log(cam['name'], 'Motion · %.1f s' % ((end_ms - start_ms) / 1000),
              'changed area %.1f%%' % (peak * 100))

    def stop(self):
        self.stop_flag.set()
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
        self.join(timeout=3)


def main():
    C.init_db()
    stale = C.kill_stale(os.path.join(C.LIVE_DIR, 'live'), 'sub')
    if stale:
        C.log('motion', 'Cleaned up %d leftover ffmpeg processes' % stale)
    C.log('motion', 'Motion service started', 'frame differencing · %dx%d @ %d fps' % (W, H, FPS))
    workers = {}
    config = {}
    from . import update_client
    update_client.ready()
    while True:
        cams = {r['id']: r for r in C.db().execute('SELECT * FROM cameras WHERE enabled=1')}
        for cid, cam in cams.items():
            revision = (C.setting('reconnect_' + cid), C.setting('sub_revision_' + cid))
            if cid in workers and revision != config[cid]:
                workers[cid].stop()
                if workers[cid].is_alive() is True:
                    continue
                workers.pop(cid)
            if cid not in workers or not workers[cid].is_alive():
                config[cid] = revision
                w = MotionWorker(cam)
                workers[cid] = w
                w.start()
        for cid in list(workers):
            if cid not in cams:
                workers[cid].stop()
                if workers[cid].is_alive() is True:
                    continue
                workers.pop(cid)
                config.pop(cid, None)
                C.set_worker_state(cid, 'motion', 'stopped')
        event_video.collect_references()
        time.sleep(2)
