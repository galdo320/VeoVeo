"""Match random-access pictures from a single writer to its closed MP4.

The segmenter may wait for audio before closing. The live FIFO sees the
same H.264 access units before that wait. Keep only short-lived digests
and times in memory. Never wait on the recorder or retime a media packet.
"""
from collections import Counter
import hashlib
import os
from statistics import median_low
import struct

from . import filmstrip


_MIN_SLICE = 128
_SAMPLE = 512
_LIMIT = 1536
PREFIX_BYTES = 14 * 188


def _picture_key(data, pos, size):
    # The top of a picture can stay identical while the rest changes.
    # Use more of the same bounded read. Keep short slices comparable
    # without digesting bytes from the next NAL or a partial prefix.
    count = _SAMPLE if size >= _SAMPLE else _MIN_SLICE
    if size < count or pos+count > len(data):
        return None
    return hashlib.sha256(data[pos:pos+count]).digest()


def picture_id(group):
    """First IDR slice from the recorder's MPEG-TS output, not its SPS/PPS."""
    # Inspect at most twelve packets of the previous group. No whole-picture
    # copies, external decoders, or per-frame work on the live thread.
    data = bytearray()
    for pos in range(376, min(len(group) - 187, PREFIX_BYTES), 188):
        if group[pos] != 0x47:
            return None
        pid = (group[pos+1] & 31) * 256 + group[pos+2]
        if pid != 256:
            continue
        control = group[pos+3]
        if not control & 16:
            continue
        start = pos + (5 + group[pos+4] if control & 32 else 4)
        if group[pos+1] & 64:
            if data or start+9 > pos+188 or group[start:start+4] != b'\0\0\1\xe0':
                break
            start += 9 + group[start+8]
        if start >= pos + 188:
            return None
        data.extend(group[start:pos+188])
        if len(data) >= _LIMIT:
            break
    pos = 0
    while (pos := data.find(b'\x00\x00\x01', pos)) >= 0:
        pos += 3
        if pos+_MIN_SLICE > len(data):
            return None
        if data[pos] & 31 == 5:
            end = data.find(b'\x00\x00\x01', pos+1, pos+_SAMPLE+4)
            if end < 0:
                return _picture_key(data, pos, _SAMPLE)
            if data[end-1] == 0:
                end -= 1
            return _picture_key(data, pos, end-pos)
    return None


def _mp4_id(data, length):
    """Same bytes in length-prefixed AVC, bounded by the first sample."""
    pos = 0
    for _ in range(16):
        if pos+4 > len(data):
            break
        size, = struct.unpack_from('>I', data, pos)
        pos += 4
        if not size or pos+size > length or pos >= len(data):
            break
        if data[pos] & 31 == 5:
            return _picture_key(data, pos, size)
        pos += size
    return None


def _stamps(fd, shift):
    count = 0
    video = None
    end = os.fstat(fd).st_size
    for kind, pos, size, body in filmstrip._metadata(fd):
        if kind == b'moov':
            (video, scale), _ = filmstrip._tracks(body)
        elif kind == b'moof':
            count += 1
            if count > 128:
                raise ValueError
            for name, origin, traf in filmstrip._boxes(body,pos+8):
                if name != b'traf':
                    continue
                track, base, _, offset, length, *_ = filmstrip._run(traf,origin,match_picture=True)
                if track != video:
                    continue
                # The first picture must be displayed at the fragment base.
                if offset < size+8 or pos+offset+length > end:
                    raise ValueError
                _, run = filmstrip._box(traf,b'trun')
                flags, = struct.unpack_from('>I',run)
                if flags & 0x200:
                    at = 12 + 4*bool(flags & 4) + 4*bool(flags & 0x100)
                    first, = struct.unpack_from('>I',run,at)
                else:
                    first, = struct.unpack_from('>I',filmstrip._box(traf,b'tfhd')[1],12)
                if not 0 < first <= length:
                    raise ValueError
                sample = os.pread(fd,min(first,_LIMIT),pos+offset)
                key = _mp4_id(sample,first)
                if key:
                    yield key, round(base*1000/scale) - (shift if base else 0)


def estimate(live, recorded, original, duration, closed):
    """Use only unique picture matches that agree across most of the file."""
    # A repeated still or loop cannot identify a particular time.
    observed = Counter(key for key, _ in live)
    stored = Counter(key for key, _ in recorded)
    times = dict(live)
    pairs = [(pts,times[key]-pts) for key,pts in recorded
             if observed[key] == stored[key] == 1 and 0 <= pts < duration]
    if len(pairs) < 6:
        return None
    anchor = median_low(t for _,t in pairs)
    stable = [p for p,t in pairs if abs(t-anchor) <= 220]
    if (len(stable) < max(6, .8*len(pairs)) or min(stable) > duration*.25
            or max(stable) < duration*.75 or max(stable)-min(stable) < duration*.60):
        return None
    if abs(anchor-original) > 5500 or not -300 <= closed-anchor-duration <= 1300:
        return None
    return anchor


def matched_start(path, info, live, original, duration):
    """Indexer only. A gap in the tap or any unfamiliar format is harmless."""
    if len(live) < 6 or not 10000 <= duration <= 180000:
        return None
    try:
        fd = os.open(path,os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        try:
            if not os.path.samestat(info,os.fstat(fd)):
                return None
            fix = filmstrip.timing_fix(fd,duration)
            if fix and fix.rebuilt:
                return None
            recorded = list(_stamps(fd,fix.shift_ms if fix else 0))
            return estimate(live,recorded,original,duration,info.st_mtime_ns//1000000)
        finally:
            os.close(fd)
    except (OSError,ValueError,KeyError,IndexError,struct.error,ArithmeticError):
        return None
