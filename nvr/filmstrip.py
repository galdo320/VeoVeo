"""Small, on-demand previews from closed, indexed recordings only."""
from collections import OrderedDict
from contextlib import contextmanager
import os
import re
import stat
import subprocess
import threading
import time

from . import common as C


_CLOSED = re.compile(r'\d{4}-\d{2}-\d{2}/\d{2}/(?:\d{4}|\d{13}-[a-f0-9]{16}-\d{8,})\.mp4')
_MAX_BYTES = 128 * 1024
_FRAMES = 80  # At most 10 MiB of JPEG data, never persisted.
_INTERVAL = .25
_cache = OrderedDict()
_lock = threading.Lock()
_decoder = threading.Lock()
_next_start = 0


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
            data = _decode(fd, sample - row['start_ms'])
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
