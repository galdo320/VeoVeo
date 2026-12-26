"""In-container check for disposable Compose/SPK installations in CI only."""
import os
from pathlib import Path
import subprocess
import sys
import time

from nvr import common as C, ai_worker

assert __debug__ and sys.platform == 'linux' and os.environ.get('VEO_DISPOSABLE') == 'preview'
assert not C.db().execute('SELECT 1 FROM cameras').fetchone()
cam = 'preview-test'
folder = Path(C.recording_root()) / C.THUMB_DIRNAME / cam
if sys.argv[1] == 'motion':
    assert not C.db().execute('SELECT 1 FROM events').fetchone()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    assert not folder.is_symlink() and not any(folder.iterdir())
    start = C.now_ms()-6000
    photo = folder / f'{start}.jpg'
    photo.write_bytes(b'initial')
    C.db().execute('INSERT INTO events(cam,start_ms,end_ms,thumb) VALUES (?,?,?,?)',
                   (cam, start, start+4000, str(photo)))
else:
    assert sys.argv[1] == 'web'
    assert os.statvfs(folder).f_flag & os.ST_RDONLY
    event, start, path = C.db().execute('SELECT id,start_ms,thumb FROM events WHERE cam=?',
                                         (cam,)).fetchone()
    photo = Path(path)
    assert photo.read_bytes() == b'initial'
    jpeg = subprocess.check_output([C.FFMPEG, '-nostdin', '-v', 'error', '-f', 'lavfi',
        '-i', 'color=c=blue:size=640x360', '-frames:v', '1', '-threads', '1',
        '-c:v', 'mjpeg', '-f', 'image2pipe', '-'])
    sample = ai_worker.Event(labels={'car'}, best=jpeg, best_ms=start+2500,
                             subject={'label':'car', 'box':[.3,.2,.2,.3]})
    assert sample.store((event, cam, start))
    for _ in range(48):
        row = C.db().execute('SELECT seen_ms FROM event_frame WHERE event_id=?', (event,)).fetchone()
        if row:
            break
        time.sleep(.25)
    assert row and row[0] == start+2500 and photo.read_bytes() == jpeg
    print('Read-only web passed a selected JPEG to the running motion writer.')
