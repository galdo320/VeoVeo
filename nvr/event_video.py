"""Bind an event to its selected picture and a continuous part of the archive."""
from collections import OrderedDict
from contextlib import contextmanager
import hashlib
import subprocess
import threading
import json
import math
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import time

from . import common as C, protection


# Detection runs under web, which deliberately cannot write to recordings.
# Only pass a single selected preview across the existing private live volume.
# Never put a photo into the main database or an update backup.
_INBOX = '.event-previews'
_PACKET = re.compile(r'[a-f0-9]{32}\.(?:tmp|ready)')
_MAX_FRAME = 512 * 1024
_MAX_HEADER = 512
_LIFETIME = 120
_CAPACITY = 16


@contextmanager
def _inbox(create):
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parent = os.open(C.LIVE_DIR, flags)
    try:
        if create:
            try:
                os.mkdir(_INBOX, 0o700, dir_fd=parent)
            except FileExistsError:
                pass
        fd = os.open(_INBOX, flags, dir_fd=parent)
    finally:
        os.close(parent)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise PermissionError('Invalid preview directory')
        yield fd
    finally:
        os.close(fd)


# The web process has read-only access to recordings. Retain verdicts,
# never original thumbnails or user-provided paths, across repeated visits.
_checks = OrderedDict()
_check_lock = threading.Lock()
_preview_slots = threading.BoundedSemaphore(2)
_repair_slot = threading.BoundedSemaphore(1)


class PictureBusy(Exception):
    """A decoder is already busy. The event may still have a valid picture."""


def _intact(data):
    from . import ai_vision
    import numpy as np
    digest = hashlib.sha256(data).digest()
    with _check_lock:
        if digest in _checks:
            _checks.move_to_end(digest)
            return _checks[digest]
    # Cached verdicts and playback thumbnails never wait for an archive repair.
    if not _preview_slots.acquire(timeout=2):
        raise PictureBusy
    try:
        valid = _check_picture(data, ai_vision, np)
    finally:
        _preview_slots.release()
    with _check_lock:
        _checks[digest] = valid
        while len(_checks) > 512:
            _checks.popitem(last=False)
    return valid


def _check_picture(data, ai_vision, np):
    try:
        width, height = ai_vision.jpeg_size(data)
    except ValueError:
        return False
    if width > 1024 or height > 1024:
        return False
    # An otherwise complete JPEG may already contain a concealed decoder
    # error. The recovery decoder already scales to at most 180 rows.
    # Keep those rows intact so even a four-row band remains detectable.
    rows = height if height <= 180 else height // 2
    cmd = [C.FFMPEG, '-nostdin', '-loglevel', 'error', '-filter_threads', '1',
           '-threads', '1', '-err_detect', 'explode', '-protocol_whitelist', 'pipe',
           '-f', 'mjpeg', '-i', 'pipe:0', '-an', '-vf', f'scale=160:{rows}:flags=area',
           '-frames:v', '1', '-pix_fmt', 'gray', '-threads', '1', '-f', 'rawvideo', 'pipe:1']
    result = subprocess.run(cmd, input=data, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, timeout=2)
    valid = (not result.returncode and len(result.stdout) == 160 * rows and
             not ai_vision.smeared(np.frombuffer(result.stdout, np.uint8).reshape(rows, 160),
                                   thumbnail=True))
    return valid


def _stored_picture(path):
    if path is None:
        return None
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, 'rb') as src:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError('Invalid picture file')
        if not 0 < info.st_size <= _MAX_FRAME:
            return None
        data = src.read(_MAX_FRAME + 1)
    return data if len(data) == info.st_size and _intact(data) else None


def _repair(event):
    from . import filmstrip
    start, end, cam = event['start_ms'], event['end_ms'], event['cam']
    if not end or end <= start or not C.SAFE_ID.fullmatch(cam):
        return None
    focus = min(end - 1, max(start, event['seen_ms'] or start))
    selected = filmstrip._segment(cam, focus)
    if not selected:
        return None
    row, floor = selected
    # Preserve the exact focus. Only try a nearby sample on the same side of
    # every gap, in this specific closed file and inside the actual event.
    following = C.db().execute('SELECT start_ms FROM gaps WHERE cam=? AND start_ms>? '
                               'ORDER BY start_ms LIMIT 1', (cam, focus)).fetchone()
    limit = min(end, row['start_ms'] + row['dur_ms'], following[0] if following else end)
    lower = max(start, floor)
    alternate = min(limit - 1, focus + 250) if limit - focus > 250 else max(lower, focus - 250)
    for at in dict.fromkeys((focus, alternate)):
        if not lower <= at < limit:
            continue
        try:
            data = filmstrip._frame(row, at, event=True, until=limit)
        except ValueError:
            continue
        if data and _intact(data):
            return data
    return None


def preview(path, event=None):
    """Serve intact pictures unchanged. Recover only within the same event."""
    try:
        data = _stored_picture(path)
        if data or event is None:
            return data
        if not _repair_slot.acquire(timeout=2):
            raise PictureBusy
        try:
            return _repair(event)
        finally:
            _repair_slot.release()
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def offer_reference(key, frame, seen_ms, box):
    """Single producer. Never wait on motion or evict live media for a photo."""
    if not frame or len(frame) > _MAX_FRAME or not box:
        return False
    try:
        header = json.dumps([*key, seen_ms, [float(x) for x in box]], allow_nan=False).encode('ascii')
        if len(header) > _MAX_HEADER:
            return False
        with _inbox(True) as folder:
            if (len(os.listdir(folder)) >= _CAPACITY or
                    C.disk_usage(C.LIVE_DIR)[1] < 32 * 1024**2):
                return False
            token = secrets.token_hex(16)
            tmp = token + '.tmp'
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=folder)
            try:
                with os.fdopen(fd, 'wb') as f:
                    f.write(header + b'\n' + frame)
                os.replace(tmp, token + '.ready', src_dir_fd=folder, dst_dir_fd=folder)
            except OSError:
                os.unlink(tmp, dir_fd=folder)
                raise
        return True
    except (OSError, TypeError, ValueError, OverflowError):
        return False


def _apply_packet(data):
    header, _, frame = data.partition(b'\n')
    if len(header) > _MAX_HEADER or not 0 < len(frame) <= _MAX_FRAME:
        return
    event, cam, start, seen, box = json.loads(header)
    if (any(type(i) is not int or not 0 < i < 2**63 for i in (event, start, seen))
            or not isinstance(cam, str) or not C.SAFE_ID.fullmatch(cam)
            or not isinstance(box, list) or len(box) != 4
            or not all(type(n) in (float, int) and 0 <= n <= 1 for n in box)
            or box[0]+box[2] > 1.00001 or box[1]+box[3] > 1.00001):
        return
    from .ai_vision import jpeg_size
    if jpeg_size(frame)[0] != 640:
        return
    # Check the event and the analysis again in the writer. No pathname is
    # accepted from the sender. A retry must not replace a published sample.
    row = C.db().execute(
        'SELECT e.end_ms FROM events e JOIN event_ai a ON a.event_id=e.id '
        'LEFT JOIN event_frame f ON f.event_id=e.id WHERE e.id=? AND e.cam=? '
        'AND e.start_ms=? AND f.event_id IS NULL AND (a.person OR a.vehicle OR a.animal)',
        (event, cam, start)).fetchone()
    if row and row[0] and -3000 <= C.now_ms() - row[0] <= 20 * 60 * 1000:
        save_reference((event, cam, start), frame, seen, box)


def collect_references():
    """Motion is the sole thumbnail writer. Bound each pass and expire stale work."""
    try:
        with _inbox(False) as folder:
            for name in os.listdir(folder)[:_CAPACITY]:
                if not _PACKET.fullmatch(name):
                    continue
                discard = True
                try:
                    meta = os.stat(name, dir_fd=folder, follow_symlinks=False)
                    if not -5 <= time.time()-meta.st_mtime <= _LIFETIME:
                        continue
                    if name.endswith('.tmp'):
                        discard = False
                        continue
                    limit = _MAX_FRAME + _MAX_HEADER + 1
                    if (not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1 or meta.st_size > limit
                            or meta.st_uid != os.geteuid() or meta.st_mode & 0o077):
                        continue
                    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                    with os.fdopen(os.open(name, flags, dir_fd=folder), 'rb') as f:
                        if os.path.samestat(meta, os.fstat(f.fileno())):
                            _apply_packet(f.read(limit+1))
                except (OSError, TypeError, ValueError, RecursionError, OverflowError):
                    pass
                except sqlite3.OperationalError:
                    discard = False
                except sqlite3.Error:
                    pass
                finally:
                    if discard:
                        try:
                            os.unlink(name, dir_fd=folder)
                        except OSError:
                            pass
    except OSError:
        pass


def save_reference(key, frame, seen_ms, box):
    """Replace only the just-created, generated motion thumbnail.

    Keep the wide image from which the subject crop was taken. Its timestamp is
    when the detector saw this frame, not the camera clock or a recording PTS.
    No recording or historical event is rewritten. The original thumbnail is
    usable until the atomic rename, even if the recorder runs out of space.
    """
    event, cam, start = key
    if not (frame and seen_ms >= start and C.SAFE_ID.fullmatch(cam)
            and box and len(box) == 4 and all(math.isfinite(n) and 0 <= n <= 1 for n in box)
            and box[2] > 0 and box[3] > 0):
        return
    db = C.db()
    root = Path(C.recording_root())
    name = str(start) + '.jpg'
    target = root / C.THUMB_DIRNAME / cam / name
    args = (event, cam, start, str(target))
    belongs = ('SELECT end_ms FROM events WHERE id=? AND cam=? AND start_ms=? AND thumb=?')
    row = db.execute(belongs, args).fetchone()
    if not row or not row[0] or seen_ms > row[0] + 3000 or str(root) not in C.ALLOWED_ROOTS:
        return
    fd = None
    created = False
    pending = '.sample-' + secrets.token_hex(12)
    try:
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        fd = os.open(root, flags)
        for part in (C.THUMB_DIRNAME, cam):
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        before = os.stat(name, dir_fd=fd, follow_symlinks=False)
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            return
        with os.fdopen(os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                               0o600, dir_fd=fd), 'wb') as f:
            created = True
            f.write(frame)
        if not os.path.samestat(before, os.stat(name, dir_fd=fd, follow_symlinks=False)):
            return
        # Retention might already have retired this event. Its deletion also
        # clears the frame metadata. Do not resurrect an old event id.
        if db.execute(belongs, args).fetchone():
            os.replace(pending, name, src_dir_fd=fd, dst_dir_fd=fd)
            created = False
            db.execute('INSERT OR REPLACE INTO event_frame(event_id,seen_ms,region) '
                       'SELECT id,?,? FROM events WHERE id=? AND cam=? AND start_ms=? AND thumb=?',
                       (seen_ms, json.dumps([round(float(x), 5) for x in box]), *args))
    except OSError:
        pass  # A lost preview must not discard labels or prevent a caption.
    finally:
        if fd is not None:
            try:
                if created:
                    os.unlink(pending, dir_fd=fd)
            except OSError:
                pass
            os.close(fd)


def window(event, cam, start, interval):
    """Center on the evidence without joining clips across a recorder outage.

    The callable resolves actual file durations, including legacy MP4 timing
    repairs. No decoding here. Do one bounded lookup only when opening a clip.
    """
    db = C.db()
    ev = db.execute('SELECT e.end_ms, f.seen_ms FROM events e LEFT JOIN event_frame f ON f.event_id=e.id '
                    'WHERE e.id=? AND e.cam=? AND e.start_ms=?', (event, cam, start)).fetchone()
    if not ev:
        return None
    end = max(start, ev['end_ms'] or start)
    focus = min(end, max(start, ev['seen_ms'] or start))
    after = end + protection.POST_ROLL_MS
    first = max(1, start - protection.lead_ms(event, start), focus - 60000)
    gap = db.execute('SELECT start_ms,end_ms FROM gaps WHERE cam=? AND start_ms<=? '
                     'ORDER BY start_ms DESC LIMIT 1', (cam, focus)).fetchone()
    if gap:
        if gap['end_ms'] is None or gap['end_ms'] > focus:
            return None
        first = max(first, gap['end_ms'])
    following = db.execute('SELECT start_ms FROM gaps WHERE cam=? AND start_ms>? '
                           'ORDER BY start_ms LIMIT 1', (cam, focus)).fetchone()
    if following:
        after = min(after, following[0])
    active = interval(cam, focus)
    if not active or active[0] > end or active[1] <= focus:
        return None
    begin = active[0]
    # Walk back only among adjacent, readable files. Retention or damage in
    # the optional lead-in cannot hide the selected recording.
    for _ in range(8):
        if begin <= first:
            break
        prev = interval(cam, begin - 1)
        # The archive can round the previous AAC/H.264 boundary down by a
        # fraction of a second. A known outage was already clamped above.
        if not prev or prev[0] >= begin:
            prev = interval(cam, begin - 251) if begin > 251 else None
        if not prev or prev[0] >= begin or prev[1] < begin - 250:
            break
        begin = prev[0]
    begin = max(first, begin)
    duration = min(900000, after - begin)
    if duration < 1000:
        return None
    return dict(start_ms=begin, dur_ms=duration, focus_ms=max(begin, focus))
