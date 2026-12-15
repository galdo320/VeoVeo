"""Read-only continuity summary and bounded sampling of a closed recording."""
import json
import subprocess
import threading

from . import common as C, filmstrip


_probe_slot = threading.Lock()


def _summary():
    return dict(count=0, total_ms=0, last_start_ms=None, last_duration_ms=None, open=False)


def _gap(summary, start, end, ongoing=False):
    duration = max(0, end - start)
    summary.update(count=summary['count'] + 1, total_ms=summary['total_ms'] + duration,
                   last_start_ms=start, last_duration_ms=duration, open=ongoing or summary['open'])


def _probe(fd):
    # ffprobe decodes a packet-limited sample, not the full segment. Pin the
    # same descriptor that passed the index identity and path checks.
    args = [C.FFPROBE, '-v', 'error', '-threads', '1', '-protocol_whitelist', 'file',
            '-f', 'mov', '-read_intervals', '%+#96', '-count_frames', '-count_packets',
            '-show_entries', 'stream=codec_type,codec_name,width,height,nb_read_frames,nb_read_packets',
            '-of', 'json', '-i', '/dev/fd/%d' % fd]
    process = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, pass_fds=(fd,), timeout=5)
    if process.returncode:
        raise ValueError
    tracks = json.loads(process.stdout)['streams']
    video = next((s for s in tracks if s['codec_type'] == 'video'), {})
    audio = next((s for s in tracks if s['codec_type'] == 'audio'), {})

    def count(track, key):
        value = track.get(key)
        return int(value) if value and value != 'N/A' else 0

    frames = count(video, 'nb_read_frames')
    width, height = count(video, 'width'), count(video, 'height')
    return dict(status='ok' if min(frames, width, height) > 0 else 'invalid',
                video_codec=video.get('codec_name', ''), audio_codec=audio.get('codec_name', ''),
                width=width, height=height, video_frames=frames, audio_packets=count(audio, 'nb_read_packets'))


def _sample(row):
    result = dict(status='empty', start_ms=None, duration_ms=None, video_codec='', audio_codec='',
                  width=0, height=0, video_frames=0, audio_packets=0)
    if row is None:
        return result
    result.update(start_ms=row['start_ms'], duration_ms=row['dur_ms'])
    if not _probe_slot.acquire(blocking=False):
        result['status'] = 'busy'
        return result
    try:
        if C.recording_root() not in C.ALLOWED_ROOTS:
            raise FileNotFoundError
        with filmstrip._open(row) as (fd, _):
            result.update(_probe(fd))
    except subprocess.TimeoutExpired:
        result['status'] = 'timeout'
    except OSError:
        result['status'] = 'unavailable'
    except (KeyError, TypeError, ValueError, OverflowError):
        result['status'] = 'invalid'
    finally:
        _probe_slot.release()
    return result


def check(cam_id):
    """Compare indexed coverage against worker reports, never adding them together."""
    if not C.SAFE_ID.fullmatch(cam_id):
        raise ValueError('Invalid camera')
    db = C.db()
    now = C.now_ms()
    cutoff = now - 86_400_000
    gaps, reported = _summary(), _summary()
    first = end = latest = None
    count = 0
    # Include the segment straddling the cutoff. Keep the raw end time so
    # a camera/index clock ahead of the NAS remains visible.
    rows = db.execute("""SELECT id,start_ms,dur_ms FROM segments
        WHERE cam=? AND start_ms>=COALESCE((SELECT MAX(start_ms) FROM segments
            WHERE cam=? AND start_ms<?), ?) AND start_ms+dur_ms>? AND dur_ms>0
        ORDER BY start_ms,id""", (cam_id, cam_id, cutoff, cutoff, cutoff))
    for latest, start, duration in rows:
        count += 1
        if first is None:
            first = max(cutoff, start)
        elif start - end >= 3000:
            _gap(gaps, end, start)
        end = max(end or 0, start + duration)
    for start, stop in db.execute("""SELECT start_ms,end_ms FROM gaps
            WHERE cam=? AND start_ms<=? AND (end_ms IS NULL OR end_ms>?)
            ORDER BY start_ms,id""", (cam_id, now, cutoff)):
        _gap(reported, max(start, cutoff), min(stop, now) if stop is not None else now, stop is None)
    row = db.execute("""SELECT s.*,i.inode,i.mtime_ns FROM segments s
        JOIN cameras c ON s.cam=c.id LEFT JOIN recording_identity i ON i.path=s.path
        WHERE s.cam=? AND s.id=?""", (cam_id, latest)).fetchone()
    return dict(now_ms=now, start_ms=first, end_ms=end, ahead_ms=max(0, (end or 0) - now),
                segments=count, gaps=gaps, recorder_gaps=reported, sample=_sample(row))
