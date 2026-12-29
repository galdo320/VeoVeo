"""Short, optional picture recovery while a player waits on a damaged frame.

Live viewers share a decoder fed by an existing WebRTC lease. A recording
preview reads one pinned MP4 and carries its original sample timestamps.
Neither path can open a camera, write a movie, or replace the user's audio.
"""
from collections import deque
from contextlib import closing
import os
from pathlib import Path
import re
import select
import socket
import sqlite3
import stat
import struct
import subprocess
import threading
import time

from . import common as C, realtime, record_health
from .live_tap import recovery_path, MAX_GOP_AGE, MAX_PENDING


MAX_FRAME = 1536 * 1024
MAX_DECODERS = 2
MAX_LIVE_GROUP = 4
LIFETIME = 5
_guard = threading.Lock()
_workers = {}
_playing = set()
_next_start = {}


def _owns(cid, session, key):
    if not session or not isinstance(key, str) or not 1 <= len(key) <= 64:
        return False
    with realtime._lock:
        if not realtime._active(session):
            return False
        for src in realtime._pool.values():
            if src.cid == cid and src.origin == 'tap' and not src.done.is_set():
                lease = src.viewers.get(key)
                if lease and lease[0] is session and lease[1] > time.monotonic() and lease[2]:
                    return True
    return False


def _command(age):
    # Start decoding *before* the fault for reference pictures. Discard
    # the primer and pictures older than the live edge, including time
    # spent starting the child. Only encode the selected frames.
    elapsed = f"max(0,time(0)-{time.time():.3f})"
    edge = f"({age/1000:.3f}+{elapsed})"
    # A late burst after the primer can put every new picture just outside
    # the normal 140 ms window. Only widen it when nothing fresh was
    # selected. Stay near the live edge, never drain the old GOP as video.
    waiting = f"if(isnan(prev_selected_t),{elapsed},{edge}-prev_selected_t)"
    # The extra allowance must never reach back before this request.
    window = f"if(gte({waiting},0.230),clip({elapsed},0.140,0.320),0.140)"
    # Without parser lookahead FFmpeg may retain a positive transport
    # start time. The age in the socket header is relative to the first
    # picture. Normalize before comparing, or a primer may look current.
    select_live = (f"setpts=PTS-STARTPTS,select='gt(t,0)*gte(t,{edge}-{window})*"
                   "(isnan(prev_selected_t)+gte(t-prev_selected_t,0.113))'")
    # The private tap already puts each H.264 access unit in one PES. Deliver
    # it directly to the recovery decoder without parsing ahead by one more
    # picture. Avoid the demuxer's small default split within a large IDR.
    # Leave the main WebRTC parser and the recorded-file decoder alone.
    return [C.FFMPEG, '-nostdin', '-loglevel', 'error', '-filter_threads', '1',
            '-threads', '1', '-max_pixels', '9000000', '-protocol_whitelist', 'pipe',
            '-fflags', '+noparse+nofillin', '-max_packet_size', str(2 * MAX_PENDING),
            '-analyzeduration', '1', '-probesize', '32768', '-f', 'mpegts', '-i', 'pipe:0',
            *_output(select_live)]


def _output(filters):
    return ['-map', '0:v:0', '-an', '-sn', '-dn', '-vf', filters, '-fps_mode', 'passthrough',
            '-c:v', 'mjpeg', '-threads', '1', '-pix_fmt', 'yuvj420p', '-q:v', '18',
            '-huffman', 'default', '-flush_packets', '1', '-f', 'image2pipe', 'pipe:1']


def _pictures(cid, needed):
    path = recovery_path(cid)
    if not stat.S_ISSOCK(os.lstat(path).st_mode):
        return
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as feed:
        feed.settimeout(.25)
        feed.connect(path)
        header = b''
        while len(header) < 4:
            block = feed.recv(4-len(header))
            if not block:
                return
            header += block
        age, = struct.unpack('!I', header)
        if age > MAX_GOP_AGE * 2000 or not needed():
            return
        feed.setblocking(True)
        yield from _decode(_command(age), needed, stdin=feed)


# Match the local filter's sequential frame number. Never derive a picture
# time from its arrival, the file name, nominal fps or the camera's OSD.
_STAMP = re.compile(rb'^\[Parsed_showinfo_\d+ @ [0-9a-fx]+\]\s+n:\s*(\d{1,3})\s+pts:\s*\d+\s+pts_time:(\d{1,2}(?:\.\d+)?)\s')


def _decode(command, needed, *, stdin=subprocess.DEVNULL, fd=None):
    timed = fd is not None
    proc = C.spawn(command, stdin=stdin, stdout=subprocess.PIPE,
                   pass_fds=(fd,) if timed else (),
                   stderr=subprocess.PIPE if timed else subprocess.DEVNULL)
    try:
        if hasattr(os, 'setpriority'):
            try:
                os.setpriority(os.PRIO_PROCESS, proc.pid, 9)
            except OSError:
                pass
        sources = [proc.stdout, proc.stderr] if timed else [proc.stdout]
        buf, log, frames, stamps = bytearray(), bytearray(), deque(), deque()
        count = 0
        idle = time.monotonic() + (1.2 if timed else 1.35)
        while sources and needed() and time.monotonic() < idle:
            for pipe in select.select(sources, [], [], .12)[0]:
                piece = os.read(pipe.fileno(), 65536)
                if not piece:
                    sources.remove(pipe)
                    continue
                if pipe is proc.stderr:
                    log.extend(piece)
                    lines = log.split(b'\n')
                    log = lines.pop()
                    if len(log) > 8192:
                        return
                    for line in lines:
                        match = _STAMP.match(line)
                        if match:
                            if int(match[1]) != count or count >= 48:
                                return
                            stamps.append(round(float(match[2])*1000))
                            count += 1
                    continue
                # Only local FFmpeg JPEGs enter this pipe. Allow a marker
                # to straddle two reads and bound a malformed response.
                start = max(0, len(buf)-1)
                buf.extend(piece)
                while (end := buf.find(b'\xff\xd9', start)) >= 0:
                    if end+2 > MAX_FRAME or not buf.startswith(b'\xff\xd8'):
                        return
                    frames.append(bytes(buf[:end+2]))
                    del buf[:end+2]
                    start = 0
                if len(buf) > MAX_FRAME or len(frames) > 4:
                    return
            while frames and (not timed or stamps):
                frame = frames.popleft()
                yield (stamps.popleft(), frame) if timed else frame
                idle = time.monotonic() + .65
    finally:
        proc.stdout.close()
        if proc.stderr:
            proc.stderr.close()
        if proc.poll() is None:
            proc.kill()
        proc.wait()


class _Decoder(threading.Thread):
    def __init__(self, cid, owner=None):
        super().__init__(name='live-recovery', daemon=True)
        self.cid = cid
        self.owner = owner
        self.started_at = time.monotonic()
        self.until = self.started_at + LIFETIME
        self.readers = set()
        self.changed = threading.Condition()
        self.done = False
        self.latest = None

    def needed(self):
        with _guard:
            return bool(self.readers) and time.monotonic() < self.until

    def run(self):
        try:
            started = time.monotonic()
            for attempt in range(2):
                if attempt:
                    # A tap can be between pictures when a burst ends.
                    # Retry only an empty, short read in this worker. Keep
                    # the original lease, reader cap and absolute deadline.
                    if self.latest or time.monotonic() - started > .45 or not self.needed():
                        break
                    time.sleep(.12)
                if not self.needed():
                    break
                try:
                    with closing(_pictures(self.cid, self.needed)) as frames:
                        for frame in frames:
                            with self.changed:
                                self.latest = (time.monotonic(), frame)
                                self.changed.notify_all()
                except (TimeoutError, ConnectionResetError):
                    # A missing tap header is also an empty first read.
                    continue
        except (OSError, ValueError, subprocess.SubprocessError):
            pass  # An optional aid must not interrupt the primary stream.
        finally:
            with self.changed:
                self.done = True
                self.changed.notify_all()
            with _guard:
                _workers.pop(self.cid, None)

    def read(self, previous):
        with self.changed:
            self.changed.wait_for(lambda: self.latest is not previous or self.done, timeout=.2)
            return self.latest


def _available(cid, limit=MAX_DECODERS):
    # Call under _guard. Failed requests do not get an unlimited retry loop.
    now = time.monotonic()
    for name, ready in list(_next_start.items()):
        if ready <= now:
            del _next_start[name]
    if len(_workers) + len(_playing) >= limit or cid in _next_start:
        return False
    _next_start[cid] = now + 1.4
    return True


def _group_burst(session):
    # Under _guard. Only extend an ongoing burst for the same linked
    # screen. Other viewers and playback keep the ordinary limit.
    now = time.monotonic()
    return (session is not None and not _playing and
            MAX_DECODERS <= len(_workers) < MAX_LIVE_GROUP and
            all(worker.owner is session and worker.readers and not worker.done
                and now - worker.started_at < 1.4 for worker in _workers.values()))


def _group_headroom(cid):
    # Optional low-priority decoders yield to the recording. Respect
    # the memory floor for local analysis and the container's CPU quota.
    from .ai_worker import reserve
    try:
        cores = len(os.sched_getaffinity(0)) if hasattr(os, 'sched_getaffinity') else os.cpu_count()
        if not cores or cores < MAX_LIVE_GROUP or reserve() < (1 << 30):
            return False
        root = Path('/sys/fs/cgroup')
        if (root / 'cpu.max').is_file():
            quota, period = (root / 'cpu.max').read_text().split()
            if quota != 'max' and int(quota) < MAX_LIVE_GROUP * int(period):
                return False
        elif (root / 'cpu/cpu.cfs_quota_us').is_file():
            quota = int((root / 'cpu/cpu.cfs_quota_us').read_text())
            if quota > 0 and quota < MAX_LIVE_GROUP * int((root / 'cpu/cpu.cfs_period_us').read_text()):
                return False
        status = record_health.read(cid)
        return not status['active'] or (status['valid'] and 0 <= C.now_ms() - status['last_write_ms'] <= 6000)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        return False


def _attach(cid, key, session, grouped=False):
    # Under _guard. A shared camera still costs just one decoder.
    worker = _workers.get(cid)
    if not worker:
        if not _available(cid, MAX_LIVE_GROUP if grouped else MAX_DECODERS):
            return None
        worker = _Decoder(cid, session)
        if grouped:
            worker.until = worker.started_at + 3
        try:
            worker.start()
        except RuntimeError:
            return None
        _workers[cid] = worker
    if key in worker.readers or worker.done:
        return None
    worker.readers.add(key)
    return worker


def _subscribe(cid, key, session=None):
    with _guard:
        if cid in _workers or not _group_burst(session):
            return _attach(cid, key, session)
        if _next_start.get(cid, 0) > time.monotonic():
            return None
    # Never hold the decoder pool lock across filesystem or database reads.
    extra = _group_headroom(cid)
    if not _owns(cid, session, key):
        return None
    with _guard:
        return _attach(cid, key, session, extra and _group_burst(session))


def _headers(handler):
    handler.close_connection = True
    handler.connection.settimeout(.55)
    handler.send_response(200)
    handler.send_header('Connection', 'close')
    handler.send_header('Cache-Control', 'private, no-store')
    handler.send_header('X-Accel-Buffering', 'no')
    handler.send_header('X-Content-Type-Options', 'nosniff')
    handler.send_header('Content-Type', 'application/octet-stream')
    handler.end_headers()


def serve(handler, cid, session, key):
    if not _owns(cid, session, key):
        return handler.send_error_json(404, 'Live view ended.')
    worker = _subscribe(cid, key, session)
    if not worker:
        return handler.send_error_json(503, 'Busy.')
    try:
        _headers(handler)
        prev = None
        while not worker.done and time.monotonic() < worker.until:
            pair = worker.read(prev)
            if not _owns(cid, session, key) or handler.session() is not session:
                break
            if pair is prev or not pair:
                continue
            prev = pair
            stamp, frame = pair
            if time.monotonic() - stamp < .25:
                handler.wfile.write(struct.pack('!I', len(frame)) + frame)
    except OSError:
        pass
    finally:
        with _guard:
            worker.readers.discard(key)


def recorded(handler, cid, fd, offset, duration, rate, *, lead_ms=0):
    """Match previews to playback, including a verified first-frame hold."""
    session = handler.session()
    if not session:
        return handler.send_error_json(401, 'Sign in again.')
    with _guard:
        if cid in _playing or not _available(cid):
            return handler.send_error_json(503, 'Busy.')
        _playing.add(cid)
    try:
        # Decode from just before the stalled keyframe. Select original
        # frames, never duplicate missing pictures to simulate progress.
        seek = max(0, offset-round(350+350*rate))
        # FFmpeg reads the untouched file and reports times relative to -ss.
        # Translate the input seek only. The filter, duration, bounds and
        # returned presentation times all stay on the player's timeline.
        input_seek = seek + lead_ms
        end = min(duration, offset+round(4700*min(rate, 1)))
        delay = max(.100, rate*.113)
        edge = f'{(offset-seek)/1000:.3f}+max(0,time(0)-{time.time():.3f}-0.075)*{rate:.1f}'
        filters = (f"select='gte(t,{edge})*"
                   f"(isnan(prev_selected_t)+gte(t-prev_selected_t,{delay:.3f}))',showinfo=checksum=0")
        cmd = [C.FFMPEG, '-nostdin', '-hide_banner', '-nostats', '-loglevel', 'info',
               '-filter_threads', '1', '-threads', '1', '-max_pixels', '9000000',
               '-ss', f'{input_seek/1000:.3f}', '-t', f'{(end-seek)/1000:.3f}',
               '-protocol_whitelist', 'file', '-f', 'mov', '-i', C.media_fd(fd),
               *_output(filters)]
        _headers(handler)
        start = time.monotonic()
        last = offset-1
        with closing(_decode(cmd, lambda: time.monotonic()-start < LIFETIME, fd=fd)) as pictures:
            for pts, image in pictures:
                at = seek+pts
                if not last < at < end:
                    break
                last = at
                # Limit read-ahead and discard late samples at the source.
                wait = (at-offset)/(1000*rate) - (time.monotonic()-start)
                if wait < -.170:
                    continue
                if wait > .65:
                    break
                if wait > .25:
                    time.sleep(wait-.25)
                if handler.session() is not session:
                    break
                handler.wfile.write(struct.pack('!II', len(image), at) + image)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    finally:
        with _guard:
            _playing.discard(cid)
