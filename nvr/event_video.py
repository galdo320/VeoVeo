"""Bind an event to its selected picture and a continuous part of the archive."""
import json
import math
import os
from pathlib import Path
import secrets
import stat

from . import common as C, protection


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
    first = max(1, start - protection.PRE_ROLL_MS, focus - 60000)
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
        if not prev or prev[0] >= begin or prev[1] < begin:
            break
        begin = prev[0]
    begin = max(first, begin)
    duration = min(900000, after - begin)
    if duration < 1000:
        return None
    return dict(start_ms=begin, dur_ms=duration, focus_ms=max(begin, focus))
