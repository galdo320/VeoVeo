"""Read-only recording checks and bounded H.264 input comparisons."""
from collections import Counter
import hashlib
import json
import os
import re
import selectors
import sqlite3
import struct
import subprocess
import threading
import time

from . import common as C, filmstrip


_probe_slot = threading.Lock()


def _broken_cadence(fd):
    """Confirm a long video hold AND a burst of one-tick frames in the same MP4."""
    scale = None
    total = tiny = longest = elapsed = 0
    for kind, pos, _, body in filmstrip._metadata(fd):
        if kind == b'moov':
            (video, scale), _ = filmstrip._tracks(body)
        elif kind == b'moof' and scale:
            for name, origin, traf in filmstrip._boxes(body, pos + 8):
                if name != b'traf':
                    continue
                track, base, samples, *_ = filmstrip._run(traf, origin)
                if track != video:
                    continue
                total += len(samples)
                if base != elapsed or total > 65536:
                    return False
                elapsed += sum(samples)
                longest = max(longest, max(samples))
                tiny += samples.count(1)
    return bool(scale and scale >= 1000 and total >= 60 and longest >= 3 * scale and tiny >= 10)


def needs_arrival_clock(cam_id):
    """Inspect at most three suspect files during input setup. Never change the index."""
    try:
        if C.recording_root() not in C.ALLOWED_ROOTS:
            return False
        db = C.db()
        cutoff = C.now_ms() - 86400000
        # A collapsed video track can be shorter than a second, while its
        # audio extends several minutes. No matching gap/overlap is needed
        # when both sample tables prove that the media clock collapsed.
        # A shift of the index alone does not imply a collapsed video track.
        # Removing an independently verified short first-sample lead is
        # not evidence that both camera clocks collapsed. Recheck ambiguous
        # cases with the same bounded metadata budget as suspect files.
        if db.execute("""SELECT 1 FROM segments s JOIN recording_clock c ON c.segment_id=s.id
                         WHERE s.cam=? AND s.start_ms>=?
                         AND (c.old_dur_ms<s.dur_ms OR c.old_dur_ms>s.dur_ms+6000) LIMIT 1""",
                      (cam_id, cutoff)).fetchone():
            return True
        budget = 3
        suspect = db.execute("""SELECT s.*,i.inode,i.mtime_ns FROM segments s
            JOIN recording_identity i ON i.path=s.path
            LEFT JOIN recording_clock c ON c.segment_id=s.id WHERE s.cam=? AND s.start_ms>=?
            AND (abs(s.dur_ms - ?) > 3000 OR c.old_dur_ms>s.dur_ms)
            ORDER BY abs(s.dur_ms - ?) > 3000 DESC, s.start_ms DESC LIMIT 2""",
            (cam_id, cutoff, C.SEGMENT_SECONDS*1000, C.SEGMENT_SECONDS*1000)).fetchall()
        for row in suspect:
            try:
                with filmstrip._open(row) as (fd, _):
                    fix = filmstrip.timing_fix(fd, row['dur_ms'])
                    if fix and fix.rebuilt:
                        return True
            except (OSError, ValueError):
                pass
            budget -= 1
        rows = db.execute("""SELECT id,start_ms,dur_ms,path FROM segments
            WHERE cam=? AND start_ms>=? AND dur_ms>0 ORDER BY start_ms DESC LIMIT 1500""",
            (cam_id, cutoff)).fetchall()
        for newer, middle, older in zip(rows, rows[1:], rows[2:]):
            gap = newer['start_ms'] - middle['start_ms'] - middle['dur_ms']
            overlap = older['start_ms'] + older['dur_ms'] - middle['start_ms']
            if gap < 3000 or overlap < 3000 or abs(gap - overlap) > 1000:
                continue
            # Separate writers can overlap around a restart. Require three
            # consecutive files from one process before inspecting the clock.
            names = [re.fullmatch(r'\d{13}-([0-9a-f]{16})-(\d{8,})\.mp4',
                                  os.path.basename(r['path'] or '')) for r in (older, middle, newer)]
            if not all(names) or len({m[1] for m in names}) != 1:
                continue
            if any(int(b[2]) != int(a[2]) + 1 for a, b in zip(names, names[1:])):
                continue
            row = db.execute("""SELECT s.*,i.inode,i.mtime_ns FROM segments s
                LEFT JOIN recording_identity i ON i.path=s.path
                WHERE s.cam=? AND s.id=? AND s.path=?""",
                (cam_id, middle['id'], middle['path'])).fetchone()
            if not row:
                continue
            try:
                with filmstrip._open(row) as (fd, _):
                    if _broken_cadence(fd):
                        return True
            except (OSError, ValueError, IndexError, struct.error, TypeError):
                pass
            budget -= 1
            if not budget:
                break
    except (sqlite3.Error, OSError, TypeError, ValueError):
        pass  # A failed diagnostic must never prevent recording.
    return False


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
            '-of', 'json', '-i', C.media_fd(fd)]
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
    after_gap = overlap_ms = None
    previous_overlap = before_gap = None
    count = 0
    # Include the segment straddling the cutoff. Keep the raw end time so
    # a camera/index clock ahead of the NAS remains visible.
    rows = db.execute("""SELECT id,start_ms,dur_ms FROM segments
        WHERE cam=? AND start_ms>=COALESCE((SELECT MAX(start_ms) FROM segments
            WHERE cam=? AND start_ms<?), ?) AND start_ms+dur_ms>? AND dur_ms>0
        ORDER BY start_ms,id""", (cam_id, cam_id, cutoff, cutoff, cutoff))
    for latest, start, duration in rows:
        count += 1
        # A late close report can shift one segment and leave an overlap
        # with its successor. Show the evidence without subtracting it from
        # the gap. The index alone cannot prove that frames were preserved.
        if after_gap is not None and overlap_ms is None:
            overlap_ms = max(0, min(after_gap, start + duration) - start)
        if first is None:
            first = max(cutoff, start)
        elif start - end >= 3000:
            _gap(gaps, end, start)
            after_gap, overlap_ms = start + duration, None
            before_gap = previous_overlap
        previous_overlap = None if end is None else max(0, min(end - start, duration))
        end = max(end or 0, start + duration)
    for start, stop in db.execute("""SELECT start_ms,end_ms FROM gaps
            WHERE cam=? AND start_ms<=? AND (end_ms IS NULL OR end_ms>?)
            ORDER BY start_ms,id""", (cam_id, now, cutoff)):
        _gap(reported, max(start, cutoff), min(stop, now) if stop is not None else now, stop is None)
    row = db.execute("""SELECT s.*,i.inode,i.mtime_ns FROM segments s
        JOIN cameras c ON s.cam=c.id LEFT JOIN recording_identity i ON i.path=s.path
        WHERE s.cam=? AND s.id=?""", (cam_id, latest)).fetchone()
    repaired = db.execute("""SELECT COUNT(*) FROM segments s JOIN recording_clock c
        ON c.segment_id=s.id WHERE s.cam=? AND s.start_ms>=?
        AND (c.old_start_ms<>s.start_ms OR c.old_dur_ms<>s.dur_ms)""", (cam_id, cutoff)).fetchone()[0]
    return dict(now_ms=now, start_ms=first, end_ms=end, ahead_ms=max(0, (end or 0) - now),
                overlap_after_last_gap_ms=overlap_ms, overlap_before_last_gap_ms=before_gap,
                segments=count, corrected_files=repaired, gaps=gaps, recorder_gaps=reported, sample=_sample(row))


# One temporary RTSP reader for the whole panel. A read-only comparison
# cannot change the writer or open an arbitrary user-supplied URL.
_compare_slot = threading.Lock()
_next_compare = 0.0


class _Slices:
    """Fingerprint VCL NALs, ignoring container headers, AUD and extra SPS/PPS."""

    def __init__(self):
        self.pending = bytearray()
        self.items = []
        self.edges = {}
        self.total = 0
        self.started = False

    def feed(self, chunk):
        self.total += len(chunk)
        if self.total > 256 * 1024**2:
            raise ValueError('limit')
        data = self.pending
        search = max(0, len(data) - 2)
        data.extend(chunk)
        start = 0
        while (end := data.find(b'\x00\x00\x01', search)) >= 0:
            if self.started and end > start:
                kind = data[start] & 31
                if kind in (1, 5):
                    if len(self.items) >= 20000:
                        raise ValueError('limit')
                    unit = data[start:end].rstrip(b'\0')
                    if kind == 5:
                        # Include small slices in the ambiguity check, but
                        # compare only non-overlapping ends. Never retain video.
                        self.edges[len(self.items)] = (
                            (len(unit), hashlib.sha256(unit[:256]).digest(), hashlib.sha256(unit[-256:]).digest())
                            if len(unit) >= 512 else None)
                    self.items.append((kind, hashlib.sha256(unit).digest()))
            self.started = True
            start = search = end + 3
        del data[:start]
        if len(data) > 4 * 1024**2:
            raise ValueError('limit')


def _idr_differences(anchors, camera, recorder):
    """Count shorter IDR slices between matching neighbors, even across missing P slices."""
    result = dict(camera_shorter=0, recorder_shorter=0, same_ends=0, unpaired=0)
    for (a, b), (x, y) in zip(anchors, anchors[1:]):
        left = [camera[i] for i in range(a + 1, x) if i in camera]
        right = [recorder[i] for i in range(b + 1, y) if i in recorder]
        if not left and not right:
            continue
        # Multiple IDRs in either interval would make pairing ambiguous.
        if len(left) != 1 or len(right) != 1 or not left[0] or not right[0]:
            result['unpaired'] += 1
            continue
        (size, start, end), (other, head, tail) = left[0], right[0]
        if size == other or start != head:
            result['unpaired'] += 1
            continue
        result['camera_shorter' if size < other else 'recorder_shorter'] += 1
        result['same_ends'] += int(end == tail)
    return result


def _overlap(camera, recorder, *, edges=None):
    """Trim different start/end times using unambiguous, ordered anchors."""
    def unique(seq):
        index = {}
        for i, item in enumerate(seq):
            index[item] = i if item not in index else None
        return index

    left, right = unique(camera), unique(recorder)
    anchors = [(i, right[item]) for item, i in left.items()
               if i is not None and right.get(item) is not None]
    if (len(anchors) < 30 or any(a[1] >= b[1] for a, b in zip(anchors, anchors[1:]))):
        return {'status': 'unaligned'}
    first, last = anchors[0], anchors[-1]
    a = camera[first[0]:last[0]+1]
    b = recorder[first[1]:last[1]+1]
    # Count duplicates at most once per occurrence. Report a difference
    # in order even if both samples contain the same set of payloads.
    common = Counter(a) & Counter(b)
    matches = sum(common.values())
    result = dict(status='equal' if a == b else 'different', matches=matches,
                  idrs=sum(n for (kind, _), n in common.items() if kind == 5),
                  camera_only=len(a)-matches, recorder_only=len(b)-matches)
    if edges is not None:
        result.update(_idr_differences(anchors, *edges))
    return result


class _VideoGaps:
    """Drain the video-only probe's warning pipe. Never log FFmpeg text."""
    def __init__(self):
        self.partial = b''
        self.missing = 0

    def feed(self, data):
        from .record import RTP_MISSED
        lines = (self.partial + data).split(b'\n')
        self.partial = lines.pop()[-128:]
        for line in lines:
            gap = RTP_MISSED.search(line[-128:].decode('ascii', 'replace').strip())
            if gap:
                self.missing += int(gap[1])


def _sample_inputs(cid, source, tap, baseline, seconds=60):
    from . import record, record_health
    streams = [_Slices(), _Slices()]
    procs = []
    first = time.monotonic()
    checked = first
    last = [first, first]
    health = baseline
    # Request only the video track on the temporary session. The production
    # reader keeps both tracks and its missing counter can include audio.
    direct = ['-allowed_media_types', 'video', '-reorder_queue_size', '2', *C.input_args(source)]
    gaps = _VideoGaps()
    try:
        with selectors.DefaultSelector() as poll:
            for i, args in enumerate((direct, tap)):
                proc = C.spawn([C.FFMPEG, '-hide_banner', '-loglevel', 'error' if i else 'repeat+warning', *args,
                                '-map', '0:v:0', '-an', '-c:v', 'copy', '-f', 'h264',
                                '-flush_packets', '1', 'pipe:1'], stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL if i else subprocess.PIPE, bufsize=0)
                procs.append(proc)
                poll.register(proc.stdout, selectors.EVENT_READ, i)
                if i == 0:
                    poll.register(proc.stderr, selectors.EVENT_READ, 'gaps')
            while True:
                now = time.monotonic()
                if now - checked >= .75 or now - first >= seconds:
                    health = record_health.read(cid)
                    if not health['valid'] or health['started_ms'] != baseline['started_ms']:
                        return {'status': 'stopped'}
                    checked = now
                if now - min(last) > 8:
                    return {'status': 'unavailable'}
                if now - first >= seconds:
                    break
                for key, _ in poll.select(.25):
                    data = os.read(key.fd, 65536)
                    if key.data == 'gaps':
                        if data:
                            gaps.feed(data)
                        else:
                            poll.unregister(key.fd)
                        continue
                    if not data:
                        return {'status': 'unavailable'}
                    streams[key.data].feed(data)
                    last[key.data] = time.monotonic()
    finally:
        for proc in procs:
            proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()
            record.end_process(proc)
    result = _overlap(*(s.items for s in streams), edges=[s.edges for s in streams])
    result['video_rtp_missing'] = gaps.missing
    result['rtp_missing'] = max(0, health.get('rtp_missing', 0) - baseline.get('rtp_missing', 0))
    result['seconds'] = round(now - first)
    return result


def compare_inputs(cid):
    from . import realtime, record_health
    global _next_compare
    if not _compare_slot.acquire(blocking=False):
        return {'status': 'busy'}
    try:
        if time.monotonic() < _next_compare:
            return {'status': 'busy'}
        cam = C.db().execute('SELECT * FROM cameras WHERE id=? AND enabled=1', (cid,)).fetchone()
        if not cam or cam['video_codec'] not in ('h264', 'avc'):
            return {'status': 'unavailable'}
        health = record_health.read(cid)
        if not health['valid'] or not health.get('rtp_monitor') or record_health.reserving_input(cid):
            return {'status': 'stopped'}
        tap = realtime._tap_input(cid)
        source = C.cam_urls(cam)[0]
        if not tap or not source.startswith(('rtsp://', 'rtsps://')):
            return {'status': 'unavailable'}
        try:
            return _sample_inputs(cid, source, tap, health)
        finally:
            _next_compare = time.monotonic() + 20
    except (OSError, ValueError, RuntimeError, sqlite3.Error, subprocess.SubprocessError):
        return {'status': 'unavailable'}
    finally:
        _compare_slot.release()
