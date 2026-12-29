"""Small, on-demand previews from closed, indexed recordings only."""
from collections import OrderedDict
from bisect import bisect_left
from contextlib import contextmanager
import os
import re
import stat
from statistics import median_low
import struct
import subprocess
import tempfile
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
    rebuilt: bool = False
    verified_lead: bool = False
    paced: bool = False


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


def _run(traf, origin, *, match_picture=False):
    """Read one default-base-is-moof run. Retiming never accepts composition offsets."""
    h, header = _box(traf, b'tfhd', origin)
    d, decode = _box(traf, b'tfdt', origin)
    r, run = _box(traf, b'trun', origin)
    flags, track, default, size, _ = struct.unpack('>IIIII', header)
    version, base = struct.unpack('>IQ', decode)
    options, count, offset = struct.unpack_from('>IIi', run)
    allowed = 0xb05 if match_picture else 0x305
    if (flags != 0x20038 or version != 0x01000000 or options & ~allowed or not options & 1
            or not 0 < count <= 16384 or not default):
        raise ValueError
    start = 16 if options & 4 else 12
    explicit = bool(options & 0x100)
    sizes = bool(options & 0x200)
    composition = bool(options & 0x800)
    stride = 4 * (explicit + sizes + composition)
    if len(run) != start + count * stride:
        raise ValueError
    durations = ([struct.unpack_from('>I', run, start+i*stride)[0] for i in range(count)]
                 if explicit else [default] * count)
    length = (sum(struct.unpack_from('>I', run, start+4*explicit+i*stride)[0] for i in range(count))
              if sizes else size * count)
    if not length or not min(durations) or default != durations[0]:
        raise ValueError
    if composition:
        # An audio conversion can introduce a composition column without
        # reordering pictures. Match the first picture only at decode time,
        # and only if each later picture is presented before the next DTS.
        for i, duration in enumerate(durations):
            delay, = struct.unpack_from('>I', run, start+(i+1)*stride-4)
            if (i == 0 and delay) or delay >= duration:
                raise ValueError
    return track, base, durations, offset, length, h+8, d+4, r+start if explicit else None


def _random_access(index, origin, video, times):
    """Only adjust v1 seek entries that agree with their fragment."""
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


def _descriptor(data, tag):
    """Read a single MPEG-4 descriptor, including FFmpeg's padded sizes."""
    if data[0] != tag:
        raise ValueError
    size = 0
    for i in range(1, 5):
        size = size * 128 + (data[i] & 127)
        if not data[i] & 128:
            if not size or i+1+size > len(data):
                raise ValueError
            return data[i+1:i+1+size]
    raise ValueError


def _aac_clock(movie, scale):
    """Require AVC and AAC-LC with 1024 samples per packet, at the track rate."""
    entries = {}
    for name, _, track in _boxes(movie):
        if name != b'trak':
            continue
        mdia = _box(track, b'mdia')[1]
        kind = _box(mdia, b'hdlr')[1][8:12]
        table = _box(_box(mdia, b'minf')[1], b'stbl')[1]
        desc = _box(table, b'stsd')[1]
        if struct.unpack_from('>II', desc) != (0, 1):
            return False
        (entry,) = _boxes(desc[8:])
        entries[kind] = entry
    if entries[b'vide'][0] != b'avc1' or entries[b'soun'][0] != b'mp4a':
        return False
    sound = entries[b'soun'][2]
    if sound[8:10] != b'\0\0' or struct.unpack_from('>I', sound, 24)[0] != scale << 16:
        return False
    stream = _descriptor(_box(sound[28:], b'esds')[1][4:], 3)
    if stream[2] & 0xe0:
        return False
    decoder = _descriptor(stream[3:], 4)
    if decoder[0] != 0x40:
        return False
    config, = struct.unpack_from('>H', _descriptor(decoder[13:], 5))
    rates = (96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050, 16000, 12000, 11025, 8000, 7350)
    return config >> 11 == 2 and not config & 7 and rates[(config >> 7) & 15] == scale


def _restore_tracks(movie, video, scale, audio, audio_scale, runs, footer, indexed_ms):
    """Recover only a verifiable collapse of both clocks in a complete segment.

    Some RTSP clocks force FFmpeg to write most pictures one tick apart
    and stretch an audio packet by minutes. The final picture still has
    its nominal duration. Require the independent AAC packet count and
    the remaining audio clock to agree before changing a single timestamp.
    """
    if not audio or scale < 1000 or not _aac_clock(movie, audio_scale):
        return None
    frames = [n for _, track, _, samples, *_ in runs if track == video for n in samples]
    sound = [n for _, track, _, samples, *_ in runs if track == audio for n in samples]
    if len(frames) < 120 or len(sound) < 120 or frames.count(1) * 2 < len(frames):
        return None
    nominal = frames[-1]
    if not 2*nominal <= scale <= 120*nominal or sound[0] < 3*audio_scale:
        return None
    corrected = round(len(frames)*nominal*1000 / scale)
    raw = round(sum(frames)*1000 / scale)
    audio_ms = round(len(sound)*1024*1000 / audio_scale)
    rest_ms = round((sum(sound[1:])+1024)*1000 / audio_scale)
    if (not 5000 <= corrected <= 180000 or abs(corrected-audio_ms) > 650
            or abs(rest_ms-audio_ms) > 1000 or min(abs(indexed_ms-raw), abs(indexed_ms-corrected)) > 1000):
        return None
    patches = []
    for target, step in ((video, nominal), (audio, 1024)):
        times, rebased = {}, {}
        elapsed = 0
        value = struct.pack('>I', step)
        for pos, track, base, samples, default, tfdt, trun, stride in runs:
            if track != target:
                continue
            times[pos] = base
            rebased[base] = elapsed
            if base != elapsed:
                patches.append((tfdt, struct.pack('>Q', elapsed)))
            if samples[0] != step:
                patches.append((default, value))
            if trun is not None:
                patches.extend((trun+i*stride, value) for i, n in enumerate(samples) if n != step)
            elapsed += len(samples)*step
        if footer:
            for offset, stamp in _random_access(*footer, target, times):
                patches.append((offset, struct.pack('>Q', rebased[stamp])))
    return TimingFix(corrected, tuple(sorted(patches)), 0, True)


def _arrival_tag(movie):
    """A marker written by the recorder only for the fallback input clock."""
    try:
        _, meta = _box(_box(movie, b'udta')[1], b'meta')
        _, tags = _box(meta[4:], b'ilst')
        _, comment = _box(tags, b'\xa9cmt')
        _, data = _box(comment, b'data')
        return data == struct.pack('>II', 1, 0) + b'VeoVeo-arr-v1'
    except (IndexError, ValueError, struct.error):
        return False


def _caught_up(samples, i, scale, step):
    """Look for the excess time paid back immediately after a long sample."""
    delay = samples[i]-step
    short = very_short = 0
    if 2*delay < 3*step:
        return False
    # The catch-up must start promptly. Otherwise an unrelated cluster
    # later in the same fragment might erase a genuine gap.
    # A descheduled reader may deliver almost an entire two-second group
    # at once. Only accept a longer block when its time debt disappears
    # promptly on both tracks. Ignore later bursts and bound the scan.
    window = min(120, 2*scale//step)
    for j, d in enumerate(samples[i+1:i+1+window], 1):
        if 5*d >= scale:
            break
        short += 5*d < 4*step
        very_short += 5*d < step
        delay += d-step
        if j == 3 and (short < 2 or not very_short):
            break
        if 5*abs(delay) <= 3*step:
            return (short >= 3 and very_short >= 1 and
                    (4*samples[i] <= 3*scale or 2*very_short >= j))
        if delay < 0:
            break
    return False


def _queue_release(samples, scale, step):
    """Several overlapping stalls can drain together, once, on both tracks.

    Require an actual train of compressed packets immediately after the
    final long sample. Never use a return to the original end time alone.
    The caller still validates every long interval against the other track.
    """
    holds = [i for i, d in enumerate(samples) if 5*d >= scale]
    if not 2 <= len(holds) <= 12:
        return None
    first, last = holds[0], holds[-1]
    end = sum(samples[:last+1])
    if (end - sum(samples[:first]) > 3*scale or
            4*abs(sum(samples[:first])-first*step) > scale):
        return None
    debt = end-(last+1)*step
    if not scale <= debt*2 <= 4*scale:
        return None
    short = consumed = 0
    for k, d in enumerate(samples[last+1:last+1+min(180,3*scale//step)], 1):
        consumed += d
        short += 5*d < step
        if 4*consumed > 3*scale or (k == 6 and short < 2):
            return None
        if abs(debt + consumed - k*step) <= step:
            if k >= 6 and short*2 >= k:
                return debt/scale, (end+consumed)/scale
            return None
    return None


def _closed_burst(groups, scales, steps):
    """Require independent video and AAC clocks to return to their original cadence."""
    spans = []
    holds = []
    train = []
    isolated = True
    for channel, scale, step in zip((0, 1), scales, steps):
        samples = [d for group in groups for d in group[channel][3]]
        start = groups[0][channel][2]
        length = sum(samples)
        # A full eight seconds can end a few ticks late. Keep the same
        # sub-sample tolerance on both sides of this boundary, without
        # admitting a longer group or an extra sample.
        nominal = len(samples)*step
        if (length < scale or min(length, nominal) > 8*scale or 5*abs(length - nominal) > 3*step
                or max(samples) > 2*scale or 5*max(samples) < scale):
            return False
        # A clump before an interruption cannot explain the interruption.
        # Look for a common stall followed by catch-up on each track.
        candidates = []
        stamp = start
        for i, d in enumerate(samples):
            if not -3*scale <= (stamp-start-i*step)*4 <= 8*scale:
                return False
            if d*5 >= scale:
                if not _caught_up(samples, i, scale, step):
                    isolated = False
                candidates.append((stamp/scale, (stamp+d)/scale))
            stamp += d
        if not candidates:
            return False
        holds.append(candidates)
        train.append((samples, scale, step))
        spans.append((start/scale, (start+length)/scale))
    if not isolated:
        a, b = (_queue_release(*track) for track in train)
        if (a is None or b is None or abs(a[0]-b[0]) > .100 or
                abs(spans[0][0]+a[1]-spans[1][0]-b[1]) > .125):
            return False
    # Every long interval in a block needs an independent match. One
    # coincident pause must not mask a second, one-sided interruption.
    return (all(abs(a-b) < .125 for a, b in zip(*spans))
            and len(holds[0]) == len(holds[1])
            and all(min(q, s)-max(p, r) >= .075 and max(abs(p-r), abs(q-s)) < .125
                    for (p, q), (r, s) in zip(*holds)))


def _cadence_start(groups, scales, steps, totals):
    """Find an independently timed suffix after a short, fast startup.

    A recorder may drain a prefilled connection faster than real time.
    Never move that prefix. Require excess samples (not missing ones)
    on BOTH tracks, and the same whole-track check on the entire suffix.
    """
    def balanced(drift):
        return all(4*abs(error) <= 3*step for error, step in zip(drift, steps))

    if balanced(totals):
        return 0
    initial = list(totals)
    if initial[0] > 0:
        # Sound may start before a decodable keyframe is available. A long
        # first picture can account for a positive video drift only in the
        # startup window. Keep it and all of the leading sound untouched.
        hold = groups[0][0][3][0] - steps[0]
        if not scales[0] <= 4*hold <= 8*scales[0]:
            return None
        initial[0] -= hold
        if abs(initial[0]/scales[0] - initial[1]/scales[1]) > .080:
            return None
    if any(error > -2*step or -error*1000 > 480*hz
           for error, step, hz in zip(initial, steps, scales)):
        return None
    remaining = list(totals)
    for n, group in enumerate(groups[:4], 1):
        if n >= len(groups):
            break
        starts = []
        for ch, (row, scale, step) in enumerate(zip(group, scales, steps)):
            span = sum(row[3])
            remaining[ch] -= span - len(row[3])*step
            starts.append((row[2]+span)/scale)
        if (min(starts) >= 2 and max(starts) <= 8 and abs(starts[1]-starts[0]) < .125
                and balanced(remaining)):
            return n
    return None


def _pace_arrivals(movie, video, scale, audio, audio_scale, runs, footer, indexed_ms):
    """Play clustered receipt times evenly inside a short, confirmed burst only.

    A timestamp gap alone proves nothing. Require two matching clocks and a
    compensating train of bunched packets. Preserve both track endpoints and
    the byte positions of every sample. Metadata overlays are playback-only.
    """
    if (not audio or not footer or not 5000 <= indexed_ms <= 180000
            or scale < 1000 or not _aac_clock(movie, audio_scale)):
        return None
    channels = [[row for row in runs if row[1] == k] for k in (video, audio)]
    if not all(channels) or abs(len(channels[0])-len(channels[1])) > 1:
        return None
    scales = (scale, audio_scale)
    # The final video sample has the encoder's nominal frame duration.
    steps = (channels[0][-1][3][-1], 1024)
    if not 10*steps[0] <= scale <= 60*steps[0]:
        return None
    drifts = []
    for rows, hz, step in zip(channels, scales, steps):
        samples = [d for row in rows for d in row[3]]
        total = sum(samples)
        if len(samples) < 120 or abs(total*1000 - indexed_ms*hz) > 120*hz:
            return None
        drifts.append(total-len(samples)*step)
    groups = list(zip(*channels))
    if any(v[0] != a[0] for v, a in groups):
        return None
    n = _cadence_start(groups, scales, steps, drifts)
    if n is None or (n and any(indexed_ms*hz - 1000*pair[2] < 7000*hz
                               for pair, hz in zip(groups[n], scales))):
        return None
    patches = []
    moved = {video: {}, audio: {}}
    while n < len(groups):
        # The same stall may start just before a keyframe on the audio
        # track and just after it on the video track.
        if not any(5*max(row[3]) >= hz for row, hz in zip(groups[n], scales)):
            # Two accumulating queues can start just before the holds.
            # Only include the preceding fragment if both tracks already
            # owe at least two samples and both go on to stall repeatedly.
            preceding = (n+1 < len(groups) and
                         all(sum(row[3]) >= (len(row[3])+2)*step
                             for row, step in zip(groups[n], steps)) and
                         all(sum(5*d >= hz for d in row[3]) >= 2
                             for row, hz in zip(groups[n+1], scales)))
            if not preceding:
                n += 1
                continue
        for end in range(n+1, min(n+4, len(groups))+1):
            block = groups[n:end]
            if any(row[6] is None for pair in block for row in pair):
                # A default duration has no per-sample field to patch.
                # Keep this origin intact and try the next fragment.
                n += 1
                break
            if not _closed_burst(block, scales, steps):
                continue
            for rows in zip(*block):
                start = rows[0][2]
                length = sum(sum(row[3]) for row in rows)
                count = sum(len(row[3]) for row in rows)
                seen = 0
                for _, track, base, samples, default, tfdt, trun, stride in rows:
                    new = start + (seen*length)//count
                    if new != base:
                        patches.append((tfdt, struct.pack('>Q', new)))
                        moved[track][base] = new
                    for j, d in enumerate(samples):
                        duration = ((seen+1)*length)//count - (seen*length)//count
                        if d != duration:
                            entry = struct.pack('>I', duration)
                            patches.append((trun+j*stride, entry))
                            if j == 0:
                                patches.append((default, entry))
                        seen += 1
            n = end
            break
        else:
            n += 1
    if not patches:
        return None
    for track, rows in zip((video, audio), channels):
        times = {row[0]:row[2] for row in rows}
        for pos, stamp in _random_access(*footer, track, times):
            if stamp in moved[track]:
                patches.append((pos, struct.pack('>Q', moved[track][stamp])))
    return TimingFix(indexed_ms, tuple(sorted(patches)), 0, paced=True)


def timing_fix(fd, indexed_ms, *, playback=False):
    """Describe a virtual correction of recording clocks, never modify the file.

    The affected FFmpeg recordings have a long first video sample followed
    by normal cadence. The independently timed audio still spans the minute.
    Read bounded metadata only, leave the descriptor and every mdat intact.
    """
    try:
        tracks = {}
        audio_packets = 0
        times = {}
        stamps = []
        frames = []
        first = None
        runs, footer = [], None
        collapsed = arrivals = False
        sample_budget = 65536
        for kind, pos, length, body in _metadata(fd):
            if kind == b'moov':
                movie = body
                arrivals = playback and _arrival_tag(movie)
                (video, scale), (audio, audio_scale) = _tracks(body)
                tracks[video] = 0
                if audio:
                    tracks[audio] = 0
            elif kind == b'mdat':
                if length != payload+8:
                    return None
            elif kind == b'mfra':
                if collapsed or arrivals:
                    footer = body, pos+8
                else:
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
                    if track == audio:
                        audio_packets += len(samples)
                    if not frames or collapsed or arrivals:
                        flags, = struct.unpack_from('>I', _box(traf, b'trun')[1])
                        runs.append((pos, track, base, samples, default, tfdt, trun, 8 if flags & 0x200 else 4))
                    if track != video:
                        continue
                    if not frames:
                        collapsed = samples.count(1)*2 >= len(samples)
                        if not (collapsed or arrivals) and (trun is None or samples[0]*4 < scale):
                            return None
                        first = default, trun
                    else:
                        stamps.append((tfdt, base))
                    times[pos] = base
                    frames.extend(samples)
                if not payload:
                    return None
        if collapsed:
            return _restore_tracks(movie, video, scale, audio, audio_scale, runs, footer, indexed_ms)
        if arrivals:
            if first and first[1] is not None and frames[0]*4 >= scale:
                # The index and export paths already account for a false
                # leading duration. Playback must agree on the same origin.
                lead = timing_fix(fd, indexed_ms)
                if lead:
                    return lead
            return _pace_arrivals(movie, video, scale, audio, audio_scale, runs, footer, indexed_ms)
        if not first or len(frames) < 32:
            return None
        nominal = median_low(frames[1:])
        excess = frames[0] - nominal
        if excess*4 < scale or not 2*nominal <= scale <= 120*nominal:
            return None
        raw_ms = round(tracks[video]*1000 / scale)
        corrected = round((tracks[video]-excess)*1000 / scale)
        if min(abs(indexed_ms-raw_ms), abs(indexed_ms-corrected)) > 1000:
            return None
        verify_lead = excess < scale or any(abs(n-nominal) > nominal//2 for n in frames[1:])
        if verify_lead:
            # A short lead is ambiguous without independent evidence. Verify
            # both the AAC packet count and its own clock before removing
            # only the extra time in the first sample. Preserve missing
            # frames later in the minute, including a lost frame at an IDR.
            if (not audio or audio_packets < 120 or len(frames) < 120 or scale < 1000
                    or abs(corrected-C.SEGMENT_SECONDS*1000) > 2500
                    or excess > 6*scale or not _aac_clock(movie, audio_scale)):
                return None
            count_ms = round(audio_packets*1024*1000 / audio_scale)
            timed_ms = round(tracks[audio]*1000 / audio_scale)
            # A brief AAC gap can leave fewer packets than its clock spans.
            # Allow up to 100 ms more missing sound only for a multi-second
            # first hold when the audio clock itself confirms the minute.
            small_gap = (excess >= 2*scale and count_ms < timed_ms <= corrected
                         and corrected-timed_ms <= 400 and corrected-count_ms <= 500)
            if ((abs(corrected-count_ms) > 400 and not small_gap) or abs(count_ms-timed_ms) > 180
                    or abs(raw_ms-count_ms)-abs(corrected-count_ms) < 200
                    or abs(raw_ms-timed_ms)-abs(corrected-timed_ms) < 200):
                return None
            irregular = [n for n in frames[1:] if abs(n-nominal) > 1]
            if len(irregular) > 2 or any(abs(n-2*nominal)>1 for n in irregular):
                return None
        if audio:
            audio_ms = round(tracks[audio]*1000 / audio_scale)
            if abs(corrected-audio_ms) > 1000 or abs(corrected-audio_ms) >= abs(raw_ms-audio_ms):
                return None
        elif excess < 30*scale or abs(corrected-C.SEGMENT_SECONDS*1000) > 1000:
            return None
        patches = [(offset, struct.pack('>I', nominal)) for offset in first]
        patches.extend((offset, struct.pack('>Q', stamp-excess)) for offset, stamp in stamps)
        return TimingFix(corrected, tuple(sorted(patches)), raw_ms-corrected, verified_lead=verify_lead)
    except (OSError, ValueError, IndexError, KeyError, struct.error, TypeError):
        return None


def overlay(chunk, offset, patches):
    """Apply just the bytes intersecting a response, even mid-integer."""
    end = offset + len(chunk)
    result = None
    # Sorted non-overlapping patches may straddle a range boundary. Avoid
    # walking every audio packet for every chunk of a multi-camera seek.
    first = max(0, bisect_left(patches, (offset,)) - 1)
    for i in range(first, len(patches)):
        pos, data = patches[i]
        if pos >= end:
            break
        a, b = max(pos, offset), min(pos + len(data), end)
        if b > a:
            if result is None:
                result = bytearray(chunk)
            result[a-offset:b-offset] = data[a-pos:b-pos]
    return chunk if result is None else bytes(result)


def copy_timed(fd, dest, fix):
    # FFmpeg needs a seekable input. Keep this copy in the private, bounded
    # cache and discard it as soon as the remux finishes.
    size = os.fstat(fd).st_size
    pos = 0
    while pos < size:
        part = os.pread(fd, min(size-pos, 512*1024), pos)
        if not part:
            raise OSError('Incomplete video')
        dest.write(overlay(part, pos, fix.patches))
        pos += len(part)
    dest.seek(0)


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


def _decode(fd, offset, window=None):
    # The child gets only the open MP4. No supplied URL, credentials, audio
    # streams, HLS playlist, temporary files or extra camera connections.
    # Accurate input seeking resets the requested instant to zero. Reject a
    # subsequent decoded picture at or past the exclusive event/gap boundary.
    if window is not None and window <= 0:
        raise ValueError('Empty preview window')
    trim = 'trim=end=%.3f,' % (window / 1000) if window is not None else ''
    cmd = [C.FFMPEG, '-nostdin', '-loglevel', 'error', '-filter_threads', '1',
           '-ss', '%.3f' % (offset / 1000), '-threads', '1', '-protocol_whitelist', 'file',
           '-f', 'mov', '-i', C.media_fd(fd), '-map', '0:v:0', '-an', '-sn', '-dn',
           '-vf', trim + 'scale=320:180:force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1',
           '-frames:v', '1', '-threads', '1', '-c:v', 'mjpeg', '-q:v', '5', '-f', 'image2pipe', 'pipe:1']
    result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            pass_fds=(fd,), timeout=4)
    data = result.stdout
    if (result.returncode or len(data) > _MAX_BYTES or not data.startswith(b'\xff\xd8\xff')
            or not data.endswith(b'\xff\xd9')):
        raise ValueError('No preview frame')
    return data


def _frame(row, sample, *, event=False, until=None):
    global _next_start
    with _open(row) as (fd, info):
        key = (row['cam'], row['id'], info.st_dev, info.st_ino, info.st_mtime_ns,
               info.st_size, sample - row['start_ms'], until)
        with _lock:
            now = time.monotonic()
            hit = _cache.get(key)
            if hit and now < hit[0]:
                _cache.move_to_end(key)
                return hit[1]
            # Never queue FFmpeg jobs behind another viewer's scrub.
            # Event repairs already have a separate bounded admission
            # limit. Do not make them compete with the scrub cooldown.
            if not event:
                if now < _next_start or not _decoder.acquire(blocking=False):
                    return None
                _next_start = now + _INTERVAL
        try:
            offset = sample - row['start_ms']
            fix = timing_fix(fd, row['dur_ms'], playback=True)
            if fix and 0 < offset < fix.duration_ms:
                offset += fix.shift_ms
            # A clip using the original clock may have an unshifted first frame.
            # Limit the window before rescaling so no later event can appear.
            bounds = () if until is None else (until - sample,)
            if fix and (fix.rebuilt or fix.paced):
                if (offset >= fix.duration_ms or info.st_size > 96 * 1024**2 or
                        C.disk_usage(C.CACHE_DIR)[1] < info.st_size + 96 * 1024**2):
                    return None
                with tempfile.TemporaryFile(dir=C.CACHE_DIR) as copy:
                    copy_timed(fd, copy, fix)
                    data = _decode(copy.fileno(), offset, *bounds)
            else:
                data = _decode(fd, offset, *bounds)
            with _lock:
                _cache[key] = (time.monotonic() + 120, data)
                _cache.move_to_end(key)
                while len(_cache) > _FRAMES:
                    _cache.popitem(last=False)
            return data
        finally:
            if not event:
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
