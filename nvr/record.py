"""One recording owner per camera. Each preview has its own bounded, lossy FIFO.

The primary writer never waits for a browser, a second camera connection or
the indexer. FFmpeg closes an individual staging file before reporting it over
CSV. Only complete MP4 fragments are published under a permanent name.
"""
from collections import deque
import fcntl
import math
import os
from pathlib import Path
import queue
import re
import secrets
import signal
import sqlite3
import stat
import struct
import subprocess
import threading
import time

from . import common as C, frame_time, native, record_health as health, writer_assets
from .live_tap import LiveTap, tap_output

LEGACY = re.compile(r'(\d{4})-(\d{2})-(\d{2})/(\d{2})/(\d{2})(\d{2})\.mp4$')
NAME = r'(\d{13})-([a-f0-9]{16})-(\d{8,})'
CLOSED = re.compile(NAME + r'\.mp4')
PART = re.compile(NAME + r'\.part')
_closed = queue.Queue(maxsize=256)
_writers = set()
_arrivals = {}
_recent_arrivals = {}
_writers_lock = threading.Lock()
# The segmenter and its child MP4 muxer each buffer packets while waiting
# for the other track. Bound both waits well below the recorder watchdog.
INTERLEAVE_US = '500000'
SEGMENT_STALL = 'Recording segment did not close'
FAST_SILENCE_MS = 4800
SILENT_INPUT = 'Camera timestamps or video frames stopped advancing'
RTP_MISSED = re.compile(r'RTP: missed ([1-9][0-9]{0,4}) packets?$')
# Only bounded decimal fields from our recording helper leave the reader.
# Address prefixes, camera responses and the original line are never saved.
_RX_PREFIX = r'^(?:\[(?:in#[0-9]+/)?rtsp @ (?:0x)?[0-9a-fA-F]+\] )?VeoVeo '
_RTP_FIELDS = ('packets', 'jumps', 'missing', 'reordered', 'duplicates', 'late', 'incomplete_idr')
_RTP_SAMPLE = re.compile(_RX_PREFIX + r'RX ([VA])' + r' ([0-9]{1,20})' * len(_RTP_FIELDS))
_RTP_GAP = re.compile(_RX_PREFIX + r'gap ([VA]) ([1-9][0-9]{0,4})')
_TRUNCATED_TAIL = re.compile(_RX_PREFIX + 'incomplete final H264 fragment')
_VIDEO_BOUNDARY = re.compile(_RX_PREFIX + r'(resync|clock change) V')
_PICTURE_TIME = re.compile(_RX_PREFIX + r'picture ([0-9]{13}) ([0-9a-f]{64})')


def input_failure(line):
    """Return only fixed diagnostic labels. FFmpeg errors can contain the camera URL."""
    message = line.lower()
    if '401 unauthorized' in message or '403 forbidden' in message:
        return 'Camera rejected access'
    if 'connection timed out' in message:
        return 'Camera connection timed out'
    if 'connection reset by peer' in message:
        return 'Camera connection reset'
    if 'connection refused' in message:
        return 'Camera connection refused'
    if 'network is unreachable' in message or 'no route to host' in message:
        return 'Camera network unreachable'
    if 'error opening input' in message or 'error during demuxing' in message:
        return 'Camera input failed'
    return ''


def _closed_on_time(path, expected_ms):
    """Corroborate a camera time only with its own freshly closed file."""
    try:
        meta = path.lstat()
    except OSError:
        return False
    return (stat.S_ISREG(meta.st_mode) and meta.st_nlink == 1 and meta.st_size > 0
            and abs(meta.st_mtime_ns // 1000000 - expected_ms) <= 1000)


def segment_start_ms(path):
    path = os.fspath(path)
    m = CLOSED.fullmatch(os.path.basename(path))
    if m:
        return int(m[1])
    # Existing 0.5 and older filenames were expressed in NAS local time.
    m = LEGACY.search(path.replace(os.sep, '/'))
    if not m:
        return None
    y, mo, d, h, mi, s = (int(x) for x in m.groups())
    return int(time.mktime((y, mo, d, h, mi, s, 0, 0, -1)) * 1000)


def clear_playlist(cam_id, quality, *, create=True):
    """Remove only our generated HLS files before a stream starts or switches."""
    live = C.live_dir(cam_id, quality)
    if create:
        os.makedirs(live, exist_ok=True)
    elif not os.path.isdir(live):
        return
    for item in os.listdir(live):
        if re.fullmatch(r'(?:index[.]m3u8|init[.]mp4|s[0-9]+[.](?:m4s|ts))(?:[.]tmp)?', item):
            try:
                os.remove(os.path.join(live, item))
            except FileNotFoundError:
                pass


def hls_output(cam_id, quality, *, isolated=False):
    live = C.live_dir(cam_id, quality)
    options = {
        'hls_time': '1', 'hls_list_size': '6', 'hls_delete_threshold': '4',
        'hls_flags': 'delete_segments+independent_segments+omit_endlist+temp_file+program_date_time',
        'hls_start_number_source': 'epoch', 'hls_segment_type': 'fmp4',
        'hls_fmp4_init_filename': 'init.mp4',
        'hls_segment_filename': os.path.join(live, 's%05d.m4s'),
    }
    if quality == 'picture':
        options.pop('hls_fmp4_init_filename')
        options.update(hls_segment_type='mpegts', hls_segment_filename=os.path.join(live, 's%05d.ts'))
    if isolated:
        # Only the live output may drop packets. FFmpeg's own FIFO thread
        # retries HLS output errors without reopening the recording input.
        def quote(value):
            return re.sub(r"([\\:'])", r'\\\1', value)
        args = ['-f', 'fifo', '-fifo_format', 'hls', '-queue_size', '96',
                '-drop_pkts_on_overflow', '1', '-restart_with_keyframe', '1',
                '-attempt_recovery', '1', '-recover_any_error', '1', '-recovery_wait_time', '2',
                '-format_opts', ':'.join(k + '=' + quote(v) for k, v in options.items())]
    else:
        args = ['-f', 'hls']
        for key, value in options.items():
            args += ['-' + key, value]
    return args + [os.path.join(live, 'index.m3u8')]


def fresh_playlist(cam_id, quality='main'):
    try:
        path = os.path.join(C.live_dir(cam_id, quality), 'index.m3u8')
        return 0 <= time.time() - os.path.getmtime(path) < 15
    except OSError:
        return False


def _retire_arrivals(key):
    # Called with _writers_lock after the tap has closed. The indexer may
    # pick up a final file by directory scan or from the queue after exit.
    stamps = _arrivals.pop(key, None)
    if not stamps:
        return
    now = time.monotonic()
    while _recent_arrivals:
        first = next(iter(_recent_arrivals))
        if len(_recent_arrivals) < 128 and _recent_arrivals[first][0] > now:
            break
        del _recent_arrivals[first]
    # Only picture fingerprints and arrival times, never encoded frames.
    limit = 512 if len(key) == 3 else 128
    _recent_arrivals[key] = now + 120, tuple(stamps)[-limit:], getattr(stamps, 'clock', None)


def _arrival_snapshot(key):
    with _writers_lock:
        if key in _arrivals:
            stamps = _arrivals[key]
            # Take this reference first. A simultaneous loss can retire it
            # but can never commit an old anchor into the new clock.
            clock = getattr(stamps, 'clock', None)
            return list(stamps), clock
        saved = _recent_arrivals.get(key)
        if saved and saved[0] > time.monotonic():
            return list(saved[1]), saved[2]
        _recent_arrivals.pop(key, None)
        return [], None


def _arrival_samples(key):
    return _arrival_snapshot(key)[0]


def end_process(proc, *, stalled_input=False, group_stop=False):
    if not proc or proc.poll() is not None:
        return
    if group_stop:
        # The packaged Linux supervisor sends TERM to the whole group.
        # The first signal lets the network reader finish one open picture.
        # A second signal during this window also interrupts the muxer.
        try:
            proc.wait(timeout=.4)
            return
        except subprocess.TimeoutExpired:
            if proc.poll() is not None:
                return
    proc.terminate()
    if stalled_input:
        # FFmpeg 5's input interrupt callback needs two termination
        # requests after initialization. Give it time to finish normally
        # first. Then wake a blocked RTSP read, keeping the original
        # four-second grace period for the MP4 trailer.
        try:
            proc.wait(timeout=.5)
            return
        except subprocess.TimeoutExpired:
            if proc.poll() is not None:
                return
            proc.terminate()
    try:
        proc.wait(timeout=3.5 if stalled_input else (3.6 if group_stop else 4))
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def complete_prefix(path, previous=0):
    """Read only MP4 box headers, never media payload or an untrusted box size.

    Require a movie header and at least one completed fragment. A power loss
    may leave part of a final moof or mdat, not safe to expose to the player.
    """
    with open(path, 'rb', buffering=0) as file:
        size = os.fstat(file.fileno()).st_size
        offset = last = previous if previous <= size else 0
        movie = bool(last)
        fragment = False
        while offset + 8 <= size:
            file.seek(offset)
            header = file.read(8)
            if len(header) < 8:
                break
            length, kind = struct.unpack('>I4s', header)
            if length == 1:
                large = file.read(8)
                if len(large) < 8:
                    break
                length, = struct.unpack('>Q', large)
                if length < 16:
                    break
            if length < 8 or offset + length > size:
                break
            if offset == 0 and kind != b'ftyp':
                break
            if kind == b'moov':
                movie = True
            elif kind == b'moof':
                fragment = movie
            elif kind == b'mdat' and fragment and length > 8:
                last = offset + length
                fragment = False
            elif kind == b'mfra' and last and not fragment:
                last = offset + length
            offset += length
        return last


def safe_folder(directory):
    root = Path(C.recording_root())
    # Never recreate a detached root or follow a redirected camera directory.
    if not root.is_dir() or root.is_symlink():
        raise OSError('recording root unavailable')
    target = root
    for part in directory.relative_to(root).parts:
        if part == '..':
            raise OSError('invalid folder')
        target /= part
        target.mkdir(exist_ok=True)
        if target.is_symlink() or not target.is_dir():
            raise OSError('invalid recording folder')
    return directory


def finish_segment(cam_id, path, start_ms=None):
    """Called only after FFmpeg closes the file or by orphan recovery."""
    match = PART.fullmatch(path.name)
    if not match or path.is_symlink() or not C.root_ok(path):
        raise ValueError('unexpected staging file')
    length = complete_prefix(path)
    if not length:
        raise ValueError('no complete video fragment')
    with path.open('rb+') as file:
        st = os.fstat(file.fileno())
        if st.st_nlink != 1 or not stat.S_ISREG(st.st_mode):
            raise ValueError('unexpected recording link')
        if st.st_size > length:
            # A torn final fragment cannot be decoded. Keep the intact prefix.
            file.truncate(length)
            os.utime(file.fileno(), ns=(st.st_atime_ns, st.st_mtime_ns))
            C.log(cam_id, 'Recovered complete fragments from an interrupted recording', path.name, 'warn')
        os.fsync(file.fileno())
    if start_ms is None:
        # Orphan recovery has no CSV close report. Probe only the intact
        # prefix and retain the original modification time across retries.
        start_ms = max(int(match[1]), st.st_mtime_ns // 1000000 - movie_duration(path))
    base = safe_folder(Path(C.cam_dir(cam_id)) / time.strftime('%Y-%m-%d/%H', time.localtime(start_ms / 1000)))
    dest = base / ('%013d-%s-%s.mp4' % (start_ms, match[2], match[3]))
    if os.path.lexists(dest):
        raise FileExistsError(dest)
    path.rename(dest)
    # A rename survives a power cut only after both parent directories are
    # committed. Not every mounted filesystem supports directory fsync.
    for directory in (dest.parent, path.parent):
        try:
            fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        except OSError:
            # The closed file is still available for verification/indexing.
            break
    return dest


def storage_ready():
    root = C.recording_root()
    try:
        flags = os.statvfs(root)
        return bool(os.path.isdir(root) and not os.path.islink(root)
                    and not (flags.f_flag & os.ST_RDONLY) and flags.f_bavail > 0
                    and os.access(root, os.W_OK))
    except OSError:
        return False


class Recorder(threading.Thread):
    role = 'recorder'

    def __init__(self, cam, service_stop=None):
        super().__init__(daemon=True, name='rec-' + cam['id'])
        self.cam_id = cam['id']
        self.stop_flag = threading.Event()
        self.service_stop = service_stop or threading.Event()
        self.proc = None
        self.tap = None
        self.input_times = None
        self.gap_id = None
        self.gap_start = self.gap_end = None
        self.state = ''
        self.saved_state = ''
        self.stats = health.read(self.cam_id)
        self.stats.update(active=bool(cam['recording']), valid=False)
        self.clock_segments = self.stats['last_error'] == SEGMENT_STALL
        self.recovering_since = None
        self.prefix = None
        self.pending = None
        self.epoch = 0
        self.stalled_tail = None
        self.system_writer = False
        self.last_progress = 0
        self.regular_reports = 0
        self.frames = 0
        self.input_issue = ''
        self.arrival_clock = False
        self.clock_check_at = 0
        self.reset_reception()

    def reset_reception(self):
        """Counters in an RX report start at zero on each camera connection."""
        self.stats.pop('rtp_video', None)
        self.stats.pop('rtp_audio', None)
        self.stats.pop('rtp_audio_idle_ms', None)
        self.last_audio_input = None
        self.stalled_end_ms = None
        self.partial_tail_seen = False
        self.last_video_input = self.last_input_block = None
        self.regular_input = 0

    def reception(self, report):
        kind = 'rtp_video' if report[1] == 'V' else 'rtp_audio'
        counters = dict(zip(_RTP_FIELDS, map(int, report.groups()[1:])))
        prev = self.stats.get(kind, {})
        if (counters['packets'] <= prev.get('packets', 0)
                or any(v >= 2 ** 64 or v < prev.get(k, 0) for k, v in counters.items())):
            return
        if (kind == 'rtp_video' and isinstance(self.input_times, frame_time.InputTimes)
                and any(counters[k] > prev.get(k, 0) for k in ('missing', 'incomplete_idr'))):
            self.input_times.discontinuity()
        self.stats[kind] = counters
        now = time.monotonic()
        if kind == 'rtp_audio':
            self.last_audio_input = now
            self.stats['rtp_audio_idle_ms'] = 0
        else:
            # No new source of retries. Report stopped packet delivery only
            # after this connection has demonstrably carried audio. A quiet
            # microphone still produces packets on many cameras.
            if self.last_audio_input is not None:
                self.stats['rtp_audio_idle_ms'] = max(0, int((now-self.last_audio_input) * 1000))
            if self.last_video_input is not None:
                elapsed = now - self.last_video_input
                if elapsed > 2.6:
                    self.regular_input = 0
                elif elapsed >= .35:
                    self.regular_input = min(8, self.regular_input + 1)
            self.last_video_input = now

    def cam(self):
        return C.db().execute('SELECT * FROM cameras WHERE id=?', (self.cam_id,)).fetchone()

    def build_cmd(self, cam, recording=None, *, tap_fd=None):
        if recording is None:
            recording = bool(cam['recording'])
        url, _ = C.cam_urls(cam)
        try:
            clear_playlist(self.cam_id, 'main')
        except OSError:
            if not recording:
                raise
            C.log(self.cam_id, 'Main preview temporarily unavailable', '', 'warn')
        inputs = C.input_args(url)
        self.stats['arrival_clock'] = False
        if (recording and cam['video_codec'] == 'h264' and url.startswith(('rtsp://', 'rtsps://'))
                and '-use_wallclock_as_timestamps' in inputs):
            # Only replace a demonstrably unstable source clock. Keep real
            # packet arrival gaps and stream-copy both tracks. Never switch
            # clocks in a running writer or restart it to apply this choice.
            if not self.arrival_clock and time.monotonic() >= self.clock_check_at:
                from . import record_check
                self.clock_check_at = time.monotonic() + 60
                self.arrival_clock = record_check.needs_arrival_clock(self.cam_id)
            if self.arrival_clock:
                inputs[inputs.index('-use_wallclock_as_timestamps') + 1] = '1'
                self.stats['arrival_clock'] = True
        # With a single input FFmpeg 5 reads RTSP on the muxing thread.
        # Drain bursts of large IDRs independently of disk and audio work.
        # The small RTP queue also makes gaps in interleaved RTP visible
        # before either output. In-order packets bypass it entirely.
        observe = (recording and cam['video_codec'] in ('h264', 'avc')
                   and '-rtsp_transport' in inputs and 'tcp' in inputs)
        self.stats['rtp_monitor'] = observe
        if observe:
            inputs = ['-thread_queue_size', '128', '-reorder_queue_size', '2'] + inputs
        cmd = [C.FFMPEG, '-hide_banner', '-loglevel', 'warning' if observe else 'error',
               '-nostats', '-stats_period', '1',
               '-progress', 'pipe:2'] + inputs
        tracks = ['-map', '0:v:0', '-c:v', 'copy']
        if cam['video_codec'] == 'hevc':
            tracks += ['-tag:v', 'hvc1']
        acodec = (cam['audio_codec'] or '').lower()
        self.stats['drain_writer'] = bool(observe and (native.BUNDLED or
            (not self.system_writer and writer_assets.supported(url, acodec if cam['audio'] else ''))))
        if cam['audio'] and acodec:
            tracks += ['-map', '0:a:0?']
            tracks += ['-c:a', 'copy'] if acodec == 'aac' else ['-c:a', 'aac', '-b:a', '64k']
        if recording:
            folder = safe_folder(Path(C.cam_dir(self.cam_id)) / '.incoming')
            self.prefix = '%013d-%s-' % (C.now_ms(), secrets.token_hex(8))
            self.pending = folder / (self.prefix + '00000000.part')
            pattern = os.fspath(folder).replace('%', '%%') + '/' + self.prefix + '%08d.part'
            # If the camera's media clock previously failed to reach the
            # segment boundary, cut at the next keyframe after each NAS
            # clock boundary instead. Never rewrite packet timestamps.
            clock = self.clock_segments and url.startswith(('rtsp://', 'rtsps://'))
            cmd += tracks + [
                *(['-metadata', 'comment=VeoVeo-arr-v1'] if self.stats['arrival_clock'] else []),
                '-max_interleave_delta', INTERLEAVE_US,
                '-f', 'segment', '-segment_time', str(C.SEGMENT_SECONDS), '-reset_timestamps', '1',
                *(['-segment_atclocktime', '1'] if clock else []),
                '-segment_format', 'mp4', '-segment_list_type', 'csv', '-segment_list', 'pipe:1',
                '-segment_format_options', 'movflags=+frag_keyframe+empty_moov+default_base_moof:flush_packets=1:'
                'max_interleave_delta=' + INTERLEAVE_US,
                pattern,
            ]
        # Keep Safari on the same MPEG-TS stream when the viewer unmutes.
        # Only this preview normalizes the camera audio to a stable AAC clock.
        picture = (cam['video_codec'] or '').lower() in ('h264', 'avc')
        try:
            clear_playlist(self.cam_id, 'picture', create=picture)
        except OSError:
            picture = False
        if picture:
            if tap_fd is not None:
                cmd += tracks + tap_output(tap_fd, bool(cam['audio'] and acodec))
            cmd += ['-map', '0:v:0', '-c:v', 'copy', '-bsf:v', 'h264_mp4toannexb']
            if cam['audio'] and acodec:
                cmd += ['-map', '0:a:0?', '-af', 'aresample=48000:async=1000',
                        '-c:a', 'aac', '-profile:a', 'aac_low', '-ac', '2', '-b:a', '96k']
            else:
                cmd += ['-an']
            cmd += hls_output(self.cam_id, 'picture', isolated=True)
        # Stale-process cleanup identifies this exact final output.
        return cmd + tracks + hls_output(self.cam_id, 'main', isolated=recording)

    def open_gap(self, at=None):
        self.gap_end = None
        if not self.gap_id:
            self.gap_start = self.gap_start or at or C.now_ms()

    def close_gap(self, at):
        self.gap_end = self.gap_end or at

    def flush_gap(self):
        """A busy database can delay diagnostics, never the recording input."""
        if self.gap_start:
            db = C.db()
            row = db.execute('SELECT id FROM gaps WHERE cam=? AND end_ms IS NULL ORDER BY id DESC LIMIT 1',
                             (self.cam_id,)).fetchone()
            self.gap_id = row['id'] if row else db.execute(
                'INSERT INTO gaps(cam,start_ms) VALUES (?,?)', (self.cam_id, self.gap_start)).lastrowid
            self.gap_start = None
        if self.gap_end:
            db = C.db()
            db.execute('UPDATE gaps SET end_ms=? WHERE cam=? AND end_ms IS NULL', (self.gap_end, self.cam_id))
            db.execute('DELETE FROM gaps WHERE cam=? AND end_ms-start_ms<3000', (self.cam_id,))
            self.gap_id = self.gap_end = None

    def publish(self, state, detail=''):
        if detail:
            self.stats['last_error'] = detail
        if state == 'recording' and self.recovering_since is not None:
            self.stats['last_recovery_ms'] = max(1, round((time.monotonic() - self.recovering_since) * 1000))
            self.recovering_since = None
        self.stats.update(valid=state == 'recording', state=state)
        # Gap detection must see the actual writer state even if the
        # database is busy. Retry an unsaved transition on the next pulse.
        self.state = state
        try:
            self.flush_gap()
            if state != self.saved_state:
                C.set_worker_state(self.cam_id, self.role, state, detail)
                self.saved_state = state
            health.publish(self.cam_id, self.stats)
        except sqlite3.OperationalError:
            # Health samples expire. Never abort the MP4 writer just because
            # another service temporarily owns the configuration database.
            self.stats['last_error'] = 'Recorder status write delayed'

    def run(self):
        try:
            # Heartbeats must not block the reader for the general 15 s DB timeout.
            C.db().execute('PRAGMA busy_timeout=500')
            self.supervise()
        finally:
            try:
                self.stats['pending_bytes'] = 0
                self.publish('stopped')
            finally:
                C.close_db()

    def supervise(self):
        backoff = 1
        lost_at = None
        tap_enabled = True
        tap_start_failures = 0
        last = self.stats['last_write_ms']
        if last and C.now_ms() - last > 3000:
            self.open_gap(last)
        while not (self.stop_flag.is_set() or self.service_stop.is_set()):
            cam = self.cam()
            if not cam or not cam['enabled']:
                break
            recording = bool(cam['recording'])
            blocked = recording and not storage_ready()
            if not recording or blocked:
                self.open_gap()
            self.prefix = self.pending = self.proc = None
            self.buffers = {}
            self.frames = 0
            self.input_issue = ''
            self.reset_reception()
            self.verified = False
            started = time.monotonic()
            reason = 'Video connection ended'
            tap = None
            try:
                if tap_enabled and (cam['video_codec'] or '').lower() in ('h264', 'avc'):
                    tap = LiveTap.open(self.cam_id)
                cmd = self.build_cmd(cam, recording and not blocked, tap_fd=tap.write_fd if tap else None)
                with _writers_lock:
                    if self.prefix:
                        _writers.add(self.prefix)
                        identity = self.prefix.split('-')[1]
                        if tap:
                            _arrivals[self.cam_id,identity] = tap.arrivals
                        if self.stats.get('drain_writer'):
                            self.input_times = (deque(maxlen=512) if self.arrival_clock
                                                else frame_time.InputTimes())
                            _arrivals[self.cam_id,identity,'input'] = self.input_times
                self.stats.update(started_ms=C.now_ms(), pending_bytes=0, fps=0, bitrate_bps=0)
                self.publish('blocked' if blocked else 'starting',
                             'Recording folder unavailable' if blocked else '')
                # Only the dedicated RTSP writer can opt into input-only
                # shutdown. Unmodified copies of FFmpeg ignore this hint.
                env = dict(os.environ, VEOVEO_RTSP_DRAIN='1') if self.stats.get('rtp_monitor') else None
                if env and self.stats.get('drain_writer'):
                    env['VEOVEO_RTSP_BURST'] = '1'
                    if self.input_times is not None:
                        env['VEOVEO_PICTURE_CLOCK'] = '1'
                    if not native.BUNDLED:
                        env['VEOVEO_USE_WRITER'] = '1'
                self.proc = C.spawn(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0,
                                    pass_fds=(tap.write_fd,) if tap else (), env=env)
                if tap:
                    tap.handed_off()
                    self.tap = tap
                reason = self.watchdog(recording, blocked)
            except Exception as exc:
                reason = 'Recording folder unavailable' if not storage_ready() else 'Writer failed (' + type(exc).__name__ + ')'
            finally:
                ended = time.monotonic()
                ended_ms = C.now_ms()
                if self.proc:
                    if (reason == SILENT_INPUT
                            and self.verified and self.stats.get('rtp_monitor')
                            and not self.stop_flag.is_set() and not self.service_stop.is_set()):
                        # The last progress messages generated during shutdown
                        # can arrive several seconds after capture. Keep the
                        # last pre-stop evidence for this exact part only.
                        self.stalled_tail = (self.pending, self.epoch, self.stats['last_frame_ms'])
                        end_process(self.proc, stalled_input=True)
                    elif (self.service_stop.is_set() and self.stats.get('drain_writer')
                          and not native.BUNDLED):
                        end_process(self.proc, group_stop=True)
                    else:
                        end_process(self.proc)
                if tap:
                    self.tap = None
                    tap.close()
                if self.proc:
                    try:
                        self.drain_reports()
                    except (OSError, ValueError):
                        pass  # The independent orphan scan will retry.
                    finally:
                        self.stalled_tail = None
                    self.proc.stdout.close()
                    self.proc.stderr.close()
                with _writers_lock:
                    _writers.discard(self.prefix)
                    if self.prefix:
                        identity = self.prefix.split('-')[1]
                        _retire_arrivals((self.cam_id, identity))
                        _retire_arrivals((self.cam_id, identity, 'input'))
                    self.input_times = None
                try:
                    clear_playlist(self.cam_id, 'picture', create=False)
                except OSError:
                    pass
            if self.stop_flag.is_set() or self.service_stop.is_set():
                break
            if reason == 'Video connection ended' and self.input_issue and ended - self.issue_at < 5:
                reason = self.input_issue
            if reason == SEGMENT_STALL:
                self.clock_segments = True
            # Fall back on startup failure with an unsupported optional output.
            # A transient input outage must not permanently disable the shared
            # live feed or send later viewers directly to the camera.
            startup_error = not self.proc or (reason == 'Video connection ended' and self.proc.returncode)
            if (self.stats.get('drain_writer') and not native.BUNDLED and not self.verified and not self.input_issue
                    and (startup_error or reason == SILENT_INPUT)):
                # Prefer the full codec set on the next connection. The
                # recording does not depend on optional component support.
                self.system_writer = True
            # Some cameras close without an RTSP error just as we connect.
            # Retry once before blaming the optional live output. Still drop
            # it promptly on repeated failures so recording takes priority.
            if tap and self.proc is None:
                # The process itself failed to launch with the extra file
                # descriptor. No camera connection could have been made.
                tap_start_failures = 2
            elif tap and not self.frames and startup_error and not self.input_issue:
                tap_start_failures += 1
            else:
                tap_start_failures = 0
            tap_enabled = tap_start_failures < 2
            if recording:
                self.open_gap(self.stalled_end_ms or self.stats['last_write_ms'] or C.now_ms())
                if self.recovering_since is None:
                    self.recovering_since = ended
            if (self.arrival_clock and not self.verified and not self.input_issue and
                    (self.frames or reason == 'Writer failed (ValueError)')):
                # Packets arrived but the new clock could not produce a valid
                # fragment. Fall back on the next attempt for this worker.
                self.arrival_clock = False
                self.clock_check_at = math.inf
            established = self.verified and self.state in ('recording', 'interrupted') and ended - started >= 5
            if established:
                lost_at = ended
            self.stats['reconnects'] += 1
            self.stats.update(last_reconnect_ms=ended_ms, last_recovery_ms=0)
            self.publish('blocked' if recording and not storage_ready() else 'reconnecting', reason)
            C.log(cam['name'], 'Restarting camera writer', reason, 'warn')
            if self.verified:
                backoff = .25
            elif not blocked and ended - started >= 5 and reason in (
                    SILENT_INPUT,
                    'Camera connection timed out', 'Video connection ended'):
                # A timed-out read already spent seconds waiting on the
                # camera. Don't add up to 30 s before trying again. Keep
                # exponential backoff for immediate refusals or bad access.
                backoff = .5
            elif not blocked and lost_at is not None and ended - lost_at < 120 and reason in (
                    'Video connection ended', 'Camera connection reset',
                    'Camera connection timed out', 'Camera connection refused', 'Camera input failed'):
                # Outages are often brief. Use the actual time since the
                # working session ended, including slow handshakes. Keep
                # retries quick at first, then space them out while the
                # camera reboots. From 45 s to two minutes, allow one
                # attempt every six seconds before backing off again.
                # Startup, access and storage errors never opt in.
                age = ended - lost_at
                ceiling = 1 if age < 5 else 3 if age < 10 else 4 if age < 45 else 6
                backoff = min(backoff, ceiling)
            # A clean EOF already released the input. Skip just the first
            # sleep, preserving the next retry's nonzero backoff.
            clean_end = established and reason == 'Video connection ended' and self.proc.returncode == 0
            # For a confirmed input loss the old process has already exited
            # and released its camera slot. Keep backoff on subsequent
            # failures, including authentication and disk errors.
            input_lost = (established and self.regular_input >= 5
                          and reason in (SILENT_INPUT, 'Camera connection reset', 'Camera connection timed out')
                          and self.proc.returncode is not None)
            self.stop_flag.wait(0 if clean_end or input_lost else backoff)
            backoff = min(backoff * 2, 30)

    def _tail_progress_ms(self, reported_ms):
        """A recent, pre-shutdown picture for this part of this session only."""
        if self.stalled_tail:
            path, epoch, last_frame = self.stalled_tail
            if (path == self.pending and self.epoch == epoch and epoch > 0
                    and last_frame >= self.stats['started_ms'] > 0
                    and FAST_SILENCE_MS <= reported_ms - last_frame <= health.FRAME_MS + 5000):
                return last_frame
        return None

    def _tail_clock_matches(self, expected_ms, reported_ms):
        """Only corroborated progress may override the file clock safeguard."""
        progress = self._tail_progress_ms(reported_ms)
        return progress is not None and abs(expected_ms - progress) <= 2500

    def complete(self, line):
        name, begin, end = line.split(',')
        if (not self.pending or self.pending.name != name or not math.isfinite(float(begin))
                or not math.isfinite(float(end)) or float(end) <= float(begin)):
            raise ValueError('unexpected completion')
        end_ms = round(float(end) * 1000)
        expected_ms = self.epoch + end_ms
        reported_ms = C.now_ms()
        # Capture the evidence before a drifting media clock can be rebased.
        # A late disk flush proves a write, not a new picture.
        progress_ms = self._tail_progress_ms(reported_ms)
        matched = self._tail_clock_matches(expected_ms, reported_ms)
        delay = reported_ms - expected_ms
        if abs(delay) > 5000:
            # A delayed CSV read can contain multiple on-time closes. Keep
            # the existing clock only when this file confirms it. A real
            # input delay, unreadable timestamp or forward jump still rebases.
            if not (delay > 0 and self.epoch and (matched or _closed_on_time(self.pending, expected_ms))):
                self.epoch = reported_ms - end_ms
        start_ms = max(self.epoch + round(float(begin) * 1000), self.last_start + 1)
        path = finish_segment(self.cam_id, self.pending, start_ms)
        # Prefer an aligned media boundary. When the timestamps disagree,
        # report the observed silence independently of the segment label.
        self.stalled_end_ms = expected_ms if matched and delay >= 0 else progress_ms
        self.last_start = start_ms
        self.note_write(path.stat().st_size, path)
        self.pending = self.pending.parent / (
            self.prefix + '%08d.part' % (int(PART.fullmatch(name)[3]) + 1))
        self.fragment = self.stats['pending_bytes'] = 0
        self.last_close = time.monotonic()
        try:
            _closed.put_nowait((self.cam_id, path))
        except queue.Full:
            # The indexer's regular directory pass will find this closed file.
            pass

    def note_write(self, length, path):
        now = time.monotonic()
        if not self.verified and now >= self.next_verify:
            try:
                # Once per writer session, verify the actual track, dimensions
                # and positive duration before ever declaring this camera REC.
                self.verified = movie_duration(path, timeout=3) > 0
            except (OSError, RuntimeError, subprocess.TimeoutExpired, KeyError, ValueError):
                self.next_verify = now + 3
        advanced = length > self.fragment
        self.byte_count += length - self.fragment
        self.fragment = length
        if self.verified:
            self.last_write = now
            self.stats['last_write_ms'] = self.stats['last_validated_ms'] = C.now_ms()
            # FFmpeg's aggregate out_time_us can freeze on a missing audio
            # packet while video continues. Accept independent evidence from
            # a new complete MP4 fragment AND an advancing video counter.
            # Credit the time of that frame, never the later disk flush.
            if advanced and self.frame_report > self.last_progress:
                self.credit_video()
        if now - self.rate_start >= 3:
            self.stats['bitrate_bps'] = round(self.byte_count * 8 / (now - self.rate_start))
            self.rate_start = now
            self.byte_count = 0

    def credit_video(self):
        # Both the media clock and a complete fragment may confirm video.
        # Count a frame report only once, even if both arrive in one poll.
        span = self.frame_report - self.last_progress
        if span > 2.6:
            self.regular_reports = 0
        elif span >= .35:
            self.regular_reports = min(8, self.regular_reports + 1)
        self.last_progress = self.frame_report
        self.stats['last_frame_ms'] = self.frame_report_ms

    def progress(self, line):
        key, _, value = line.partition('=')
        if key == 'frame' and value.strip().isdigit():
            frames = int(value)
            if frames > self.frames:
                self.frame_report = time.monotonic()
                self.frame_report_ms = C.now_ms()
            self.frames = frames
        # FFmpeg can report an audio clock or zero timestamp before its
        # first video frame. Preserve the startup deadline until video arrives.
        if key == 'out_time_us' and self.frames > 0 and value.strip().isdigit():
            timestamp = int(value)
            # A timestamp jump must not force a healthy writer to catch up
            # to an old high-water mark. Require a subsequent increase in
            # both frame count and media time before refreshing liveness.
            if timestamp < self.last_pts and self.frames > self.last_frames:
                self.last_frames, self.last_pts = self.frames, timestamp
                return
            if timestamp > self.last_pts and self.frames > self.last_frames:
                if not self.epoch:
                    self.epoch = max(self.stats['started_ms'], C.now_ms() - timestamp // 1000)
                # Elapsed media time avoids poll-interval jitter and remains
                # meaningful if the scheduler delivers two reports at once.
                if self.last_pts >= 0 and timestamp - self.last_pts >= 250000:
                    self.stats['fps'] = round((self.frames - self.last_frames) * 1000000 /
                                              (timestamp - self.last_pts), 1)
                self.credit_video()
                self.last_frames, self.last_pts = self.frames, timestamp
        elif not key.isidentifier():
            # The RTSP demuxer reports both audio and video here. A gap
            # does not establish a damaged video frame or a broken writer.
            # Never persist FFmpeg text, which can contain access details.
            if self.stats.get('rtp_monitor'):
                picture = _PICTURE_TIME.fullmatch(line)
                if picture:
                    # A short-lived match key, never a persisted diagnostic.
                    # Do not pass unchecked input to a decoder or to logs.
                    wall = int(picture[1])
                    if self.input_times is not None and -100 <= C.now_ms() - wall <= 5000:
                        self.input_times.append((bytes.fromhex(picture[2]), wall))
                    return
                boundary = _VIDEO_BOUNDARY.fullmatch(line)
                if boundary:
                    if isinstance(self.input_times, frame_time.InputTimes):
                        self.input_times.discontinuity()
                    # Record the action. Neither a new sequence nor a clock
                    # discontinuity tells us how many packets went missing.
                    counter = 'video_resyncs' if boundary[1] == 'resync' else 'video_clock_changes'
                    self.stats[counter] = self.stats.get(counter, 0) + 1
                    return
                if _TRUNCATED_TAIL.fullmatch(line):
                    # A disconnect in the middle of a slice does not tell us
                    # how many packets were lost. Count that close only once.
                    if not self.partial_tail_seen:
                        self.partial_tail_seen = True
                        self.stats['incomplete_tails'] = self.stats.get('incomplete_tails', 0) + 1
                    return
                sample = _RTP_SAMPLE.fullmatch(line)
                if sample:
                    self.reception(sample)
                    return
                gap = _RTP_GAP.fullmatch(line)
                missing = RTP_MISSED.search(line)
                if missing or gap:
                    count = int(gap[2] if gap else missing[1])
                    self.stats['rtp_missing'] = self.stats.get('rtp_missing', 0) + count
                    self.stats['rtp_last_missing_ms'] = C.now_ms()
                    # The stock helper cannot distinguish the tracks. Be
                    # conservative there, but keep a known good group for
                    # new viewers when only an audio packet was missing.
                    if not gap or gap[1] == 'V':
                        if isinstance(self.input_times, frame_time.InputTimes):
                            self.input_times.discontinuity()
                        if self.tap:
                            self.tap.discontinuity()
                    return
                if 'Thread message queue blocking' in line:
                    self.last_input_block = time.monotonic()
                    self.stats['input_blocked_ms'] = C.now_ms()
                    return
            issue = input_failure(line)
            if issue:
                # FFmpeg often follows a specific network or access error
                # with a generic summary. Don't lose the cause or extend it.
                now = time.monotonic()
                if issue == 'Camera input failed' and self.input_issue and now - self.issue_at < 5:
                    return
                self.input_issue = issue
                self.issue_at = now

    def drain_reports(self):
        """Drain only fixed FFmpeg reports. Never wait for a line or a live viewer."""
        def drain(pipe, consume):
            if pipe not in self.buffers:
                return False  # Startup failed before this descriptor became nonblocking.
            raw = pipe.read(65536)
            if raw:
                lines = (self.buffers[pipe] + raw).split(b'\n')
                self.buffers[pipe] = lines.pop()[-4096:]
                for line in lines:
                    consume(line.decode('ascii', 'ignore').strip())
                return bool(lines)
            return False

        drain(self.proc.stderr, self.progress)
        if drain(self.proc.stdout, self.complete):
            # A close can spend seconds syncing the MP4 to disk. Check once
            # for newer frames before the watchdog acts on the pre-sync age.
            drain(self.proc.stderr, self.progress)

    def check_video_during_audio_gap(self, now):
        # With a missing audio channel FFmpeg's aggregate clock can stop
        # until the next complete fragment, even across the silence limit
        # on a long GOP. Require new input AND new video output, both fresh.
        # A stream with frozen video, a delayed poll and unverified or stale
        # files still have the normal restart and disk deadlines.
        if (self.verified and self.stats.get('rtp_monitor')
                and self.last_audio_input is not None
                and self.stats.get('rtp_audio_idle_ms', 0) >= 3000
                and self.stats.get('fps', 0) >= 5
                and self.last_video_input is not None
                and min(self.frame_report, self.last_video_input) > self.last_progress
                and now - min(self.frame_report, self.last_video_input) < 2
                and now - self.last_write < 15):
            self.credit_video()

    def silence_limit(self):
        if not self.verified:
            return 15
        # Allow transient dropouts, a pair of long keyframe intervals and
        # a late progress poll. Retain the conservative threshold during
        # startup and for irregular, low-rate or unsupported streams.
        if self.stats.get('rtp_monitor') and self.regular_reports >= 5:
            # A second, independent signal comes directly from video RTP,
            # before decoding or disk writes. Act earlier only when BOTH
            # signals have gone quiet on a proven, regular connection.
            # A broken keyframe with packets still arriving is not an outage.
            now = time.monotonic()
            if (self.regular_input >= 5 and self.last_video_input is not None
                    and self.stats.get('fps', 0) >= 10
                    and now - self.last_video_input >= 4.5
                    and now - self.frame_report >= 4.5
                    and (self.last_input_block is None or now - self.last_input_block > 15)):
                return FAST_SILENCE_MS / 1000
            return 7.2
        return health.FRAME_MS / 1000

    def watchdog(self, recording, blocked):
        start = time.monotonic()
        self.last_progress = self.last_write = self.last_close = self.rate_start = start
        self.frame_report = self.frame_report_ms = 0
        self.regular_reports = 0
        self.last_pts, self.last_frames = -1, 0
        self.frames = self.fragment = self.byte_count = self.epoch = self.last_start = 0
        self.verified, self.next_verify = False, 0
        self.buffers = {}
        for p in (self.proc.stderr, self.proc.stdout):
            os.set_blocking(p.fileno(), False)
            self.buffers[p] = b''
        heartbeat = 0
        announced = False
        while self.proc.poll() is None and not self.stop_flag.wait(.4):
            was_verified = self.verified
            self.drain_reports()
            now = time.monotonic()
            self.check_video_during_audio_gap(now)
            if blocked and storage_ready():
                return 'Recording storage recovered'
            if self.pending:
                if now - self.last_close > C.SEGMENT_SECONDS + 30:
                    return SEGMENT_STALL
                try:
                    size = self.pending.stat().st_size
                    if size > self.stats['pending_bytes']:
                        self.stats['pending_bytes'] = size
                        length = complete_prefix(self.pending, self.fragment)
                        if length > self.fragment:
                            self.note_write(length, self.pending)
                except FileNotFoundError:
                    if not self.pending.parent.is_dir():
                        return 'Recording storage disappeared'
                # Recheck the file before acting on a delayed watchdog poll.
                if now - self.last_write > 24:
                    return 'Recording file stopped advancing'
            # Let the low-cost substream start once the recording input
            # owns a session, without waiting for a complete HLS segment.
            # Report the first verified fragment without another heartbeat delay.
            if now - heartbeat >= 2 or (self.frames and not announced) or (self.verified and not was_verified):
                announced = self.frames > 0
                if self.pending and not storage_ready():
                    return 'Recording storage unavailable'
                if self.prefix:
                    try:
                        os.makedirs(C.live_dir(self.cam_id, 'main'), exist_ok=True)
                    except OSError:
                        pass
                moving = self.frames > 0 and self.last_progress > start and now - self.last_progress < 8
                writing = self.last_write > start and now - self.last_write < 16
                if moving and writing:
                    if self.state != 'recording':
                        self.close_gap(C.now_ms() if self.state == 'interrupted'
                                       else max(self.epoch, self.stats['started_ms']))
                    self.publish('recording')
                elif blocked:
                    self.publish('blocked', 'Recording folder unavailable')
                elif moving and not recording:
                    self.publish('streaming')
                elif self.state == 'recording':
                    self.publish('interrupted', 'Recording progress stalled')
                    self.open_gap(self.stats['last_write_ms'])
                else:
                    self.publish(self.state)
                heartbeat = now
            if now - self.last_progress > self.silence_limit():
                return SILENT_INPUT
        return 'Video connection ended'

    def stop(self, timeout=8):
        self.stop_flag.set()
        self.join(timeout=timeout)
        return not self.is_alive()


def _movie_timing(path, timeout=8):
    info = C.probe(os.fspath(path), timeout=timeout, rtsp=False)
    video = next((s for s in info.get('streams', []) if s.get('codec_type') == 'video'), None)
    if not video or not video.get('width') or not video.get('height'):
        raise ValueError('missing video')
    seconds = float(video.get('duration') or info['format'].get('duration') or 0)
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError('missing duration')
    duration = round(seconds * 1000)
    # Index the length that can actually play. Leave the recorded bytes intact.
    from . import filmstrip
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        fix = filmstrip.timing_fix(fd, duration)
    finally:
        os.close(fd)
    return (fix.duration_ms if fix else duration, duration if fix and fix.rebuilt else None)


def movie_duration(path, timeout=8):
    return _movie_timing(path, timeout)[0]


def _clock_start(original, raw, duration, mtime_ns):
    # The RTSP segmenter subtracts the broken duration from the close time.
    # A pinned, local last write survives both timestamp jumps and clamping
    # to the previous start. Reject implausible times (e.g. imported files).
    closed = mtime_ns // 1000000
    if closed > C.now_ms() + 1000 or abs(closed-original) > max(raw + 5000, 180000):
        return None
    return closed - duration


def _drift_start(cam, path, original, duration, mtime_ns):
    """Estimate the start of a regular segment from two verified closes.

    A nominal 20 fps track can actually arrive at 20.06 fps. The writer's
    media epoch then walks several seconds away from other cameras before
    it resets. Do not move a segment on the strength of its mtime alone.
    Keep half the measured rate error at each edge, not an accumulating
    error throughout the recording. Never change the length of the movie.
    """
    name = CLOSED.fullmatch(os.path.basename(path))
    if (not name or int(name[1]) != original or int(name[3]) == 0 or not mtime_ns
            or duration < 10000 or abs(duration - C.SEGMENT_SECONDS * 1000) > 3000):
        return None
    closed = mtime_ns // 1000000
    offset = closed - duration - original
    if closed > C.now_ms() + 200 or not 100 <= abs(offset) <= 5500:
        return None
    prev = C.db().execute("""SELECT s.*,i.inode,i.mtime_ns FROM segments s
        JOIN recording_identity i ON i.path=s.path
        WHERE s.cam=? AND s.start_ms<? ORDER BY s.start_ms DESC LIMIT 1""",
        (cam, original)).fetchone()
    if (not prev or not isinstance(prev['path'], str) or
            not all(isinstance(prev[field], int) and prev[field] > 0
                    for field in ('inode', 'mtime_ns', 'dur_ms'))):
        return None
    earlier = CLOSED.fullmatch(os.path.basename(prev['path']))
    if (not earlier or name[2] != earlier[2] or int(earlier[3]) + 1 != int(name[3])
            or abs(prev['dur_ms'] - C.SEGMENT_SECONDS * 1000) > 3000
            or abs(int(earlier[1]) + prev['dur_ms'] - original) > 250):
        return None
    before = prev['mtime_ns'] // 1000000
    if (abs(closed - before - duration) > min(600, duration // 100)
            or (before - original) * offset <= 0 or abs(before - original) > 5500):
        return None
    from . import filmstrip
    try:
        with filmstrip._open(prev):
            start = (before + closed - duration) // 2
    except (OSError, ValueError):
        return None
    return start if abs(start - original) >= 150 else None


def _restore_index(row, *, drift=False):
    """Adjust only the index. Validate identity before reading and at commit."""
    from . import filmstrip
    if (C.recording_root() not in C.ALLOWED_ROOTS or not C.SAFE_ID.fullmatch(row['cam'])
            or not CLOSED.fullmatch(os.path.basename(row['path']))):
        return False
    with filmstrip._open(row) as (fd, info):
        duration = row['dur_ms']
        recent = row['start_ms'] >= C.now_ms() - 86400000
        # A recent nonstandard duration can be the extra time carried by
        # the first sample. Never rebase this case on an mtime alone.
        inspect = not drift or (recent and abs(duration-C.SEGMENT_SECONDS*1000) >= 250)
        fix = filmstrip.timing_fix(fd, duration) if inspect else None
        if fix and fix.rebuilt:
            duration = fix.duration_ms
            start = _clock_start(row['start_ms'], row['dur_ms'], duration, info.st_mtime_ns)
        elif (fix and fix.verified_lead and recent
              and abs(duration-fix.duration_ms-fix.shift_ms) <= 50):
            duration = fix.duration_ms
            start = _drift_start(row['cam'], row['path'], row['start_ms'], duration, info.st_mtime_ns)
            if start is None:
                return False
        elif drift:
            start = _drift_start(row['cam'], row['path'], row['start_ms'], duration, info.st_mtime_ns)
        else:
            return False
        if start is None:
            return False
        db = C.db()
        with db:
            db.execute('BEGIN IMMEDIATE')
            current = os.stat(row['path'], follow_symlinks=False)
            if (not os.path.samestat(info, current) or current.st_nlink != 1 or
                    (current.st_size, current.st_mtime_ns) != (info.st_size, info.st_mtime_ns)):
                return False
            changed = db.execute("""UPDATE segments SET start_ms=?,dur_ms=?
                WHERE id=? AND cam=? AND path=? AND start_ms=? AND dur_ms=? AND size=?
                AND NOT EXISTS(SELECT 1 FROM segments WHERE cam=? AND start_ms=? AND id<>?)
                AND NOT EXISTS(SELECT 1 FROM recording_clock WHERE segment_id=?)
                AND EXISTS(SELECT 1 FROM recording_identity WHERE path=? AND inode=? AND mtime_ns=?)""",
                (start, duration, row['id'], row['cam'], row['path'], row['start_ms'],
                 row['dur_ms'], info.st_size, row['cam'], start, row['id'], row['id'],
                 row['path'], info.st_ino, info.st_mtime_ns))
            if not changed.rowcount:
                return False
            db.execute('INSERT INTO recording_clock VALUES(?,?,?)',
                       (row['id'], row['start_ms'], row['dur_ms']))
    return True


class Indexer(threading.Thread):
    """A close notification is the fast path. Incremental scans cover crashes."""

    def __init__(self):
        super().__init__(daemon=True, name='indexer')
        self.stop_flag = threading.Event()
        self.last_scan = None
        self.history = iter(())
        self.clock_history = iter(())
        self.retry_after = {}
        self.backlog = None

    def run(self):
        try:
            self.process()
        finally:
            C.close_db()

    def process(self):
        deadline = 0
        while not self.stop_flag.is_set():
            try:
                if time.monotonic() >= deadline:
                    self.scan()
                    deadline = time.monotonic() + 8
                try:
                    cam_id, path = _closed.get(timeout=.8)
                except queue.Empty:
                    # Run the metadata-only backfill in idle slices, never
                    # on the writer thread or ahead of a close notification.
                    self.repair_idle()
                    continue
                try:
                    self.index_one({'id': cam_id}, path)
                finally:
                    _closed.task_done()
            except Exception as exc:
                C.log('indexer', 'Index pass failed', type(exc).__name__, 'warn')
                self.stop_flag.wait(1)

    def _clock_candidates(self):
        # Newest first. Bound each query even if no file needs a correction.
        db = C.db()
        before = db.execute('SELECT MAX(id) FROM segments').fetchone()[0]
        while before:
            rows = db.execute("""SELECT id, dur_ms, start_ms FROM segments
                WHERE id<=? ORDER BY id DESC LIMIT 256""", (before,)).fetchall()
            if not rows:
                break
            before = rows[-1][0] - 1
            recent = C.now_ms() - 86400000
            for ident, duration, start in rows:
                if duration and abs(duration - C.SEGMENT_SECONDS*1000) > 1000:
                    yield ident, False
                elif start and start >= recent and duration:
                    # Check only the most recent day for small clock drift.
                    # This pass reads file identity, never decodes pictures.
                    yield ident, True
            yield None

    def repair_idle(self):
        deadline = time.monotonic() + .045
        for _ in range(12):
            if not _closed.empty() or self.stop_flag.is_set() or time.monotonic() >= deadline:
                return
            candidate = next(self.clock_history, None)
            if candidate is None:
                return
            ident, drift = candidate
            row = C.db().execute("""SELECT s.*,i.inode,i.mtime_ns FROM segments s
                JOIN cameras cam ON cam.id=s.cam JOIN recording_identity i ON i.path=s.path
                WHERE s.id=? AND NOT EXISTS (SELECT 1 FROM recording_clock WHERE segment_id=s.id)""",
                (ident,)).fetchone()
            if row and row['inode'] and C.SAFE_ID.fullmatch(row['cam']):
                try:
                    _restore_index(row, drift=drift)
                except (OSError, ValueError):
                    pass  # Evicted, replaced or unreadable. Leave its index alone.

    def historical(self, cams):
        # One hour at a time. Never hold a year's filenames or an open SQL
        # cursor while probing another file.
        for cam in cams:
            base = Path(C.cam_dir(cam['id']))
            if base.is_symlink() or not base.is_dir():
                continue
            for day in base.iterdir():
                if day.is_symlink() or not re.fullmatch(r'\d{4}-\d\d-\d\d', day.name) or not day.is_dir():
                    continue
                for hour in day.iterdir():
                    if re.fullmatch(r'\d\d', hour.name):
                        yield cam, hour

    def scan(self):
        root = Path(C.recording_root())
        if not root.is_dir() or root.is_symlink():
            return
        today = (root, time.strftime('%Y-%m-%d'))
        cams = C.db().execute('SELECT id FROM cameras').fetchall()
        if self.last_scan is None or self.last_scan[0] != root:
            self.history = self.historical(cams)
            self.clock_history = self._clock_candidates()
            self.last_scan = today
            self.backlog = None
        for cam in cams:
            try:
                base = Path(C.cam_dir(cam['id']))
                if base.is_symlink() or not base.is_dir():
                    continue
                self.orphans(cam, base / '.incoming')
                for ago in (0, 3600):
                    self.folder(cam, base / time.strftime('%Y-%m-%d/%H', time.localtime(time.time() - ago)))
            except (OSError, ValueError) as exc:
                C.log(cam['id'], 'Index folder unavailable', type(exc).__name__, 'warn')
        deadline = time.monotonic() + .2
        for _ in range(32):
            if not _closed.empty() or time.monotonic() > deadline:
                break
            entry = self.backlog or next(self.history, None)
            if entry is None:
                if today != self.last_scan:
                    self.last_scan = today
                    self.history = self.historical(cams)
                break
            self.backlog = None
            if self.folder(*entry):
                # Continue this hour next pass instead of abandoning everything
                # after the first batch, even if a day rolled over meanwhile.
                self.backlog = entry
                break

    def defer(self, cam, path, exc):
        if len(self.retry_after) >= 256:
            self.retry_after.pop(next(iter(self.retry_after)))
        self.retry_after[path] = time.monotonic() + 3600
        C.log(cam['id'], 'Unverified segment left out of playback',
              '%s (%s)' % (path.name, type(exc).__name__), 'warn')

    def orphans(self, cam, folder):
        if folder.is_symlink() or not folder.is_dir():
            return
        budget = 4
        for path in folder.iterdir():
            match = PART.fullmatch(path.name)
            if not match or path.is_symlink() or not path.is_file():
                continue
            with _writers_lock:
                if path.name[:match.start(3)] in _writers:
                    continue
            if time.monotonic() < self.retry_after.get(path, 0):
                continue
            try:
                dest = finish_segment(cam['id'], path)
                self.index_one(cam, dest)
            except FileNotFoundError:
                continue
            except (OSError, RuntimeError, subprocess.TimeoutExpired, KeyError, ValueError) as exc:
                self.defer(cam, path, exc)
            budget -= 1
            if not budget or not _closed.empty():
                break

    def folder(self, cam, folder):
        if folder.is_symlink() or folder.parent.is_symlink() or not folder.is_dir():
            return
        # '/' and '0' are consecutive ASCII values. This lets SQLite use
        # its unique path index for an exact directory prefix range.
        prefix = os.fspath(folder) + '/'
        known = {r[0] for r in C.db().execute(
            'SELECT path FROM segments WHERE path>=? AND path<?', (prefix, prefix[:-1] + '0'))}
        budget = 12
        for path in sorted(folder.glob('*.mp4'), reverse=True):
            if os.fspath(path) in known or time.monotonic() < self.retry_after.get(path, 0):
                continue
            if not CLOSED.fullmatch(path.name) and not re.fullmatch(r'\d{4}\.mp4', path.name):
                continue
            self.index_one(cam, path)
            budget -= 1
            if not budget or not _closed.empty():
                return True
        return False

    def index_one(self, cam, path):
        from . import storage
        path = Path(path)
        start = segment_start_ms(path)
        db = C.db()
        if (not start or not C.root_ok(path) or path.is_symlink()
                or not path.is_relative_to(C.cam_dir(cam['id']))):
            return
        if db.execute('SELECT 1 FROM segments WHERE path=?', (os.fspath(path),)).fetchone():
            return
        try:
            st = path.stat()
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or not st.st_size:
                self.defer(cam, path, ValueError('Invalid recording file'))
                return
            dur, raw = _movie_timing(path)
            original = start
            anchor = input_clock = input_phase = None
            if raw is not None:
                start = _clock_start(original, raw, dur, st.st_mtime_ns) or original
            else:
                match = CLOSED.fullmatch(path.name)
                # Prefer the earliest observable recorder instant, before a
                # slow disk, audio or live FIFO can delay one camera alone.
                # Never mix clocks within a file or across writer sessions.
                if match:
                    key = (cam['id'], match[2])
                    for source in (key + ('input',), key):
                        samples, clock = _arrival_snapshot(source)
                        phase = None
                        if clock and source != key:
                            input_clock = clock
                            phase = input_phase = clock.follow(int(match[3]), original, dur)
                        if samples:
                            anchor = frame_time.matched_start(path, st, samples, original, dur,
                                                              ingress=source != key, phase=phase)
                            if anchor is not None:
                                if phase:
                                    anchor = phase.place(original, anchor)
                                break
                start = anchor or _drift_start(cam['id'], path, original, dur, st.st_mtime_ns) or original
            with db:
                db.execute('BEGIN IMMEDIATE')
                current = path.stat(follow_symlinks=False)
                if (current.st_ino, current.st_mtime_ns, current.st_size) != (st.st_ino, st.st_mtime_ns, st.st_size):
                    return
                # A retried notification for the same path is idempotent. A
                # second recording that resolves to the very same millisecond
                # after an interrupted restart must retain its own index slot.
                # A verified zero offset is still an observation. Otherwise
                # idle recovery could later replace the input clock with
                # the file close time after the in-memory samples expired.
                observed = raw is not None or anchor is not None
                while db.execute('SELECT 1 FROM segments WHERE cam=? AND start_ms=?',
                                 (cam['id'], start)).fetchone():
                    start += 1
                row = db.execute('INSERT OR IGNORE INTO segments(cam,path,start_ms,dur_ms,size) VALUES (?,?,?,?,?)',
                                 (cam['id'], os.fspath(path), start, dur, st.st_size))
                if row.rowcount:
                    storage.remember_file(path)
                    if observed or start != original:
                        db.execute('INSERT INTO recording_clock VALUES(?,?,?)', (row.lastrowid, original, raw or dur))
            # A late FIFO reading cannot define the next input clock edge.
            if (row.rowcount and input_phase is not None and start == (anchor or original)
                    and (anchor is None or phase is input_phase)):
                input_clock.committed(input_phase, original, start)
        except FileNotFoundError:
            pass
        except (OSError, RuntimeError, subprocess.TimeoutExpired, KeyError, ValueError) as exc:
            self.defer(cam, path, exc)


def main():
    C.init_db()
    with open(os.path.join(C.DATA_DIR, 'recorder.lock'), 'a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit('Another VeoVeo recorder owns this configuration')
        stopping = threading.Event()
        old_handler = signal.signal(signal.SIGTERM, lambda *_: stopping.set())
        try:
            supervise(stopping)
        finally:
            signal.signal(signal.SIGTERM, old_handler)


def supervise(stopping):
    writer_assets.prepare()
    stale = C.kill_stale(os.path.join(C.LIVE_DIR, 'live'), 'main')
    if stale:
        C.log('recorder', 'Cleaned up %d leftover ffmpeg processes' % stale)
    C.log('recorder', 'Recording service started', 'segment %ds · root %s' % (C.SEGMENT_SECONDS, C.recording_root()))
    workers = {}
    config = {}
    indexer = Indexer()
    indexer.start()
    from . import update_client
    update_client.ready()
    try:
        while not stopping.is_set():
            cams = {r['id']: r for r in C.db().execute('SELECT * FROM cameras WHERE enabled=1')}
            for cid, cam in cams.items():
                signature = (cam['recording'], cam['audio'], C.recording_root(), C.setting('reconnect_' + cid))
                if cid in workers and signature != config[cid]:
                    if not workers[cid].stop(timeout=.25):
                        continue  # Don't start a duplicate behind a blocked filesystem call.
                    workers.pop(cid)
                if cid not in workers or not workers[cid].is_alive():
                    config[cid] = signature
                    w = Recorder(cam, stopping)
                    workers[cid] = w
                    w.start()
            for cid in list(workers):
                if cid not in cams:
                    if not workers[cid].stop(timeout=.25):
                        continue
                    workers.pop(cid)
                    config.pop(cid, None)
                    C.set_worker_state(cid, 'recorder', 'stopped')
            stopping.wait(2)
    except KeyboardInterrupt:
        pass
    finally:
        for w in workers.values():
            w.stop_flag.set()
        for w in workers.values():
            w.stop()
        indexer.stop_flag.set()
        indexer.join(timeout=2)
