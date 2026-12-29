"""Web API and static UI host (standard library only).

Serves: the app, live HLS from RAM, snapshots, motion thumbnails, recorded
clips built on demand with stream copy, and the JSON the UI needs.
Updates and optional remote access use the configured public release source.
"""
import hashlib, json, mimetypes, os, re, secrets, sqlite3, subprocess, tempfile, threading, time
from collections import OrderedDict
from io import BytesIO
from contextlib import ExitStack
from functools import wraps
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import TCPServer
from urllib.parse import parse_qs, urlparse
from . import common as C, first_run, tailnet, ai, passkeys, native, filmstrip
from . import protection, storage, onboarding, update_client, monitor, bookmarks, record_health, preview, realtime

from . import bonjour, screens

VERSION = '0.9.22'
SESSIONS = {}
SESSION_TTL = 30 * 86400
_account_lock = threading.RLock()
_login_slots = threading.BoundedSemaphore(2)
_session_epoch = 0
_active_changes = 0
WEB_DIR = os.environ.get('NVR_WEB', os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'web'))
CLIP_CACHE_BYTES = 400 * 1024 * 1024
_clip_lock = threading.Lock()
_FLAT_LIMIT = 24 * 1024 * 1024
_FLAT_WORKERS = 3
_flat_slots = threading.BoundedSemaphore(_FLAT_WORKERS)
_resume_slot = threading.BoundedSemaphore(1)
_timing_lock = threading.Lock()
_timing_cache = OrderedDict()
_stats_lock = threading.Lock()
_cpu_sample = None
_net_sample = None


# ───────────────────────────── helpers ─────────────────────────────
def bootstrap_user():
    first_run.bootstrap(WEB_DIR)


def _authenticated_change(method):
    """Read the body before entering the group of writes recovery must exclude."""
    @wraps(method)
    def wrapper(self, *args):
        global _active_changes
        data = self.body_json()
        with _account_lock:
            actor = self.session()
            if not actor:
                return self.send_error_json(401, 'sign in required')
            if actor.get('viewer') and not screens.allowed(self.command, urlparse(self.path).path):
                return self.send_error_json(403, 'This screen can only view cameras.')
            _active_changes += 1
        try:
            return method(self, *args, data)
        finally:
            with _account_lock:
                _active_changes -= 1
    return wrapper


def system_stats():
    """Sample system counters. A first sample has no delta."""
    global _cpu_sample, _net_sample
    cpu = rate = mem_used = mem_total = None
    if native.BUNDLED:
        with _stats_lock:
            (total, idle), mem_total, mem_used, _ = native.counters()
            if _cpu_sample and total > _cpu_sample[0]:
                fraction = (idle - _cpu_sample[1]) / (total - _cpu_sample[0])
                cpu = min(100, max(0, round(100 * (1 - fraction))))
            _cpu_sample = total, idle
        return dict(cpu=cpu, mem_used=mem_used, mem_total=mem_total, net_bps=None)
    try:
        with _stats_lock, open('/proc/stat') as f:
            ticks = [int(v) for v in f.readline().split()[1:9]]
            total, idle = sum(ticks), ticks[3] + ticks[4]
            if _cpu_sample and total > _cpu_sample[0]:
                fraction = (idle - _cpu_sample[1]) / (total - _cpu_sample[0])
                cpu = min(100, max(0, round(100 * (1 - fraction))))
            _cpu_sample = total, idle
    except (OSError, ValueError, IndexError):
        pass
    try:
        info = {}
        with open('/proc/meminfo') as f:
            for line in f:
                k, v = line.split(':')
                info[k] = int(v.strip().split()[0]) * 1024
        mem_total = info['MemTotal']
        mem_used = mem_total - info['MemAvailable']
    except (OSError, ValueError, KeyError, IndexError):
        pass
    try:
        with _stats_lock, open('/proc/net/dev') as f:
            rx = 0
            for line in f.readlines()[2:]:
                name, rest = line.split(':')
                if name.strip() != 'lo':
                    rx += int(rest.split()[0])
            now = time.monotonic()
            if _net_sample and now > _net_sample[0] and rx >= _net_sample[1]:
                rate = int((rx - _net_sample[1]) * 8 / (now - _net_sample[0]))
            _net_sample = now, rx
    except (OSError, ValueError, IndexError):
        pass
    return {'cpu': cpu, 'mem_used': mem_used, 'mem_total': mem_total, 'net_bps': rate}


def fresh_output(path):
    try:
        stat = os.stat(path)
        return stat.st_size > 0 and 0 <= time.time() - stat.st_mtime < 15
    except OSError:
        return False


def picture_path(cid, cam=None):
    """Only the active H.264 producer can supply the optional TS preview."""
    path = os.path.join(C.live_dir(cid, 'picture'), 'index.m3u8')
    if not os.path.isfile(path):
        return None
    if cam is None:
        cam = C.db().execute('SELECT enabled, video_codec FROM cameras WHERE id=?', (cid,)).fetchone()
    if cam and cam['enabled'] and (cam['video_codec'] or '').lower() in ('h264', 'avc'):
        return path
    return None


def playlist_metrics(path):
    """Read timing tags from one generated HLS manifest, never its URLs or media."""
    try:
        with open(path, 'rb') as f:
            # FFmpeg atomically replaces the playlist. Measure the same version we read.
            info = os.fstat(f.fileno())
            if not 0 < info.st_size <= 16 * 1024:
                return None
            lines = f.read(info.st_size).splitlines()
    except OSError:
        return None
    if not lines or lines[0] != b'#EXTM3U':
        return None
    target = segment = None
    for line in lines:
        if line.startswith(b'#EXT-X-TARGETDURATION:'):
            match = re.fullmatch(rb'#EXT-X-TARGETDURATION:([0-9]{1,6})', line)
            target = int(match[1]) if match else None
        elif line.startswith(b'#EXTINF:'):
            match = re.match(rb'#EXTINF:([0-9]{1,6}(?:[.][0-9]{1,9})?)(?:,|$)', line)
            segment = float(match[1]) if match else None
    return {'age_s': round(max(0, time.time() - info.st_mtime), 3),
            'target_s': target or None, 'segment_s': segment or None}


def camera_state(cam, states):
    rec = states.get((cam['id'], 'recorder'))
    mo = states.get((cam['id'], 'motion'))
    state, detail, since = 'starting', '', cam['added_ms'] or C.now_ms()
    if rec:
        state, detail, since = rec['state'], rec['detail'] or '', rec['since_ms']
    live, playlists = {}, {}
    for quality in ('main', 'sub'):
        path = os.path.join(C.live_dir(cam['id'], quality), 'index.m3u8')
        live[quality] = bool(cam['enabled']) and fresh_output(path)
        if cam['enabled'] and (timing := playlist_metrics(path)):
            playlists[quality] = timing
    if picture := picture_path(cam['id'], cam):
        live['picture'] = fresh_output(picture)
        if timing := playlist_metrics(picture):
            playlists['picture'] = timing
    live['snapshot'] = bool(cam['enabled']) and fresh_output(
        os.path.join(C.LIVE_DIR, 'live', cam['id'], 'snapshot.jpg'))
    health = record_health.read(cam['id'])
    if cam['enabled']:
        live.update(preview.status(cam['id']))
    recording = bool(cam['enabled'] and cam['recording'] and health.get('valid'))
    if not cam['enabled']:
        status = 'offline'
    elif recording or any(live.values()):
        status = 'online'
    elif state == 'starting' and C.now_ms() - since < 30000:
        status = 'starting'
    else:
        status = 'offline' if C.now_ms() - since > 120000 else 'reconnecting'
    motion_state = mo['state'] if mo else 'unknown'
    if motion_state == 'running' and not (live['snapshot'] or live['sub']):
        motion_state = 'starting' if C.now_ms() - mo['since_ms'] < 15000 else 'reconnecting'
    last = C.db().execute('SELECT start_ms + dur_ms AS e FROM segments WHERE cam=? ORDER BY start_ms DESC LIMIT 1', (cam['id'],)).fetchone()
    return {
        'id': cam['id'], 'name': cam['name'], 'host': C.redact_streams(cam['host']),
        'status': status, 'recording': recording,
        'recording_enabled': bool(cam['recording']), 'audio': bool(cam['audio']), 'detail': C.redact_streams(detail),
        'live': live, 'playlists': playlists, 'diagnostics': health,
        'enabled': bool(cam['enabled']), 'worker_state': state,
        'since_ms': since, 'last_recording_ms': last['e'] if last else None, 'added_ms': cam['added_ms'],
        'video_codec': cam['video_codec'], 'audio_codec': cam['audio_codec'],
        'width': cam['width'], 'height': cam['height'],
        'motion': {'enabled': bool(cam['motion_enabled']), 'sensitivity': cam['sensitivity'],
                   'min_duration': cam['min_duration'], 'cooldown': cam['cooldown'],
                   'zones': json.loads(cam['zones'] or '[]'),
                   'worker': motion_state},
        'streams': onboarding.public_catalog(cam),
        'url_main': C.mask_url(cam['url_main']), 'url_sub': C.mask_url(cam['url_sub']),
    }


def camera_states():
    states = {(r['cam'], r['role']): r for r in C.db().execute('SELECT * FROM worker_state')}
    return [camera_state(c, states) for c in C.db().execute('SELECT * FROM cameras ORDER BY sort, added_ms')]


def full_state():
    cams = camera_states()
    prefs = monitor.preferences()
    st = storage.usage()
    day0 = monitor.start_of_day(prefs)
    motion_today = C.db().execute('SELECT COUNT(*) AS n FROM events WHERE start_ms >= ?', (day0,)).fetchone()['n']
    workers_ok = sum(1 for c in cams if c['recording'])
    conn_ok = sum(1 for c in cams if c['status'] == 'online')
    issues = [c['name'] for c in cams if c['status'] in ('offline', 'reconnecting') or
              (c['status'] == 'online' and c['recording_enabled'] and not c['recording'])]
    if not st['available'] or st.get('status') in ('low','blocked','stale'):
        issues.append('storage')
    return {
        'now': C.now_ms(), 'version': VERSION, 'webrtc': realtime.enabled(), 'cameras': cams, 'storage': st,
        **({'mac_recorder': True} if native.BUNDLED else {}),
        'motion_today': motion_today, 'alerts': list(monitor.alarms.active.values()),
        'health': {'ok': not issues, 'issues': issues, 'workers_ok': workers_ok, 'workers_total': len(cams),
                   'connections_ok': conn_ok, 'system': system_stats()},
        'settings': {'root': C.setting('root'), 'roots': C.allowed_root_choices(),
                     **storage.settings(), **prefs, 'segment_seconds': C.SEGMENT_SECONDS},
    }


_TIMELINE_TOLERANCE_MS = 2500


def merge_intervals(rows, tolerance=_TIMELINE_TOLERANCE_MS):
    out = []
    for r in rows:
        s, e = r['start_ms'], r['start_ms'] + (r['dur_ms'] or 0)
        if out and s - out[-1][1] <= tolerance:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return out


def timeline(cam, start, end):
    segs = C.db().execute('SELECT start_ms, dur_ms FROM segments WHERE cam=? AND start_ms + dur_ms > ? AND start_ms < ? '
                          'ORDER BY start_ms', (cam, start, end)).fetchall()
    gaps = C.db().execute('SELECT start_ms, end_ms FROM gaps WHERE cam=? AND start_ms < ? AND '
                          'COALESCE(end_ms, ?) > ? ORDER BY start_ms', (cam, end, C.now_ms(), start)).fetchall()
    evs = C.db().execute('SELECT id, start_ms, end_ms FROM events WHERE cam=? AND start_ms >= ? AND start_ms < ? '
                         'ORDER BY start_ms', (cam, start, end)).fetchall()
    raw_gaps = [[g['start_ms'], g['end_ms'] or C.now_ms()] for g in gaps]
    merged_gaps = []
    for a, b in raw_gaps:
        if merged_gaps and a - merged_gaps[-1][1] <= 2000:
            merged_gaps[-1][1] = max(merged_gaps[-1][1], b)
        else:
            merged_gaps.append([a, b])
    return {
        'segments': merge_intervals(segs),
        'holds': [list(r) for r in C.db().execute(
            'SELECT start_ms,end_ms FROM event_protection WHERE event_id<0 AND cam=? AND until_ms>? '
            'AND start_ms<? AND end_ms>?', (cam,C.now_ms(),end,start))],
        'gaps': [g for g in merged_gaps if g[1] - g[0] >= 3000],
        'events': [{'id': e['id'], 'cam': cam, 'start_ms': e['start_ms'],
                    'dur': round(max(0, (e['end_ms'] or e['start_ms']) - e['start_ms']) / 1000, 1)} for e in evs],
    }


def _playback_segment(cam, at, exact):
    """Resolve UTC milliseconds against the index, never local-time filenames."""
    db = C.db()
    query = """SELECT s.*, i.inode, i.mtime_ns FROM segments s
               JOIN cameras c ON c.id=s.cam LEFT JOIN recording_identity i ON i.path=s.path
               WHERE s.cam=? AND s.dur_ms>0 AND """
    if exact:
        # A Range request must never move to a different file after eviction.
        return db.execute(query + 's.start_ms=?', (cam, at)).fetchone()
    # Like the filmstrip, bound the backwards seek even in a long archive.
    # A restarted writer can briefly overlap the previous segment.
    row = db.execute(query + """s.start_ms IN (SELECT start_ms FROM segments WHERE cam=? AND start_ms<=?
                             ORDER BY start_ms DESC LIMIT 4) AND s.start_ms+s.dur_ms>?
                             ORDER BY s.start_ms DESC LIMIT 1""", (cam, cam, at, at)).fetchone()
    if row is not None:
        return row
    # The timeline merges short boundaries. Return the true next start so the
    # player can wait there without accumulating an offset at each boundary.
    return db.execute(query + """s.start_ms>? AND s.start_ms<=? ORDER BY s.start_ms LIMIT 1""",
                      (cam, at, min(at + _TIMELINE_TOLERANCE_MS, C.now_ms()))).fetchone()


def _clip_interval(cam, at):
    row = _playback_segment(cam, at, False)
    if row is None:
        return None
    try:
        with filmstrip._open(row) as (fd, _):
            fix = _timing(fd, row['dur_ms'])
        end = row['start_ms'] + (fix.duration_ms if fix else row['dur_ms'])
        return (row['start_ms'], end) if end > at else None
    except (OSError, ValueError):
        return None


def _timing(fd, indexed_ms, *, playback=False):
    """Reuse only validated fragment metadata across byte ranges, never media."""
    st = os.fstat(fd)
    key = (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_size, indexed_ms, playback)
    with _timing_lock:
        if key in _timing_cache:
            _timing_cache.move_to_end(key)
            return _timing_cache[key]
    fix = filmstrip.timing_fix(fd, indexed_ms, playback=playback)
    with _timing_lock:
        _timing_cache[key] = fix
        if len(_timing_cache) > 128:
            _timing_cache.popitem(last=False)
    return fix


def _resume_point(fd, offset_ms, duration_ms, fix):
    """On a decoder error only, locate a decodable keyframe after a damaged one."""
    if not _resume_slot.acquire(timeout=.6):
        return None
    try:
        with ExitStack() as inputs:
            if fix:
                if C.disk_usage(C.CACHE_DIR)[1] < 96 * 1024**2 + os.fstat(fd).st_size:
                    return None
                copy = inputs.enter_context(tempfile.TemporaryFile(dir=C.CACHE_DIR))
                filmstrip.copy_timed(fd, copy, fix)
                fd = copy.fileno()
            # Read at most 320 video packets, including the seek preroll.
            # Strict software decoding rejects partial keyframes which some
            # hardware decoders cannot display or recover from on their own.
            cmd = [C.FFPROBE, '-v', 'error', '-threads', '1', '-max_pixels', '16777216',
                   '-err_detect', 'explode', '-skip_frame', 'nokey', '-select_streams', 'v:0',
                   '-f', 'mov', '-protocol_whitelist', 'file', '-read_intervals',
                   '%.3f%%+#320' % (max(0, offset_ms - 3000) / 1000), '-show_frames',
                   '-show_packets', '-show_entries', 'stream=codec_name:frame=pts_time,key_frame:packet=pts_time,flags',
                   '-of', 'csv', C.media_fd(fd)]
            out = subprocess.run(cmd, pass_fds=(fd,), stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5, check=True)
            return _resume_after_damage(out.stdout, offset_ms, duration_ms)
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        _resume_slot.release()


def _resume_after_damage(report, offset_ms, duration_ms):
    keys, decoded = [], set()
    lines = report.splitlines()
    if b'stream,h264' not in lines:
        return None
    for line in lines:
        match = re.match(rb'^(packet,|frame,1,)([0-9]{1,9})[.]([0-9]{6})(,K|,|$)', line)
        if not match:
            continue
        stamp = int(match[2])*1000000 + int(match[3])
        if match[1] == b'frame,1,':
            decoded.add(stamp)
        elif match[4] == b',K':
            keys.append(stamp)
    if keys != sorted(set(keys)) or not decoded.issubset(keys):
        return None
    # Compare the packet and decoded timestamps. Never advance just because
    # of a fetch error, an empty probe or an ordinary long keyframe interval.
    broken = None
    for stamp in keys:
        if stamp not in decoded:
            if broken is None:
                broken = stamp
        elif broken is not None:
            # Round up so the seek cannot round back into the damaged group.
            resume = (stamp + 999) // 1000
            if (broken <= (offset_ms + 1500)*1000 and offset_ms - 3000 <= resume
                    and resume <= offset_ms + 6500 and resume < duration_ms):
                return resume
            broken = None
    return None


def _flat_window(stack, fd, offset_ms, duration_ms, fix=None, *, scan=False):
    """Short seekable MP4 for browsers that stall on fragmented recordings."""
    if not _flat_slots.acquire(timeout=2):
        raise OSError('Playback busy')
    stack.callback(_flat_slots.release)
    # Reserve space for every concurrent conversion and the live ring buffers.
    # Never evict an export or queue behind the export lock.
    extra = os.fstat(fd).st_size if fix else 0
    if C.disk_usage(C.CACHE_DIR)[1] < 96 * 1024**2 + _FLAT_WORKERS * (_FLAT_LIMIT + extra):
        raise OSError('Playback space unavailable')
    with tempfile.TemporaryDirectory(dir=C.CACHE_DIR) as tmp, ExitStack() as inputs:
        if fix:
            copy = inputs.enter_context(tempfile.TemporaryFile(dir=tmp))
            filmstrip.copy_timed(fd, copy, fix)
            fd = copy.fileno()
        output = os.path.join(tmp, 'window.mp4')
        # Preserve negative preroll for the edit list. The browser can decode
        # from the preceding keyframe while presenting the requested time.
        cmd = [C.FFMPEG, '-nostdin', '-v', 'error', '-ss', '%.3f' % (offset_ms / 1000),
               '-threads', '1', '-protocol_whitelist', 'file', '-f', 'mov', '-i', C.media_fd(fd),
               '-map', '0:v:0', '-map', '0:a:0?', '-map_metadata', '-1', '-map_chapters', '-1',
               '-t', '%.3f' % (min(duration_ms, 22000 if scan else 12000) / 1000), '-fs', str(_FLAT_LIMIT),
               '-c', 'copy', '-avoid_negative_ts', 'disabled', '-use_editlist', '1',
               '-movflags', '+faststart', output]
        subprocess.run(cmd, pass_fds=(fd,), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=10, check=True)
        window = stack.enter_context(open(output, 'rb'))
        # FFmpeg may exit successfully after hitting -fs. Reject truncated
        # output rather than advancing the playhead beyond missing footage.
        if not 0 < os.fstat(window.fileno()).st_size < _FLAT_LIMIT:
            raise OSError('Invalid playback window')
        # Unlink before delivery. Only this request keeps the descriptor alive.
        return window


# ───────────────────────────── clip building ─────────────────────────────
def build_clip(cam, start_ms, dur_ms, *, playback=False):
    """Export only the contiguous recording at the requested timestamp."""
    dur_ms = max(1000, min(dur_ms, 15 * 60 * 1000))
    db = C.db()
    if not _clip_lock.acquire(timeout=8):
        return None
    token = secrets.token_hex(12)
    try:
        # Keep FIFO from removing the selected source while FFmpeg reads it.
        # No database write lock is held during remuxing. Crashes age out.
        now = C.now_ms()
        db.execute('DELETE FROM segment_readers WHERE until_ms <= ?', (now,))
        db.execute('INSERT INTO segment_readers VALUES(?,?,?,?,?)',
                   (cam, start_ms, start_ms+dur_ms, now+150000, token))
        return _remux(cam, start_ms, dur_ms, playback)
    finally:
        try:
            db.execute('DELETE FROM segment_readers WHERE token=?', (token,))
        finally:
            _clip_lock.release()


def _remux(cam, start_ms, dur_ms, playback=False):
    # Use the grid's bounded look-back. A shorter duplicate may have ended
    # even though a longer recording still spans the requested instant.
    candidates = C.db().execute("""
        SELECT s.*, i.inode, i.mtime_ns FROM segments s
        LEFT JOIN recording_identity i ON i.path=s.path
        WHERE s.cam=? AND s.start_ms>=COALESCE(
            (SELECT MIN(start_ms) FROM (SELECT start_ms FROM segments
                WHERE cam=? AND start_ms<=? ORDER BY start_ms DESC LIMIT 4)),?)
        AND s.start_ms+s.dur_ms>? AND s.start_ms<? ORDER BY s.start_ms, s.id
    """, (cam, cam, start_ms, start_ms, start_ms, start_ms + dur_ms))
    rows, end = [], start_ms
    for row in candidates:
        r = dict(row)
        if r['start_ms'] > end + (2500 if rows else 0):
            break
        path = r['path']
        if not C.root_ok(path) or not os.path.isfile(path) or '\n' in path or '\r' in path:
            break
        r['fix'] = None
        if filmstrip._CLOSED.fullmatch(os.path.relpath(path, C.cam_dir(cam))):
            try:
                with filmstrip._open(r) as (fd, _):
                    r['fix'] = _timing(fd, r['dur_ms'], playback=playback)
            except OSError:
                break
            if r['fix']:
                r['dur_ms'] = r['fix'].duration_ms
        if r['start_ms'] + r['dur_ms'] <= start_ms:
            continue
        until = r['start_ms'] + r['dur_ms']
        # Cutting to a contained file would discard the parent's tail.
        # Prefer the newer file when it covers the rest of the request.
        if rows and until < min(end, start_ms + dur_ms):
            continue
        if r['start_ms'] <= start_ms:
            rows.clear()
        rows.append(r)
        end = until
    if not rows:
        return None
    # Include the actual extent so a near-live clip can grow as more segments close.
    dur_ms = min(dur_ms, end - start_ms)
    # Correcting an old start time can change the picture selected for a
    # given timestamp even when the length of the export stays the same.
    inputs = [(r['path'], r['start_ms'], r['dur_ms'], r['inode'], r['mtime_ns']) for r in rows]
    # A wall or event preview can have a confirmed arrival-time correction.
    # Never serve it in place of a source-timed export, or duplicate a
    # normal clip in the cache when both clocks are identical.
    mode = 'review2' if any(r['fix'] and r['fix'].paced for r in rows) else 'seek6'
    key = hashlib.sha256(repr((mode, cam, start_ms, dur_ms, inputs)).encode()).hexdigest()[:20]
    out = os.path.join(C.CACHE_DIR, 'clip_%s.mp4' % key)
    try:
        if os.path.isfile(out) and os.path.getsize(out):
            os.utime(out, None)
            return out
        # Clip generation must leave headroom for the live ring buffers.
        # Use a conservative upper bound for all input segments touched.
        estimate = sum((row['size'] or 0) * (2 if row['fix'] else 1) for row in rows)
        headroom = 96 * 1024**2
        if C.disk_usage(C.CACHE_DIR)[1] < estimate + headroom:
            trim_cache(None, target=0)
            if C.disk_usage(C.CACHE_DIR)[1] < estimate + headroom:
                C.log('web','Insufficient clip cache space','Request a shorter clip.','warn')
                return None
        # Readers only see complete files; clean up failures and timeouts.
        with tempfile.TemporaryDirectory(dir=C.CACHE_DIR) as tmp:
            listfile = os.path.join(tmp, 'segments.txt')
            part = os.path.join(tmp, 'output.mp4')
            offset = (start_ms - rows[0]['start_ms']) / 1000.0
            with open(listfile, 'w') as f:
                for i, r in enumerate(rows):
                    source = r['path']
                    if r['fix']:
                        source = os.path.join(tmp, 'input-%d.mp4' % i)
                        with filmstrip._open(r) as (fd, _), open(source, 'xb') as copy:
                            filmstrip.copy_timed(fd, copy, r['fix'])
                    f.write("file '%s'\n" % os.path.abspath(source).replace("'", "'\\''"))
                    # Seek the first MP4 directly. The concat demuxer itself
                    # may not be seekable and can drop the first keyframe.
                    if i == 0 and offset:
                        f.write('inpoint %.3f\n' % offset)
                    # The next picture belongs to its own recorder instant.
                    # Let a real hole stay on the timeline and trim a
                    # duplicated tail instead of shifting the rest of the clip.
                    if i+1 < len(rows):
                        span = rows[i+1]['start_ms'] - r['start_ms']
                        if span < r['dur_ms']:
                            f.write('outpoint %.3f\n' % (span/1000))
                        f.write('duration %.3f\n' % (span/1000 - (offset if i == 0 else 0)))
            # inpoint can return packets from the previous keyframe. Keep
            # their negative timestamps so the MP4 edit list hides that
            # preroll instead of presenting the keyframe at the requested time.
            cmd = [C.FFMPEG, '-hide_banner', '-loglevel', 'error', '-nostdin', '-copyts',
                   '-f', 'concat', '-safe', '0',
                   '-i', listfile, '-t', '%.3f' % (dur_ms / 1000.0),
                   '-c', 'copy', '-avoid_negative_ts', 'disabled', '-use_editlist', '1',
                   '-movflags', '+faststart', '-y', part]
            p = subprocess.run(cmd, capture_output=True, timeout=120)
            if p.returncode != 0 or not os.path.getsize(part):
                C.log('web', 'Could not build the clip', p.stderr.decode(errors='replace')[-200:], 'warn')
                return None
            os.replace(part, out)
        trim_cache(out)
        return out
    except (OSError, subprocess.TimeoutExpired):
        C.log('web', 'Could not build the clip', 'Check available cache space and FFmpeg.', 'warn')
        return None


def trim_cache(current, target=CLIP_CACHE_BYTES):
    files = []
    for n in os.listdir(C.CACHE_DIR):
        if not re.fullmatch(r'clip_[a-f0-9]{20}\.mp4', n):
            continue
        p = os.path.join(C.CACHE_DIR, n)
        try:
            files.append((os.path.getmtime(p), os.path.getsize(p), p))
        except OSError:
            pass
    total = sum(f[1] for f in files)
    for mtime, size, p in sorted(files):
        if total <= target:
            break
        if p == current:
            continue
        try:
            os.remove(p)
            total -= size
        except OSError:
            pass


# ───────────────────────────── HTTP ─────────────────────────────
def revoke_access(message, *, persisted=False):
    global _session_epoch
    with _account_lock:
        if not persisted:
            with C.db() as db:
                db.execute('BEGIN IMMEDIATE')
                first_run._clear_access(db)
        _session_epoch += 1
        for session in SESSIONS.values():
            session['revoked'] = True
        SESSIONS.clear()
        passkeys.pending.clear()
        screens.pending.clear()
        realtime.shutdown()
        preview.shutdown()
        C.log('web', message)


def console_reset(data):
    with _account_lock:
        if _active_changes or not tailnet.supported():
            return {'ok': False}
        error = first_run.console_recovery(data, WEB_DIR)
        if error:
            return {'ok': False}
        revoke_access('Local administrator recovered from DSM console', persisted=True)
        return {'ok': True, 'user': first_run.administrator()}


class Handler(BaseHTTPRequestHandler):
    via_tls = False

    def cookie_name(self):
        return '__Host-vvSession' if self.via_tls else 'nvrsid'

    def session_cookie(self):
        return re.search(r'(?:^|;\s*)' + self.cookie_name() + r'=([A-Za-z0-9_\-]+)(?:$|;)',
                         self.headers.get('Cookie', ''))

    def clear_cookie(self):
        return self.cookie_name() + '=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0' + ('; Secure' if self.via_tls else '')

    timeout = 35
    server_version = 'VeoVeo/' + VERSION
    protocol_version = 'HTTP/1.1'

    def log_message(self, *a):
        pass

    def parse_request(self):
        if not super().parse_request():
            return False
        if native.BUNDLED:
            # Reject DNS rebinding and cross-site access to the private DVR.
            host = '127.0.0.1:%d' % self.server.server_address[1]
            origin = self.headers.get('Origin')
            if (self.headers.get_all('Host') != [host] or
                    (origin is not None and origin != 'http://' + host) or
                    self.headers.get('Sec-Fetch-Site') in ('cross-site', 'same-site') or
                    (self.command == 'POST' and not origin)):
                self.close_connection = True
                self.send_error_json(403, 'Use the local VeoVeo app.')
                return False
        return True

    def handle(self):
        try:
            BaseHTTPRequestHandler.handle(self)
        except (ConnectionResetError, BrokenPipeError, TimeoutError):
            self.close_connection = True
        finally:
            C.close_db()

    def send_error_safe(self):
        self.close_connection = True

    # -- plumbing --
    def send_json(self, obj, code=200, headers=None):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def send_error_json(self, code, message):
        return self.send_json({'error': message}, code)

    def body_json(self):
        n = int(self.headers.get('Content-Length') or 0)
        if not n:
            return {}
        try:
            result = json.loads(self.rfile.read(n).decode())
            return result if isinstance(result, dict) else {}
        except ValueError:
            return {}

    def session(self):
        with _account_lock:
            return self._session()

    def _session(self, verify=False):
        m = self.session_cookie()
        if not m:
            return None
        token = m.group(1)
        s = SESSIONS.get(token)
        if token.startswith(screens.PREFIX) and len(token) == 47:
            linked = screens.lookup(token, s, self.headers.get('Host', ''), self.via_tls)
            if linked:
                SESSIONS[token] = linked
            return linked
        if not verify and s and s['expires'] > time.time():
            return s
        row = C.db().execute('SELECT user, expires_ms FROM sessions WHERE token=?',
                             (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
        if row and row['expires_ms'] > C.now_ms():
            if s and s['user'] == row['user'] and s['expires'] > time.time():
                return s
            SESSIONS[token] = {'user': row['user'], 'expires': row['expires_ms'] / 1000}
            return SESSIONS[token]
        SESSIONS.pop(token, None)
        return None

    def send_file(self, path, ctype=None, cache='no-store', download=None):
        # Open once so rolling HLS output and cache eviction cannot change the
        # file between our Content-Length calculation and the actual transfer.
        try:
            f = open(path, 'rb')
        except OSError:
            return self.send_error_json(404, 'not found')
        with f:
            self.stream_file(f, path, ctype, cache, download)

    def send_picture(self, path, event=None):
        from . import event_video
        try:
            data = event_video.preview(path, event)
        except event_video.PictureBusy:
            return self.send_error_json(503, 'Picture temporarily busy.')
        if data is None:
            return self.send_error_json(404, 'Picture unavailable.')
        with BytesIO(data) as picture:
            return self.stream_file(picture, path, 'image/jpeg', 'private, no-store', None)

    def stream_file(self, f, path, ctype, cache, download, patches=()):
        size = f.getbuffer().nbytes if isinstance(f, BytesIO) else os.fstat(f.fileno()).st_size
        ctype = ctype or mimetypes.guess_type(path)[0] or 'application/octet-stream'
        rng = self.headers.get('Range')
        start, end = 0, size - 1
        code = 200
        if rng:
            m = re.match(r'bytes=(\d*)-(\d*)', rng)
            if m:
                if m.group(1):
                    start = int(m.group(1))
                    end = int(m.group(2)) if m.group(2) else size - 1
                elif m.group(2):
                    start = max(0, size - int(m.group(2)))
                end = min(end, size - 1)
                code = 206
        if code == 206 and (start >= size or end < start):
            self.send_response(416)
            self.send_header('Content-Range', 'bytes */%d' % size)
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        length = max(0, end - start + 1)
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        if ctype.startswith('text/html'):
            self.send_header('X-Frame-Options', 'DENY')
            self.send_header('Content-Security-Policy', "frame-ancestors 'none'")
            # WebKit also strips the Origin from same-origin POSTs under
            # no-referrer, including viewer renewals in the Mac app. Keep
            # local requests verifiable without sending referrers off-site.
            self.send_header('Referrer-Policy', 'same-origin')
        self.send_header('Content-Length', str(length))
        self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Cache-Control', cache)
        if code == 206:
            self.send_header('Content-Range', 'bytes %d-%d/%d' % (start, end, size))
        if download:
            self.send_header('Content-Disposition', 'attachment; filename="%s"' % download)
        self.end_headers()
        if self.command == 'HEAD':
            return
        f.seek(start)
        left = length
        viewer = getattr(self, '_stream_viewer', None)
        while left > 0:
            if (getattr(self, '_stream_epoch', None) not in (None, _session_epoch)
                    or (viewer and (viewer.get('revoked') or viewer['expires'] <= time.time()))):
                self.close_connection = True
                return
            chunk = f.read(min(65536, left))
            if not chunk:
                self.close_connection = True
                break
            if patches:
                chunk = filmstrip.overlay(chunk, start + length - left, patches)
            self.wfile.write(chunk)
            left -= len(chunk)

    # -- routing --
    def do_GET(self):
        u = urlparse(self.path)
        path, q = u.path, parse_qs(u.query)
        self._stream_epoch = None
        self._stream_viewer = None
        if path == '/.well-known/veoveo-viewer':
            return self.send_json({'service': 'VeoVeo', 'viewer': 1})
        if (self.path == '/' and not self.via_tls and not native.BUNDLED
                and not any(k in self.headers for k in ('X-Forwarded-Proto', 'X-VeoVeo-Remote', 'X-VeoVeo-Startup'))
                and len(self.headers.get_all('Host') or ()) == 1):
            destination = bonjour.shortcut_url(self.headers['Host'])
            if destination:
                self.send_response(302)
                self.send_header('Location', destination)
                self.send_header('Cache-Control', 'no-store')
                self.send_header('Referrer-Policy', 'no-referrer')
                self.send_header('Content-Length', '0')
                self.end_headers()
                return
        # Package Center must not declare a web-only startup successful.
        # The local relay sends this probe through the same path as the UI.
        # A regular browser can still sign in during a worker interruption.
        if path == '/' and self.headers.get('X-VeoVeo-Startup') == '1' and os.getenv('VEO_DSM_ACCOUNT'):
            try:
                ready = update_client.rpc({'action': 'status'}).get('ready') is True
            except update_client.UpdateError:
                ready = False
            if not ready:
                return self.send_error_json(503, 'Recorder services are starting.')
        if path.startswith('/api/') or path.startswith('/live/'):
            self._stream_epoch = _session_epoch
            session = self.session() if path != '/api/login' else None
            if path != '/api/login' and not session:
                if path == '/api/state' and first_run.pending():
                    return self.send_json({'error': 'sign in required', 'setup_required': True}, 401)
                if path == '/api/state' and first_run.recovery_available():
                    flags = {'error': 'sign in required', 'recovery_available': True}
                    if self.via_tls:
                        flags['passkeys'] = True
                    if tailnet.supported() and not self.headers.get('X-VeoVeo-Remote'):
                        flags['dsm_console'] = 'image' if WEB_DIR == '/app/web' else VERSION
                    return self.send_json(flags, 401)
                return self.send_error_json(401, 'sign in required')
            if session and session.get('viewer'):
                if not screens.allowed(self.command, path):
                    return self.send_error_json(403, 'This screen can only view cameras.')
                self._stream_viewer = session
            return self.api_get(path, q)
        return self.static(path)

    do_HEAD = do_GET

    def local_ai(self, data=None):
        if (self.session() or {}).get('user') != first_run.administrator():
            return self.send_error_json(403, 'Administrator access required.')
        local = not self.headers.get('X-VeoVeo-Remote')
        host = self.headers.get('Host', '').lower()
        try:
            if data is None:
                return self.send_json(ai.service.status(local))
            if (not local or not host or self.headers.get('Origin', '').lower() not in
                    ('http://' + host, 'https://' + host)
                    or self.headers.get('Content-Type','').split(';')[0].strip().lower() != 'application/json'
                    or self.headers.get('Sec-Fetch-Site', 'same-origin') not in ('same-origin','none')):
                return self.send_json({'code':'local','error':'Use the local panel.'},403)
            return self.send_json(ai.service.change(data))
        except (ValueError, OSError, sqlite3.Error) as exc:
            code = str(exc)
            if code not in ('no_face','many_faces','quality','duplicate','consent','busy','unavailable','invalid'):
                code = 'unavailable' if isinstance(exc,(OSError,sqlite3.Error)) else 'invalid'
            return self.send_json({'code':code,'error':'Cannot complete this local AI request.'},400)

    def remote_access(self, data=None):
        if (self.session() or {}).get('user') != first_run.administrator():
            return self.send_error_json(403, 'Administrator access required.')
        if self.headers.get('X-VeoVeo-Remote'):
            if self.command == 'GET':
                return self.send_json({'ok': True, 'state': 'remote', 'enabled': True})
            return self.send_error_json(403, 'Use the local panel.')
        if self.command == 'GET':
            return self.send_json(tailnet.node.status())
        host = self.headers.get('Host', '').lower()
        if (not host or self.headers.get('Origin', '').lower() not in ('http://' + host, 'https://' + host)
                or self.headers.get('Content-Type', '').split(';')[0].strip().lower() != 'application/json'
                or self.headers.get('Sec-Fetch-Site', 'same-origin') not in ('same-origin', 'none')):
            return self.send_error_json(403, 'Use the local panel.')
        try:
            if isinstance(data, dict) and set(data) == {'action', 'dns'} and data['action'] == 'https_on':
                return self.send_json(tailnet.node.action('https_on', approved_dns=data['dns']))
            if not isinstance(data, dict) or set(data) != {'action'} or data['action'] == 'https_on':
                return self.send_error_json(400, 'Invalid remote access request.')
            return self.send_json(tailnet.node.action(data['action']))
        except (OSError, ValueError):
            return self.send_error_json(400, 'Unsupported remote access request.')

    def updates(self, data=None):
        if (self.session() or {}).get('user') != first_run.administrator():
            return self.send_error_json(403, 'Administrator access required.')
        try:
            if data is None:
                return self.send_json(update_client.rpc({'action': 'status'}))
            if (self.headers.get('Content-Type', '').split(';')[0].strip().lower() != 'application/json'
                    or self.headers.get('Sec-Fetch-Site', 'same-origin') not in ('same-origin', 'none')):
                return self.send_error_json(403, 'Use the VeoVeo update panel.')
            response = update_client.action(data)
            C.log('updates', 'Update request accepted', data['action'])
            return self.send_json(response)
        except update_client.UpdateError as exc:
            return self.send_json({'error': str(exc), 'code': str(exc)}, exc.code)

    def playback(self, query, media):
        # The faster scan uses the same data, disk, size and concurrency limits.
        # Longer windows reduce decoder transitions and only apply by request.
        scan = media and query.get('format') == ['scan']
        flat = scan or (media and query.get('format') == ['flat'])
        pictures = media and query.get('format') == ['pictures']
        recovery = not media and 'failed' in query
        keys = {'cam', 'start', 'format', 'at'} if flat or pictures else {'cam', 'start'}
        if pictures:
            if (self.command != 'GET' or self.headers.get('X-VeoVeo-Playback') != '1' or
                    self.headers.get('Sec-Fetch-Site', 'same-origin') not in ('same-origin', 'none')):
                return self.send_error_json(403, 'Use the VeoVeo player.')
            keys.add('rate')
        if recovery:
            keys.add('failed')
        if (set(query) != keys or any(len(v) != 1 for v in query.values())
                or not C.SAFE_ID.fullmatch(query['cam'][0])
                or not re.fullmatch(r'[0-9]{1,15}', query['start'][0])
                or ((flat or pictures) and not re.fullmatch(r'[0-9]{1,15}', query['at'][0]))
                or (pictures and query['rate'][0] not in ('0.5','1','1.5','2','2.5','3','4'))
                or (recovery and not re.fullmatch(r'[0-9]{1,15}', query['failed'][0]))):
            return self.send_error_json(400, 'Choose a camera and a recording time.')
        cam, start = query['cam'][0], int(query['start'][0])
        at = int(query['at'][0]) if flat or pictures else int(query['failed'][0]) if recovery else start
        if not 0 < start <= at <= C.now_ms():
            return self.send_error_json(400, 'Invalid recording time.')
        with ExitStack() as stack:
            try:
                root = C.recording_root()
                if root not in C.ALLOWED_ROOTS or not os.path.isdir(root) or os.path.islink(root):
                    raise FileNotFoundError
                row = _playback_segment(cam, start, media or recovery)
                if row is not None:
                    if not isinstance(row['path'], str) or not C.root_ok(row['path']):
                        raise FileNotFoundError
                    # Pin the indexed file through retention, with the same scoped
                    # no-follow opens and identity checks as recording diagnostics.
                    fd, _ = stack.enter_context(filmstrip._open(row))
                    fix = _timing(fd, row['dur_ms'], playback=True)
                    duration = fix.duration_ms if fix else row['dur_ms']
                    # Old indexes can extend a one-minute file over many later
                    # intervals. Never loop over its fictitious tail in a gap.
                    if not media and start >= row['start_ms'] + duration:
                        row = None
            except (OSError, ValueError, sqlite3.Error):
                return self.send_error_json(503, 'Recording storage unavailable.')
            if recovery:
                point = _resume_point(fd, at-start, duration, fix) if row is not None and at < start+duration else None
                return self.send_json({'resume_ms': start + point if point is not None else None})
            if row is None:
                if media:
                    return self.send_error_json(404, 'Recording unavailable.')
                return self.send_json({'start_ms': None, 'end_ms': None})
            if not media:
                return self.send_json({'start_ms': row['start_ms'], 'end_ms': row['start_ms'] + duration})
            if pictures:
                # Only a pinned recording with an unambiguous time mapping.
                # A first-frame hold is a constant offset for later frames.
                # A rebuilt clock has no such mapping to the source.
                if at >= start+duration or (fix and (fix.rebuilt or not 0 < fix.shift_ms <= 6000)):
                    return self.send_error_json(409, 'Preview unavailable.')
                from . import live_recovery
                return live_recovery.recorded(self, cam, fd, at-start, duration, float(query['rate'][0]),
                                              lead_ms=fix.shift_ms if fix else 0)
            if flat:
                remaining = start + duration - at
                if remaining <= 0:
                    return self.send_error_json(400, 'Invalid recording time.')
                try:
                    f = _flat_window(stack, fd, at - start, remaining, fix, scan=scan)
                except (OSError, subprocess.SubprocessError):
                    return self.send_error_json(503, 'Playback window unavailable.')
            else:
                f = stack.enter_context(os.fdopen(fd, 'rb', closefd=False))
                if fix:
                    return self.stream_file(f, 'playback.mp4', 'video/mp4', 'private, no-store', None, fix.patches)
            return self.stream_file(f, 'playback.mp4', 'video/mp4', 'private, no-store', None)

    def api_get(self, path, q):
        one = lambda k, d=None: (q.get(k) or [d])[0]
        if path == '/api/state':
            state = full_state()
            if getattr(self, '_stream_viewer', None):
                return self.send_json(screens.public_state(state))
            recovery = first_run.recovery_available()
            available = update_client.notices.available
            if recovery or available:
                with _account_lock:
                    session = self.session()
                    if not session:
                        return self.send_error_json(401, 'sign in required')
                    if session['user'] == first_run.administrator():
                        if recovery:
                            state.update(recovery_available=True, recovery_saved=C.setting(first_run.RECOVERY_SAVED) == '1')
                        if available:
                            state['update_available'] = available
            return self.send_json(state)
        if path == '/api/tailscale':
            return self.remote_access()
        if path == '/api/ai':
            return self.local_ai()
        if path == '/api/updates':
            return self.updates()
        if path == '/api/me':
            session = self.session()
            if not session:
                return self.send_error_json(401, 'sign in required')
            info = {'user': session['user'], 'admin': session['user'] == first_run.administrator()}
            if info['admin'] and tailnet.supported():
                if self.via_tls:
                    info['passkeys'] = True
                elif not self.headers.get('X-VeoVeo-Remote'):
                    info['dsm_console'] = 'image' if WEB_DIR == '/app/web' else VERSION
            return self.send_json(info)
        if path == '/api/filmstrip':
            return filmstrip.serve(self, q)
        if path in ('/api/playback', '/api/playback.mp4'):
            return self.playback(q, media=path.endswith('.mp4'))
        if path == '/api/recording-check':
            from . import record_check
            cid = one('cam', '')
            if not C.SAFE_ID.fullmatch(cid):
                return self.send_error_json(400, 'Select a camera.')
            if not C.db().execute('SELECT 1 FROM cameras WHERE id=?', (cid,)).fetchone():
                return self.send_error_json(404, 'Camera unavailable.')
            return self.send_json(record_check.check(cid))
        if path == '/api/ready':
            cid = one('cam', '')
            if not C.SAFE_ID.fullmatch(cid):
                return self.send_error_json(400, 'Select a camera.')
            ready = {q:fresh_output(os.path.join(C.live_dir(cid, q), 'index.m3u8'))
                     for q in ('main', 'sub')}
            if picture := picture_path(cid):
                ready['picture'] = fresh_output(picture)
            return self.send_json(ready)
        if path == '/api/next':
            cam = one('cam')
            stamp = int(one('start', 0))
            row = C.db().execute('SELECT start_ms FROM segments WHERE cam=? AND start_ms>? '
                                 'ORDER BY start_ms LIMIT 1', (cam, stamp)).fetchone()
            return self.send_json({'start_ms': row[0] if row else None})
        if path == '/api/timeline':
            cam = one('cam')
            start, end = int(one('start', 0)), int(one('end', 0))
            if not cam or not end:
                return self.send_error_json(400, 'cam, start and end are required')
            return self.send_json(timeline(cam, start, end))
        if match := re.fullmatch(r'/api/events/([0-9]{1,18})/window', path):
            from . import event_video
            cam, start = one('cam', ''), one('start', '')
            if not C.SAFE_ID.fullmatch(cam) or not re.fullmatch(r'[0-9]{1,15}', start):
                return self.send_error_json(400, 'Choose an event.')
            result = event_video.window(int(match[1]), cam, int(start), _clip_interval)
            return self.send_json(result or {'start_ms':None})
        if path == '/api/events':
            cam, limit = one('cam'), min(500, int(one('limit', 100)))
            start, end = int(one('start', 0)), int(one('end', C.now_ms()))
            sql = ('SELECT e.*, c.name, a.labels,a.matches,a.description, f.seen_ms, f.region, '
                   'COALESCE(p.until_ms, 0) AS protected_until_ms '
                   'FROM events e JOIN cameras c ON c.id = e.cam '
                   'LEFT JOIN event_ai a ON a.event_id=e.id '
                   'LEFT JOIN event_frame f ON f.event_id=e.id '
                   'LEFT JOIN event_protection p ON p.event_id = e.id AND p.until_ms > ? '
                   'WHERE e.start_ms >= ? AND e.start_ms < ?')
            args = [C.now_ms(), start, end]
            if one('protected') == '1':
                sql += ' AND p.event_id IS NOT NULL'
            if cam and cam != 'all':
                sql += ' AND e.cam=?'
                args.append(cam)
            sql += ai.label_filter(one('label','')) + ' ORDER BY e.start_ms DESC LIMIT ?'
            args.append(limit)
            rows = C.db().execute(sql, args).fetchall()
            return self.send_json(ai.include_results(rows))
        if path == '/api/log':
            rows = C.db().execute('SELECT * FROM log ORDER BY id DESC LIMIT 120').fetchall()
            entries = []
            for row in rows:
                entry = dict(row)
                for key in ('source', 'message', 'detail'):
                    entry[key] = C.redact_streams(entry[key])
                if entry['message'] == 'Created the first user':
                    entry['detail'] = ''  # earlier versions logged the initial password
                entries.append(entry)
            return self.send_json(entries)
        if path == '/api/storage':
            return self.send_json(storage.usage())
        if path.startswith('/api/thumb/'):
            ev = C.db().execute(
                'SELECT e.cam,e.thumb,e.start_ms,e.end_ms,f.seen_ms FROM events e '
                'JOIN cameras c ON c.id=e.cam LEFT JOIN event_frame f ON f.event_id=e.id '
                'WHERE e.id=?', (path.split('/')[-1].split('.')[0],)).fetchone()
            # Older viewers send only the numeric id and a cache buster.
            # Bind newer requests to the same event and revision the user saw,
            # even if an id was reused or analysis selected a different frame.
            if not ev or (ev['thumb'] is not None and not C.root_ok(ev['thumb'])):
                return self.send_error_json(404, 'no thumbnail')
            if ('cam' in q or 'start' in q) and (
                    q.get('cam') != [ev['cam']] or q.get('start') != [str(ev['start_ms'])] or
                    q.get('v') != [str(ev['seen_ms'] or ev['start_ms'])]):
                return self.send_error_json(404, 'no thumbnail')
            return self.send_picture(ev['thumb'], ev)
        if path.startswith('/api/snapshot/'):
            cam = path.split('/')[-1].split('.')[0]
            if not C.SAFE_ID.match(cam):
                return self.send_error_json(400, 'bad camera')
            return self.send_picture(os.path.join(C.LIVE_DIR, 'live', cam, 'snapshot.jpg'))
        if path == '/api/clip.mp4':
            cam, start, dur = one('cam'), int(one('start', 0)), int(one('dur', 300000))
            if not cam or not C.SAFE_ID.fullmatch(cam) or not 0 < start <= C.now_ms():
                return self.send_error_json(400, 'cam and start are required')
            clip = build_clip(cam, start, dur, playback=q.get('clock') == ['review'])
            if not clip:
                return self.send_error_json(404, 'no recording for that time')
            return self.send_file(clip, 'video/mp4',
                                  download=one('download') and monitor.filename(cam, start))
        if path.startswith('/live/'):
            parts = path.split('/')          # /live/<cam>/<quality>/<file>
            if len(parts) != 5 or not C.SAFE_ID.fullmatch(parts[2]):
                return self.send_error_json(404, 'not found')
            if parts[3] == 'picture':
                picture = picture_path(parts[2])
                if (not picture or not fresh_output(picture) or
                        not re.fullmatch(r'index[.]m3u8|s[0-9]+[.]ts', parts[4])):
                    return self.send_error_json(404, 'not found')
            elif parts[3] not in ('main', 'sub') and not preview.allowed(parts[2], parts[3]):
                return self.send_error_json(404, 'not found')
            fname = os.path.basename(parts[4])
            if not re.match(r'^[A-Za-z0-9_.-]+$', fname):
                return self.send_error_json(400, 'bad name')
            fpath = os.path.join(C.live_dir(parts[2], parts[3]), fname)
            ctype = ('application/vnd.apple.mpegurl' if fname.endswith('.m3u8') else
                     'video/mp2t' if fname.endswith('.ts') else
                     'video/iso.segment' if fname.endswith('.m4s') else 'video/mp4')
            return self.send_file(fpath, ctype)
        return self.send_error_json(404, 'unknown endpoint')

    def sign_in(self, user):
        token = secrets.token_urlsafe(24)
        with _account_lock:
            for old, session in list(SESSIONS.items()):
                if session['expires'] <= time.time():
                    SESSIONS.pop(old, None)
            C.db().execute('INSERT OR REPLACE INTO sessions(token, user, expires_ms) VALUES (?,?,?)',
                           (hashlib.sha256(token.encode()).hexdigest(), user,
                            C.now_ms() + SESSION_TTL * 1000))
            C.db().execute('DELETE FROM sessions WHERE expires_ms < ?', (C.now_ms(),))
            SESSIONS[token] = {'user': user, 'expires': time.time() + SESSION_TTL}
        secure = '; Secure' if self.via_tls or self.headers.get('X-Forwarded-Proto') == 'https' else ''
        return self.send_json({'ok': True, 'user': user}, headers={
            'Set-Cookie': self.cookie_name() + '=%s; HttpOnly; SameSite=Strict; Path=/; Max-Age=%d%s' % (token, SESSION_TTL, secure)})

    def setup_account(self, action):
        origin = self.headers.get('Origin')
        host = self.headers.get('Host', '').lower()
        protected = action != 'setup'
        if (self.headers.get('Content-Type', '').split(';')[0].strip().lower() != 'application/json'
                or self.headers.get('Sec-Fetch-Site', 'same-origin') not in ('same-origin', 'none')
                or (protected and (not origin or not host))
                or (origin and origin.lower() not in ('http://' + host, 'https://' + host))):
            self.close_connection = True
            if protected:
                return self.send_json({'ok': False, 'code': 'generic'}, 403)
            return self.send_error_json(403, 'Use the VeoVeo setup page.')
        length = self.headers.get('Content-Length', '')
        if not re.fullmatch('[0-9]{1,5}', length) or not 0 < int(length) <= 8192:
            self.close_connection = True
            if protected:
                return self.send_json({'ok': False, 'code': 'generic'}, 413)
            return self.send_error_json(413, 'Invalid setup request size.')
        if action in ('account', 'recovery-file'):
            return self.login(self.body_json(), action=action)
        if action == 'recover':
            return self.recover_account(self.body_json())
        error = first_run.claim(self.body_json())
        if error:
            return self.send_json({'ok': False, 'code': error}, 409 if error == 'closed' else 400)
        return self.sign_in('admin')

    def recover_account(self, data):
        with _account_lock:
            if _active_changes:
                return self.send_json({'ok': False, 'code': 'generic'}, 409)
            error = first_run.recover(data, WEB_DIR)
            if error:
                return self.send_json({'ok': False, 'code': error}, 400)
            return self.account_changed('Local administrator recovered')

    def account_changed(self, message):
        """Called under the account lock after revoking persisted sessions."""
        revoke_access(message, persisted=True)
        return self.send_json({'ok': True}, headers={'Set-Cookie': self.clear_cookie()})

    def login(self, data, *, action='login'):
        protected = action != 'login'
        change = action == 'account'
        if protected:
            with _account_lock:
                session = self.session()
                if not session:
                    return self.send_json({'ok': False, 'code': 'session'}, 401)
                user = session['user']
                if user != first_run.administrator() or (not change and not first_run.recovery_available()):
                    return self.send_json({'ok': False, 'code': 'admin' if change else 'generic'}, 403)
                if change and _active_changes:
                    return self.send_json({'ok': False, 'code': 'busy'}, 429)
        else:
            user = data.get('user', 'admin')
        # Bound both KDF concurrency and sustained login work across the LAN.
        if not _login_slots.acquire(blocking=False):
            if protected:
                return self.send_json({'ok': False, 'code': 'busy'}, 429)
            return self.send_error_json(429, 'Please wait before signing in again.')
        try:
            started = time.monotonic()
            epoch = _session_epoch
            password = data.get('current' if change else 'password')
            valid = False
            if isinstance(user, str) and isinstance(password, str) and len(user) <= 128 and len(password) <= 1024:
                try:
                    row = C.db().execute('SELECT * FROM users WHERE name=?', (user,)).fetchone()
                    valid = row and C.check_password(password, row['hash'], row['salt'])
                except UnicodeError:
                    pass
            time.sleep(max(0, 0.35 - (time.monotonic() - started)))
            with _account_lock:
                if protected:
                    if epoch != _session_epoch or self._session(verify=True) is not session or session['user'] != user:
                        return self.send_json({'ok': False, 'code': 'session'}, 401)
                    if not valid:
                        return self.send_json({'ok': False, 'code': 'current' if change else 'password'}, 400)
                    if change:
                        if _active_changes:
                            return self.send_json({'ok': False, 'code': 'busy'}, 429)
                        error = first_run.change_account(data, row)
                        if error:
                            status = {'session': 401, 'storage': 503}.get(error, 400)
                            return self.send_json({'ok': False, 'code': error}, status)
                        return self.account_changed('Local administrator updated')
                    if user != first_run.administrator() or row != C.db().execute(
                            'SELECT * FROM users WHERE name=?', (user,)).fetchone():
                        return self.send_json({'ok': False, 'code': 'generic'}, 403)
                    return self.send_recovery_file()
                if not valid or epoch != _session_epoch:
                    return self.send_error_json(401, 'Wrong user name or password.')
                return self.sign_in(row['name'])
        finally:
            _login_slots.release()

    def send_recovery_file(self):
        # The account lock covers the final authorization check through the 44-byte response.
        data = first_run.recovery_file(WEB_DIR)
        if data is None:
            return self.send_json({'ok': False, 'code': 'generic'}, 503)
        self.send_response(200)
        self.send_header('Content-Type', 'text/plain; charset=us-ascii')
        self.send_header('Content-Disposition', 'attachment; filename="' + first_run.RECOVERY_FILE + '"')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        self.wfile.write(data)
        try:
            C.set_setting(first_run.RECOVERY_SAVED, '1')
        except sqlite3.Error:
            # Only the reminder is affected. The response has already been sent.
            pass

    def do_POST(self):
        u = urlparse(self.path)
        path = u.path
        if path == '/api/passkeys':
            return passkeys.serve(self)
        if path == '/api/link':
            return screens.serve(self)
        if path in ('/api/setup', '/api/recover', '/api/recovery-file', '/api/account'):
            return self.setup_account(path.split('/')[-1])
        if path == '/api/login':
            length = self.headers.get('Content-Length') or '0'
            if not re.fullmatch('[0-9]{1,5}', length) or int(length) > 8192:
                self.close_connection = True
                return self.send_error_json(413, 'Invalid login request size.')
            return self.login(self.body_json())
        if path == '/api/tailscale':
            length = self.headers.get('Content-Length', '')
            if not re.fullmatch('[0-9]{1,4}', length) or not 0 < int(length) <= 256:
                self.close_connection = True
                return self.send_error_json(413, 'Invalid remote access request size.')
        if path == '/api/ai':
            length = self.headers.get('Content-Length', '')
            if not re.fullmatch('[0-9]{1,6}', length) or not 0 < int(length) <= 900000:
                self.close_connection = True
                return self.send_error_json(413, 'Invalid local AI request size.')
        if path.endswith('/webrtc') and int(self.headers.get('Content-Length') or 0) > 65536:
            self.close_connection = True
            return self.send_error_json(413, 'Offer too large.')
        # HTTP/1.1 reuses this connection. Even a body containing only {}
        # must be consumed before the browser requests its next page.
        return self._post(path)

    @_authenticated_change
    def _post(self, path, data):
        if path == '/api/tailscale':
            return self.remote_access(data)
        if path == '/api/ai':
            return self.local_ai(data)
        if path == '/api/updates':
            return self.updates(data)
        compare = re.fullmatch(r'/api/cameras/([a-z0-9_-]{1,32})/compare', path)
        if compare:
            from . import record_check
            host = self.headers.get('Host', '').lower()
            if (self.headers.get('X-VeoVeo-Remote') or not host
                    or self.headers.get('Origin', '').lower() not in ('http://' + host, 'https://' + host)
                    or self.headers.get('Content-Type', '').split(';')[0].strip().lower() != 'application/json'
                    or self.headers.get('Sec-Fetch-Site', 'same-origin') not in ('same-origin', 'none')
                    or (self.session() or {}).get('user') != first_run.administrator()):
                return self.send_error_json(403, 'Use the local administrator panel.')
            return self.send_json(record_check.compare_inputs(compare[1]))
        rtc = re.fullmatch(r'/api/cameras/([a-z0-9_-]{1,32})/webrtc', path)
        if rtc:
            if (self.headers.get('Content-Type', '').split(';')[0].strip().lower() != 'application/json'
                    or self.headers.get('Sec-Fetch-Site', 'same-origin') not in ('same-origin', 'none')):
                return self.send_error_json(403, 'Use the VeoVeo player.')
            if data.get('action') == 'recover-picture':
                from . import live_recovery
                return live_recovery.serve(self, rtc[1], self.session(), data.get('viewer'))
            status, result = realtime.request(rtc[1], self.session(), data)
            return self.send_json(result if status==200 else {'ok':False,'code':result}, status)
        if path == '/api/logout':
            with _account_lock:
                session = self.session()
                if session and session.get('viewer'):
                    screens.revoke(session['id'])
                else:
                    realtime.logout(session)
                m = self.session_cookie()
                if m:
                    SESSIONS.pop(m.group(1), None)
                    C.db().execute('DELETE FROM sessions WHERE token=?', (hashlib.sha256(m.group(1).encode()).hexdigest(),))
            return self.send_json({'ok': True}, headers={'Set-Cookie': self.clear_cookie()})
        if path in ('/api/cameras/discover', '/api/cameras/profiles'):
            try:
                if path.endswith('/discover'):
                    return self.send_json(onboarding.devices(self.session()))
                return self.send_json(onboarding.profile_list(data, self.session()))
            except onboarding.SetupError as exc:
                return self.send_json({'ok': False, 'code': exc.code}, 400)
        extension = re.fullmatch(r'/api/cameras/([a-z0-9_-]{1,32})/(preview|refresh-profiles|hold)', path)
        if extension:
            cid, action = extension.groups()
            try:
                if action == 'preview':
                    viewer = data.get('viewer', '')
                    if not isinstance(viewer, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{0,64}',viewer):
                        raise ValueError('Invalid viewer ID.')
                    return self.send_json(preview.request(cid,data.get('quality'),self.session(),
                                                          bool(data.get('release')),viewer=viewer))
                if action == 'hold':
                    return self.send_json(bookmarks.change(cid, data))
                return self.send_json(onboarding.refresh_profiles(cid))
            except onboarding.SetupError as exc:
                return self.send_json({'ok':False,'code':exc.code},400)
            except ValueError as exc:
                return self.send_error_json(400,str(exc))
        match = re.fullmatch(r'/api/cameras/([a-z0-9_-]{1,32})/streams', path)
        if match:
            return self.connect_camera(data, create=True, replace=match.group(1))
        if path == '/api/cameras/test':
            return self.connect_camera(data)
        if path == '/api/cameras':
            return self.connect_camera(data, create=True)
        if re.match(r'^/api/cameras/[^/]+/reconnect$', path):
            cam_id = path.split('/')[3]
            if not C.db().execute('SELECT id FROM cameras WHERE id=?', (cam_id,)).fetchone():
                return self.send_error_json(404, 'no such camera')
            C.set_setting('reconnect_' + cam_id, C.now_ms())
            C.log('web', 'Reconnect requested', cam_id)
            return self.send_json({'ok': True})
        if path == '/api/retention/run':
            # Only the storage worker mounts the volume read/write for cleanup.
            C.set_setting('request_cleanup', C.now_ms())
            return self.send_json({'ok':True, 'queued':True, 'interval_seconds':storage.INTERVAL})
        return self.send_error_json(404, 'unknown endpoint')

    @_authenticated_change
    def do_PATCH(self, data):
        path = urlparse(self.path).path
        m = re.fullmatch(r'/api/events/([0-9]{1,18})', path)
        if m:
            return protection.patch(self, int(m.group(1)), data)
        if path == '/api/settings':
            db = C.db()
            try:
                with db:
                    db.execute('BEGIN IMMEDIATE')
                    if 'root' in data:
                        choice = str(data['root'])
                        if choice not in C.allowed_root_choices():
                            raise ValueError('Choose a recording folder mounted on this server.')
                        if choice != C.recording_root():
                            if db.execute('SELECT 1 FROM cameras UNION ALL SELECT 1 FROM segments LIMIT 1').fetchone():
                                return self.send_error_json(409, 'Choose the recording folder before adding cameras.')
                            C.set_setting('root', choice)
                            C.log('web', 'Recording folder changed', choice)
                    monitor.apply_settings(data)
                    storage.apply_settings(data)
            except (ValueError, TypeError, OverflowError) as exc:
                return self.send_error_json(400, str(exc))
            return self.send_json(full_state()['settings'])
        m = re.match(r'^/api/cameras/([^/]+)$', path)
        if m:
            return self.update_camera(m.group(1), data)
        return self.send_error_json(404, 'unknown endpoint')

    @_authenticated_change
    def do_DELETE(self, _data):
        m = re.match(r'^/api/cameras/([^/]+)$', urlparse(self.path).path)
        if not m:
            return self.send_error_json(404, 'unknown endpoint')
        cam_id = m.group(1)
        row = C.db().execute('SELECT name FROM cameras WHERE id=?', (cam_id,)).fetchone()
        if not row:
            return self.send_error_json(404, 'no such camera')
        C.db().execute('DELETE FROM cameras WHERE id=?', (cam_id,))
        C.db().execute('DELETE FROM settings WHERE k=?', ('stream_meta_' + cam_id,))
        preview.stop_camera(cam_id)
        realtime.stop_camera(cam_id)
        C.log('web', 'Camera removed', '%s (recordings kept)' % row['name'])
        return self.send_json({'ok': True})

    # -- camera operations --
    def connect_camera(self, data, create=False, replace=None):
        try:
            main, sub, source, profiles, endpoint = onboarding.resolve(data, self.session())
        except onboarding.SetupError as exc:
            return self.send_json({'ok': False, 'code': exc.code}, 400)
        except ValueError as e:
            return self.send_json({'ok': False, 'error': str(e), 'code': 'invalid_url'}, 400)
        stream = 'main'
        try:
            info = C.stream_info(main, timeout=20)
            if not info['width'] or not info['height']:
                raise RuntimeError('missing resolution')
            stream = 'sub'
            sub_info = C.stream_info(sub, timeout=15) if sub else None
            if sub_info and (not sub_info['width'] or not sub_info['height']):
                raise RuntimeError('missing resolution')
        except (OSError, RuntimeError, subprocess.TimeoutExpired, ValueError, KeyError) as e:
            if isinstance(e, subprocess.TimeoutExpired):
                code, message = 'timeout', 'The camera did not answer in time.'
            elif '401' in str(e) or 'unauthorized' in str(e).lower():
                code, message = 'credentials', 'The camera rejected the RTSP user name or password.'
            else:
                code, message = 'unavailable', 'Could not read the camera stream. Check its RTSP URL.'
            # FFprobe diagnostics may contain the whole URL, including credentials.
            return self.send_json({'ok': False, 'error': message, 'code': code, 'stream': stream},
                                  400 if create else 200)
        if not create:
            return self.send_json({'ok': True, 'info': info, 'sub_info': sub_info})
        try:
            result = onboarding.save(data, main, sub, info, sub_info, source, replace, profiles, endpoint)
            if replace:
                realtime.stop_camera(replace)
            return self.send_json(result)
        except onboarding.SetupError as exc:
            return self.send_json({'ok': False, 'code': exc.code}, 409)

    def update_camera(self, cam_id, data):
        cam = C.db().execute('SELECT * FROM cameras WHERE id=?', (cam_id,)).fetchone()
        if not cam:
            return self.send_error_json(404, 'no such camera')
        sets, args = [], []
        def put(col, val):
            sets.append('%s=?' % col)
            args.append(val)
        if 'name' in data and str(data['name']).strip():
            put('name', str(data['name']).strip()[:60])
        for col in ('recording', 'audio', 'motion_enabled', 'enabled'):
            if col in data:
                put(col, 1 if data[col] else 0)
        for col, lo, hi in (('sensitivity', 0, 100), ('min_duration', 1, 60), ('cooldown', 0, 600)):
            if col in data:
                put(col, max(lo, min(hi, int(data[col]))))
        if 'zones' in data:
            zones = [{'x': float(z['x']), 'y': float(z['y']), 'w': float(z['w']), 'h': float(z['h']),
                      'label': str(z.get('label', 'Ignore zone'))[:40]}
                     for z in list(data['zones'])[:12]]
            put('zones', json.dumps(zones))
        if not sets:
            return self.send_json({'ok': True})
        args.append(cam_id)
        C.db().execute('UPDATE cameras SET %s WHERE id=?' % ','.join(sets), args)
        if 'audio' in data or 'enabled' in data:
            realtime.stop_camera(cam_id)
        if 'recording' in data:
            C.log(cam['name'], 'Recording turned %s' % ('on' if data['recording'] else 'off'))
        return self.send_json({'ok': True})

    # -- static UI --
    def static(self, path):
        rel = path.lstrip('/') or 'index.html'
        root = os.path.realpath(WEB_DIR)
        full = os.path.realpath(os.path.join(root, rel))
        if os.path.commonpath((root, full)) != root or not os.path.isfile(full):
            full = os.path.join(root, 'index.html')
        cache = 'no-cache' if full.endswith(('.html', '.css', '.js')) else 'max-age=600'
        return self.send_file(full, cache=cache)


class SecureHandler(Handler):
    # Only the private Unix listener is routed here. LAN request headers
    # can never turn an HTTP connection into a WebAuthn relying party.
    via_tls = True


def private_services():
    if not tailnet.supported():
        return []
    from . import dsm_recovery
    servers = []
    for path, cls in [(dsm_recovery.CONSOLE, dsm_recovery.Console),
                      (tailnet.ROOT / 'https.sock', SecureHandler)]:
        try:
            servers.append(dsm_recovery.start(path, cls))
        except (OSError, RuntimeError):
            C.log('web', 'Optional account service could not start', level='warning')
    return servers


class _LoopbackServer(ThreadingHTTPServer):
    """The Mac dashboard has no public DNS name. Never await a PTR lookup."""
    def server_bind(self):
        if self.server_address[0] != '127.0.0.1':
            raise ValueError('Local recorder only')
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def main(*, local_ready=None):
    C.init_db()
    C.ensure_dirs()
    bootstrap_user()
    host = '127.0.0.1' if native.BUNDLED else '0.0.0.0'
    srv = (_LoopbackServer if native.BUNDLED else ThreadingHTTPServer)((host, C.PORT), Handler)
    if native.BUNDLED:
        C.PORT = srv.server_address[1]
    srv.daemon_threads = True
    services = private_services()
    update_client.ready()
    C.log('web', 'Web interface started', 'Local recorder' if native.BUNDLED else 'http://0.0.0.0:%d · UI %s' % (C.PORT, WEB_DIR))
    monitor.start(camera_states, storage)
    stopped = threading.Event()
    try:
        if not native.BUNDLED:
            if bonjour.endpoint():
                threading.Thread(target=bonjour.announce, args=(stopped,), name='lan-lease', daemon=True).start()
            update_client.notices.start(VERSION)
            tailnet.node.resume()
        ai.service.start()
        if native.BUNDLED and local_ready:
            local_ready(C.PORT)
        srv.serve_forever()
    finally:
        stopped.set()
        bonjour.WAKE.set()
        ai.service.stop()
        update_client.notices.stop()
        tailnet.node.shutdown()
        for service in services:
            service.shutdown()
            service.server_close()
        realtime.shutdown()
        preview.shutdown()
        srv.server_close()
