"""Small, on-demand previews from closed, indexed recordings only."""
from collections import OrderedDict
from contextlib import contextmanager
import os
import re
import stat
from statistics import median_low
import struct
import subprocess
import threading
import time
from typing import NamedTuple

from . import common as C


_CLOSED = re.compile(r'\d{4}-\d{2}-\d{2}/\d{2}/(?:\d{4}|\d{13}-[a-f0-9]{16}-\d{8,})\.mp4')
_MAX_BYTES = 128 * 1024
_FRAMES = 80  # At most 10 MiB of JPEG data, never persisted.
_INTERVAL = .25
_cache = OrderedDict()
_lock = threading.Lock()
_decoder = threading.Lock()
_next_start = 0


class TimingFix(NamedTuple):
    duration_ms: int
    patches: tuple[tuple[int, bytes], ...]
    shift_ms: int


def _metadata(fd):
    """Read top-level metadata boxes in recorder order, skipping all media."""
    pos, size = 0, os.fstat(fd).st_size
    budget = 2 * 1024**2
    following = {b'ftyp': b'moov', b'moov': b'moof', b'moof': b'mdat', b'mdat': b'moof'}
    expected = b'ftyp'
    while pos < size:
        length, kind = struct.unpack('>I4s', os.pread(fd, 8, pos))
        last_index = kind == b'mfra' and expected == b'moof' and pos+length == size
        if length < 8 or pos+length > size or (kind != expected and not last_index):
            raise ValueError
        body = None
        if kind != b'mdat':
            budget -= length
            if budget < 0:
                raise ValueError
            body = os.pread(fd, length-8, pos+8)
            if len(body) != length-8:
                raise ValueError
        yield kind, pos, length, body
        pos += length
        if last_index:
            return
        expected = following[kind]
    if expected != b'moof':
        raise ValueError


def _boxes(data, origin=0):
    """Direct children only. Offsets point to payloads, not box headers."""
    pos = 0
    while pos < len(data):
        size, kind = struct.unpack_from('>I4s', data, pos)
        if size < 8 or pos + size > len(data):
            raise ValueError
        yield kind, origin + pos + 8, data[pos+8:pos+size]
        pos += size


def _box(data, kind, origin=0):
    # Missing and duplicate required boxes are both ambiguous.
    (result,) = ((offset, buf) for name, offset, buf in _boxes(data, origin) if name == kind)
    return result


def _tracks(movie):
    tracks = {}
    for name, _, trak in _boxes(movie):
        if name != b'trak':
            continue
        _, tkhd = _box(trak, b'tkhd')
        _, mdia = _box(trak, b'mdia')
        _, mdhd = _box(mdia, b'mdhd')
        _, hdlr = _box(mdia, b'hdlr')
        if tkhd[0] not in (0, 1) or mdhd[0] not in (0, 1):
            raise ValueError
        track, = struct.unpack_from('>I', tkhd, 12 + 8*tkhd[0])
        scale, = struct.unpack_from('>I', mdhd, 12 + 8*mdhd[0])
        kind = hdlr[8:12]
        if (not track or not scale or kind in tracks or kind not in (b'vide', b'soun')
                or any(track == ident for ident, _ in tracks.values())):
            raise ValueError
        tracks[kind] = track, scale
    if b'vide' not in tracks:
        raise ValueError
    return tracks[b'vide'], tracks.get(b'soun', (None, 0))


def _run(traf, origin):
    """The recorder writes one trun per traf, default-base-is-moof, no B-frame offsets."""
    h, header = _box(traf, b'tfhd', origin)
    d, decode = _box(traf, b'tfdt', origin)
    r, run = _box(traf, b'trun', origin)
    flags, track, default, size, _ = struct.unpack('>IIIII', header)
    version, base = struct.unpack('>IQ', decode)
    options, count, offset = struct.unpack_from('>IIi', run)
    if (flags != 0x20038 or version != 0x01000000 or options & ~0x305 or not options & 1
            or not 0 < count <= 16384 or not default):
        raise ValueError
    start = 16 if options & 4 else 12
    explicit = bool(options & 0x100)
    sizes = bool(options & 0x200)
    stride = 4 * (explicit + sizes)
    if len(run) != start + count * stride:
        raise ValueError
    durations = ([struct.unpack_from('>I', run, start+i*stride)[0] for i in range(count)]
                 if explicit else [default] * count)
    length = (sum(struct.unpack_from('>I', run, start+4*explicit+i*stride)[0] for i in range(count))
              if sizes else size * count)
    if not length or not min(durations) or default != durations[0]:
        raise ValueError
    return track, base, durations, offset, length, h+8, d+4, r+start if explicit else None


def _random_access(index, origin, video, times):
    """Only adjust v1 video seek entries that agree with their fragment."""
    seen = set()
    for kind, pos, table in _boxes(index, origin):
        if kind == b'mfro':
            continue
        version, track, widths, count = struct.unpack_from('>IIII', table)
        if (kind != b'tfra' or track in seen or version != 0x01000000 or widths or count > 4096
                or len(table) != 16+19*count):
            raise ValueError
        seen.add(track)
        if track != video:
            continue
        for n in range(count):
            entry = 16+19*n
            stamp, moof = struct.unpack_from('>QQ', table, entry)
            if times.get(moof) != stamp:
                raise ValueError
            if stamp:
                yield pos+entry, stamp


def timing_fix(fd, indexed_ms):
    """Describe a virtual correction of one stretched first picture, never modify the file.

    The affected FFmpeg recordings have a long first video sample followed
    by normal cadence. The independently timed audio still spans the minute.
    Read bounded metadata only, leave the descriptor and every mdat intact.
    """
    try:
        tracks = {}
        times = {}
        stamps = []
        frames = []
        first = None
        sample_budget = 65536
        for kind, pos, length, body in _metadata(fd):
            if kind == b'moov':
                (video, scale), (audio, audio_scale) = _tracks(body)
                tracks[video] = 0
                if audio:
                    tracks[audio] = 0
            elif kind == b'mdat':
                if length != payload+8:
                    return None
            elif kind == b'mfra':
                stamps.extend(_random_access(body, pos+8, video, times))
            elif kind == b'moof':
                payload = 0
                seen = set()
                for name, origin, traf in _boxes(body, pos+8):
                    if name != b'traf':
                        continue
                    track, base, samples, offset, chunk, default, tfdt, trun = _run(traf, origin)
                    sample_budget -= len(samples)
                    if (sample_budget < 0 or track in seen or tracks.get(track) != base
                            or offset != length+8+payload):
                        return None
                    seen.add(track)
                    payload += chunk
                    tracks[track] += sum(samples)
                    if track != video:
                        continue
                    if not frames:
                        if trun is None or samples[0] < scale:
                            return None
                        first = default, trun
                    else:
                        stamps.append((tfdt, base))
                    times[pos] = base
                    frames.extend(samples)
                if not payload:
                    return None
        if not first or len(frames) < 32:
            return None
        nominal = median_low(frames[1:])
        excess = frames[0] - nominal
        if (excess < scale or not 2*nominal <= scale <= 120*nominal
                or any(abs(n-nominal) > nominal//2 for n in frames[1:])):
            return None
        raw_ms = round(tracks[video]*1000 / scale)
        corrected = round((tracks[video]-excess)*1000 / scale)
        if min(abs(indexed_ms-raw_ms), abs(indexed_ms-corrected)) > 1000:
            return None
        if audio:
            audio_ms = round(tracks[audio]*1000 / audio_scale)
            if abs(corrected-audio_ms) > 1000 or abs(corrected-audio_ms) >= abs(raw_ms-audio_ms):
                return None
        elif excess < 30*scale or abs(corrected-C.SEGMENT_SECONDS*1000) > 1000:
            return None
        patches = [(offset, struct.pack('>I', nominal)) for offset in first]
        patches.extend((offset, struct.pack('>Q', stamp-excess)) for offset, stamp in stamps)
        return TimingFix(corrected, tuple(sorted(patches)), raw_ms-corrected)
    except (OSError, ValueError, IndexError, struct.error, TypeError):
        return None


def _segment(cam, at):
    # Seek backwards on (cam,start_ms), even for gaps in a long archive. A
    # restarted writer can briefly overlap its predecessor.
    db = C.db()
    row = db.execute("""
        SELECT s.*, i.inode, i.mtime_ns
        FROM (SELECT id,cam,path,start_ms,dur_ms,size FROM segments
              WHERE cam=? AND start_ms<=? ORDER BY start_ms DESC LIMIT 4) s
        JOIN cameras c ON c.id=s.cam
        LEFT JOIN recording_identity i ON i.path=s.path
        WHERE s.start_ms+s.dur_ms>? ORDER BY s.start_ms DESC LIMIT 1
    """, (cam, at, at)).fetchone()
    if row is None:
        return None
    gap = db.execute('SELECT start_ms,end_ms FROM gaps WHERE cam=? AND start_ms<=? '
                     'ORDER BY start_ms DESC LIMIT 1', (cam, at)).fetchone()
    if gap and (gap['end_ms'] is None or at < gap['end_ms']):
        return None
    # Do not round a valid point just after a gap back into the gap.
    return row, max(at // 1000 * 1000, row['start_ms'], gap['end_ms'] if gap else 0)


@contextmanager
def _open(row):
    """Pin a regular file through eviction without a write lock on the index."""
    root = C.recording_root()
    path = row['path'] or ''
    prefix = os.path.join(root, row['cam'], '')
    if not path.startswith(prefix) or not _CLOSED.fullmatch(path[len(prefix):]):
        raise FileNotFoundError
    # Use relative opens so no component can redirect us to another camera
    # or a different volume between validation and decoding.
    flags = os.O_RDONLY | os.O_NOFOLLOW
    fd = os.open(root, flags | os.O_DIRECTORY)
    try:
        date, hour, name = path[len(prefix):].split('/')
        for part in (row['cam'], date, hour):
            child = os.open(part, flags | os.O_DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = child
        child = os.open(name, flags | os.O_NONBLOCK, dir_fd=fd)
        os.close(fd)
        fd = child
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not info.st_size
                or info.st_size != row['size'] or row['inode'] is not None
                and (info.st_ino, info.st_mtime_ns) != (row['inode'], row['mtime_ns'])):
            raise FileNotFoundError
        yield fd, info
    finally:
        os.close(fd)


def _decode(fd, offset):
    # The child gets only the open MP4. No supplied URL, credentials, audio
    # streams, HLS playlist, temporary files or extra camera connections.
    cmd = [C.FFMPEG, '-nostdin', '-loglevel', 'error', '-filter_threads', '1',
           '-ss', '%.3f' % (offset / 1000), '-threads', '1', '-protocol_whitelist', 'file',
           '-f', 'mov', '-i', '/dev/fd/%d' % fd, '-map', '0:v:0', '-an', '-sn', '-dn',
           '-vf', 'scale=320:180:force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1',
           '-frames:v', '1', '-threads', '1', '-c:v', 'mjpeg', '-q:v', '5', '-f', 'image2pipe', 'pipe:1']
    result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            pass_fds=(fd,), timeout=4)
    data = result.stdout
    if (result.returncode or len(data) > _MAX_BYTES or not data.startswith(b'\xff\xd8\xff')
            or not data.endswith(b'\xff\xd9')):
        raise ValueError('No preview frame')
    return data


def _frame(row, sample):
    global _next_start
    with _open(row) as (fd, info):
        key = (row['cam'], row['id'], info.st_dev, info.st_ino, info.st_mtime_ns,
               info.st_size, sample - row['start_ms'])
        with _lock:
            now = time.monotonic()
            hit = _cache.get(key)
            if hit and now < hit[0]:
                _cache.move_to_end(key)
                return hit[1]
            # Never queue FFmpeg jobs behind another viewer's scrub.
            if now < _next_start or not _decoder.acquire(blocking=False):
                return None
            _next_start = now + _INTERVAL
        try:
            offset = sample - row['start_ms']
            fix = timing_fix(fd, row['dur_ms'])
            if fix and 0 < offset < fix.duration_ms:
                offset += fix.shift_ms
            data = _decode(fd, offset)
            with _lock:
                _cache[key] = (time.monotonic() + 120, data)
                _cache.move_to_end(key)
                while len(_cache) > _FRAMES:
                    _cache.popitem(last=False)
            return data
        finally:
            _decoder.release()


def serve(handler, query):
    """Authenticated GET /api/filmstrip?cam=<camera id>&at=<Unix ms>."""
    if (set(query) != {'cam', 'at'} or any(len(v) != 1 for v in query.values())
            or not C.SAFE_ID.fullmatch(query['cam'][0]) or not re.fullmatch(r'[0-9]{1,15}', query['at'][0])):
        return handler.send_error_json(400, 'Choose a camera and a recording time.')
    cam, at = query['cam'][0], int(query['at'][0])
    selected = _segment(cam, at) if 0 < at <= C.now_ms() else None
    if not selected:
        return handler.send_error_json(404, 'No recording at this time.')
    row, sample = selected
    try:
        data = _frame(row, sample)
    except (FileNotFoundError, NotADirectoryError):
        return handler.send_error_json(404, 'Recording unavailable.')
    except (OSError, ValueError, subprocess.SubprocessError):
        return handler.send_error_json(503, 'Preview unavailable.')
    if data is None:
        return handler.send_error_json(429, 'Preview busy.')
    handler.send_response(200)
    handler.send_header('Content-Type', 'image/jpeg')
    handler.send_header('Content-Length', str(len(data)))
    handler.send_header('Cache-Control', 'private, no-store')
    handler.send_header('X-Content-Type-Options', 'nosniff')
    handler.send_header('X-Frame-Time', str(sample))
    handler.end_headers()
    if handler.command != 'HEAD':
        handler.wfile.write(data)
