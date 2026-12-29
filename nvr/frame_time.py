"""Match random-access pictures from a single writer to its closed MP4.

The segmenter may wait for audio before closing. The live FIFO sees the
same H.264 access units before that wait. Keep only short-lived digests
and times in memory. Never wait on the recorder or retime a media packet.
"""
from collections import Counter, deque
import hashlib
import os
from statistics import median_low
import struct
import time
from typing import NamedTuple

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
    complete = False
    declared = None
    counter = None
    for pos in range(376, min(len(group) - 187, PREFIX_BYTES), 188):
        if group[pos] != 0x47:
            return None
        pid = (group[pos+1] & 31) * 256 + group[pos+2]
        if pid != 256:
            continue
        control = group[pos+3]
        if group[pos+1] & 128 or control & 192:
            return None
        if not control & 16:
            continue
        if counter is not None and (control & 15) != counter:
            return None
        start = pos + (5 + group[pos+4] if control & 32 else 4)
        if group[pos+1] & 64:
            if (start+9 > pos+188 or group[start:start+4] != b'\0\0\1\xe0'
                    or group[start+6] & 192 != 128 or start+9+group[start+8] >= pos+188):
                return None
            if data:
                # The recorder starts a video PES per picture. Its next
                # header closes an otherwise unspecified length. Reaching
                # the bounded prefix by itself is never such a boundary.
                complete = counter is not None and declared is None
                if not complete:
                    return None
                break
            length = group[start+4] * 256 + group[start+5]
            if length:
                declared = length - 3 - group[start+8]
                if declared <= 0:
                    return None
            counter = control & 15
            start += 9 + group[start+8]
        if counter is not None:
            counter = (counter + 1) & 15
        if start >= pos + 188:
            return None
        data.extend(group[start:pos+188])
        if declared is not None and len(data) >= declared:
            if len(data) != declared:
                return None
            complete = True
            break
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
                return _picture_key(data, pos, len(data)-pos if complete else _SAMPLE)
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


class InputTimes(deque):
    """One bounded clock per writer. The reader can reset it in one assignment."""
    def __init__(self):
        super().__init__(maxlen=512)
        self.clock = SourceClock()

    def discontinuity(self):
        # A segment already being indexed can finish with its old snapshot.
        # Clear the samples first. A delayed file notification must not
        # seed the new clock with pictures from before the loss.
        self.clear()
        self.clock = SourceClock()


class SourceClock:
    """Separate a change in transport delay from the continuous media clock."""
    def __init__(self):
        self.last = None
        self.edge = None

    def follow(self, number, label, duration):
        # Link only independently identified, consecutive sections of an
        # unbroken RTP clock. A restart gets its own InputTimes. Never use
        # file dates as an initial lock, or apply this to a wall-clock mux.
        if not 100 <= duration <= 180000:
            return None
        wall = round((time.time() - time.monotonic()) * 1000)
        last = self.last
        if last and (number != last.number + 1 or abs(last.boundary-label) > 2
                     or abs(last.wall-wall) > 80):
            last = None
        phase = Phase(number, label + duration, wall, last)
        # The preceding index position can bound a new correction.
        # Evidence for a slow boundary is independent of that position.
        # Neither can establish a clock or survive a break in the source.
        edge = self.edge
        if (edge and number == edge[0]+1 and abs(label-edge[1]) <= 2
                and abs(wall-edge[2]) <= 80 and duration <= 20000):
            phase.applied = edge[3]
            phase.prior_support = edge[4]
        return phase

    def committed(self, phase, original, start):
        if phase.measured is not None:
            self.last = phase
        self.edge = (phase.number, phase.boundary, phase.wall, start-original,
                     phase.next_support if start-original == phase.applied else None)


class _Boundary(NamedTuple):
    """Observed input offset and independent close, valid for one neighbor."""
    measured: int
    closed: int
    late_close: bool = False
    repeated: tuple = ()


class Phase:
    """A tentative anchor, kept only following a successful index commit."""
    def __init__(self, number, boundary, wall, last):
        self.number, self.boundary, self.wall = number, boundary, wall
        self.last = last
        self.measured = None
        self.queue = 0
        self.offset = None
        self.applied = None
        self.confirmed = False
        self.last_arrival = None
        self.closed = None
        self.prior_support = self.next_support = None

    def place(self, original, candidate):
        # Short files can first acquire a reliable clock several fragments
        # after start. Limit that correction to less than a typical frame
        # per boundary. Don't inherit this bound on a large discontinuity.
        if self.applied is None or self.measured is None:
            return candidate
        delta = candidate-original-self.applied
        if abs(delta) > 1200:
            return candidate
        return original+self.applied+max(-40, min(40, delta))

    def lock(self, observed, original, duration, closed, *, witnessed=False):
        self.closed = closed
        self.offset = self.measured = observed - original
        prev, self.last = self.last, None  # never keep an unbounded chain
        if prev is None:
            return observed
        step = self.measured - prev.measured
        # A burst can be followed by a lasting extra queue, even though
        # every picture is still present and the PTS are continuous. Match
        # the normal oscillator drift. Reject a large phase change rather
        # than progressively moving the entire recording onto a late feed.
        queue = prev.queue
        limit = max(6, duration // 2000)
        # A proven long queue can drain by less than 100 ms between
        # files. Do not move the capture clock by the size of the whole
        # queue when the change falls between jitter and a larger step.
        extending = prev.queue > 1200 and -prev.queue - 90 <= step < 100
        if abs(step) >= 100 or (extending and abs(step) > limit):
            queue = max(0, queue + step)
        if extending and abs(self.measured - prev.offset) <= 85:
            queue = 0
        # A larger queue needs a verified transition inside a segment.
        # Retain it only while stable, or when its known delay drains.
        # No special treatment for an unidentified jump at a file boundary.
        ceiling = 2250 if witnessed or extending else 1200
        if queue > ceiling or abs(step) > ceiling:
            return observed
        expected = original + prev.offset
        corrected = max(expected-limit, min(expected+limit, observed-queue))
        close_limit = min(2800, max(2500, queue+550)) if ceiling > 1200 else 2500
        if (abs(corrected-original) > 5500 or not -300 <= closed-corrected-duration <= close_limit
                or not -100 <= observed-corrected <= ceiling):
            return observed
        self.queue = queue
        self.confirmed = abs(step) <= 85
        self.offset = corrected - original
        return corrected


def _plateau(points):
    """A short burst of late arrivals must not decide the clock."""
    if len(points) < 3:
        return None
    middle = median_low(value for _, value in points)
    # A busy relay can add time, but cannot deliver a picture from the
    # future. Require real support over time, not just a dense packet burst.
    if any(not -90 <= value-middle <= 220 for _, value in points):
        return None
    close = [pts for pts, value in points if abs(value-middle) <= 90]
    if len(close) < max(3, .8*len(points)) or close[-1]-close[0] < 2000:
        return None
    return middle


def _step_anchor(pairs, duration, expected, *, confirmed=False):
    """Two tight, ordered plateaus in one file with one bounded transition."""
    if len(pairs) < 6:
        return None
    points = sorted(pairs)
    if (points[0][0] > duration*.25 or points[-1][0] < duration*.75
            or points[-1][0]-points[0][0] < duration*.60):
        return None
    values = [t for _,t in points]
    at = max(range(1, len(values)), key=lambda i: abs(values[i]-values[i-1]))
    if confirmed and duration >= 30000:
        # When a writer stalls between two keyframes, at most one sample
        # can land partway up the step. Do not discard outliers elsewhere,
        # infer a step at a file edge, or accept a second transition.
        for end, start in ((at, at), (at-1, at), (at, at+1)):
            before = _plateau(points[:end])
            after = _plateau(points[start:])
            if (before is not None and after is not None and abs(before-expected) <= 90
                    and 1200 < after-before <= 2250 and 1200 < after-expected <= 2250
                    and (end == start or before+220 < values[end] < after-90)):
                return after, True
    left, right = values[:at], values[at:]
    if (min(len(left), len(right)) < 2 or max(left)-min(left) > 90
            or max(right)-min(right) > 90):
        return None
    before, after = median_low(left), median_low(right)
    if (min(abs(before-expected), abs(after-expected)) <= 90
            and 100 <= abs(after-before) <= 1200):
        return after, False
    return None


def _short_support(live, recorded, pairs, original, duration, closed):
    """A repeated later slice can confirm a time but never select one."""
    # An encoder can repeat the top rows of every other IDR on a static
    # scene. Require an independent, unique leading picture and the file
    # close, plus exactly one plausible arrival for every other picture.
    if not pairs or len(set(k for k, _ in recorded)) != len(recorded):
        return False
    first, anchor = min(pairs)
    if (first > 100 or first != min(t for _, t in recorded)
            or abs(anchor-original) > 1200 or abs(closed-duration-anchor) > 150
            or max(t for _, t in recorded)-first < duration*.42):
        return False
    for key, pts in recorded:
        if not 0 <= pts < duration:
            return False
        near = [abs(t-pts-anchor) for k,t in live if k == key and abs(t-pts-anchor) <= 1200]
        if len(near) != 1 or near[0] > 85:
            return False
    return True


def _repayment(pairs, phase, original, duration):
    """A known queue can drain over several IDRs, all in arrival order."""
    prev = phase.last if phase else None
    if not prev or prev.queue < 100 or len(pairs) < 4:
        return None
    points = sorted(pairs)
    if (points[0][0] > duration * .25 or points[-1][0] < duration * .70
            or points[-1][0] - points[0][0] < duration * .60):
        return None
    base = original + prev.offset
    highest = original + prev.measured
    if (abs(points[0][1] - highest) > 85 or abs(points[-1][1] - base) > 85
            or highest - points[-1][1] < 100):
        return None
    lowest = highest
    for _, value in points:
        if value > lowest + 85 or value < base - 85:
            return None
        lowest = min(value, lowest)
    return points[-1][1]


def _short_step(pairs, phase, duration):
    """Allow a single queue step only when it begins at the last known phase."""
    if phase is None or phase.last is None or len(pairs) < 3:
        return None
    points = sorted(pairs)
    if points[0][0] > 100 or points[-1][0] - points[0][0] < duration*.60:
        return None
    values = [t for _, t in points]
    at = max(range(1, len(values)), key=lambda i: abs(values[i]-values[i-1]))
    left, right = values[:at], values[at:]
    if len(right) < 2 or max(right)-min(right) > 85:
        return None
    expected = phase.last.boundary + phase.last.measured
    if any(abs(t-expected) > 85 for t in left):
        return None
    after = median_low(right)
    if 100 <= abs(after-expected) <= 1200:
        return after, False
    # A short clip needs two preceding measurements and at least two
    # independent, well spaced keyframes on each side of the transition.
    if (phase.last.confirmed and not phase.last.queue and len(left) >= 2
            and points[at-1][0] - points[0][0] >= 750
            and points[-1][0] - points[at][0] >= 750
            and max(left) - min(left) <= 85 and 1200 < after-expected <= 2250
            and 1200 < after-median_low(left) <= 2250):
        return after, True
    return None


def _arrival_pair(live, recorded, expected, closed):
    """Identify two ordered arrivals relative to an established clock.

    The leading picture must be independent. A repeated second slice is
    usable only if all its other copies predate this file. Require both
    packets in arrival order, before the close.
    """
    if len(recorded) != 2:
        return None
    (first, start), (second, pos) = recorded
    if pos <= start:
        return None
    leading = [(i,at) for i,(k,at) in enumerate(live) if k == first]
    later = [(i,at) for i,(k,at) in enumerate(live) if k == second and at >= expected-1200]
    if len(leading) != 1 or len(later) != 1:
        return None
    i, a = leading[0]
    j, b = later[0]
    if i >= j or not a < b <= closed:
        return None
    return a, a-start-expected, b-pos-expected


def _isolated_delay(pair, previous, tail):
    """Verify an isolated late IDR. Never use it to pick a new timestamp."""
    if not pair or previous.queue:
        return False
    a, lead, lag = pair
    if abs(lead) <= 85:
        # The opening picture and close agree with the preceding file.
        return 85 < lag <= 1200 and abs(tail-lead) <= 150
    if not 85 < lead <= 1200 or abs(lag) > 85:
        return False
    # The next IDR can unblock the preceding file. Require direct
    # corroboration at that boundary if there is only one prior lock.
    return ((previous.confirmed and lead <= 150)
            or (previous.closed is not None and -25 <= previous.closed-a <= 85))


def _slow_close(pair, prior_close, tail):
    """The preceding close and both current packets agree. Only the write lags."""
    arrival, lead, lag = pair
    return (150 < tail <= 300 and -25 <= prior_close-arrival <= 85
            and max(abs(lead), abs(lag), abs(lead-lag)) <= 85)


def _adjacent_delay(live, recorded, original, duration, closed, phase):
    """Cross-check both sides of one delayed boundary using actual arrivals."""
    prior = phase.prior_support
    if abs(prior.measured) > 1200:
        return False
    expected = original + prior.measured
    pair = _arrival_pair(live, recorded, expected, closed)
    if not pair:
        return False
    arrival, lead, lag = pair
    if not -25 <= prior.closed-arrival <= 85:
        return False
    tail = closed - duration - expected
    if prior.late_close:
        # The delayed opener explains the preceding late close. Retain
        # only the independently observed *second* IDR and timely close.
        if 85 < lead <= 1200 and abs(lag) <= 85 and abs(tail) <= 150:
            phase.next_support = _Boundary(prior.measured+lag, closed)
            return True
        return False
    if prior.repeated:
        # Two late interior IDRs in a row. The previous digest and its
        # exact arrival must still be present in this writer's history.
        return (abs(lead) <= 85 and 85 < lag <= 1200 and abs(tail) <= 150
                and abs(tail-lead) <= 150 and recorded[1][0] == prior.repeated[0]
                and live.count(prior.repeated) == 1)
    # A verified end and close can corroborate two timely IDRs even
    # when this file is itself slow to close. No further carry.
    return _slow_close(pair, prior.closed, tail)


def _short_continuation(live, recorded, original, duration, closed, phase):
    """Keep an existing offset when a short file cannot pick a new one.

    An occasional repeated IDR or late file close must not undo an entire
    session's measured offset. Require continuous input PTS and evidence
    in this file. If a unique, timely opener or close is missing, require
    two preceding measurements or corroboration at the shared boundary.
    A prediction cannot start a new clock.
    """
    previous = phase.last
    if (phase.applied is None or abs(phase.applied) > 1200
            or not 2 <= len(recorded) < 6 or duration > 20000
            or len({k for k, _ in recorded}) != len(recorded)):
        return None
    pts = [p for _, p in recorded]
    if min(pts) < 0 or min(pts) > 100 or max(pts) >= duration or max(pts)-min(pts) < duration*.42:
        return None
    if previous is None:
        if phase.prior_support and _adjacent_delay(live, recorded, original, duration, closed, phase):
            return original + phase.applied
        return None
    if abs(previous.measured) > 1200:
        return None
    expected = original + previous.measured
    tail = closed - duration - expected
    if not -150 <= tail <= 600:
        return None
    close_ok = tail <= 150
    pair = _arrival_pair(live, recorded, expected, closed)
    if close_ok and _isolated_delay(pair, previous, tail):
        if previous.confirmed and pair[2] > 85:
            key, pos = recorded[1]
            phase.next_support = _Boundary(previous.measured, closed,
                                           repeated=(key, expected+pos+pair[2]))
        return original + phase.applied
    if not previous.confirmed:
        if (pair and not previous.queue and previous.closed is not None
                and _slow_close(pair, previous.closed, tail)):
            return original + phase.applied
        return None
    matches = []
    unique = False
    for key, pos in recorded:
        hits = [at-pos-expected for k,at in live if k == key]
        # A previous file's copy alone is a missing observation. A
        # conflicting observation during or after this file still vetoes it.
        if not hits or max(hits) + pos < -1200:
            continue
        near = [d for d in hits if abs(d) <= 1200]
        if len(near) != 1 or not -85 <= near[0] <= 150:
            return None
        if abs(near[0]) <= 85:
            matches.append(pos)
            unique |= len(hits) == 1
    # A single unambiguous match needs a punctual close. With a delayed
    # close use matching pictures across the file including a unique one.
    spans = len(matches) >= 2 and max(matches)-min(matches) >= duration*.42
    if not ((close_ok and (unique or spans)) or (unique and spans)):
        return None
    if not close_ok and pair and not previous.queue and len(matches) == 2:
        phase.next_support = _Boundary(previous.measured, closed, late_close=True)
    return original + phase.applied


def estimate(live, recorded, original, duration, closed, *, ingress=False, phase=None):
    # The writer can retain several minutes, including the same image
    # in an unrelated movie. Keep a generous margin around the label
    # (accepted offsets never exceed 5.5 s). No duplicate can choose a
    # timestamp here, including repeats near either boundary.
    # Evaluate both paths against exactly the same eligible pictures.
    live = [(key, at) for key, at in live
            if original - 10000 <= at <= original + duration + 10000]
    if ingress and phase is not None:
        # A faster drain is possible, but the later picture cannot have
        # arrived earlier. Check before attempting any fallback, including
        # the one-file continuation. Equal millisecond stamps are valid.
        count = Counter(key for key, _ in live)
        stored = Counter(key for key, _ in recorded)
        matched = {k: (i, at) for i,(k, at) in enumerate(live) if count[k] == 1}
        last_time = phase.last.last_arrival if phase.last else None
        last_pos = last_pts = -1
        for key, pts in recorded:
            if key not in matched or stored[key] != 1 or not 0 <= pts < duration:
                continue
            pos, at = matched[key]
            if pos <= last_pos or pts <= last_pts or (last_time is not None and at < last_time):
                # A static slice retained from the preceding file is a
                # missing sample, not a new match. It may qualify only for
                # the independently corroborated single-file continuation.
                if (phase.last and phase.last.last_arrival is not None
                        and at <= phase.last.last_arrival and at < original + phase.last.measured - 1200):
                    return _short_continuation(live, recorded, original, duration, closed, phase)
                return None
            last_pos, last_pts, last_time = pos, pts, at
        phase.last_arrival = last_time
    stamp = _measure(live, recorded, original, duration, closed, ingress=ingress, phase=phase)
    if (stamp is None and ingress and phase is not None
            and (phase.last is not None or phase.prior_support is not None)):
        return _short_continuation(live, recorded, original, duration, closed, phase)
    return stamp


def _measure(live, recorded, original, duration, closed, *, ingress, phase):
    """Use only unique picture matches that agree across most of the file."""
    observed = Counter(key for key, _ in live)
    stored = Counter(key for key, _ in recorded)
    times = dict(live)
    pairs = [(pts,times[key]-pts) for key,pts in recorded
             if observed[key] == stored[key] == 1 and 0 <= pts < duration]
    if ingress and pairs and len(recorded) < 6 and duration <= 20000:
        # Only the original input clock may qualify a short fragment.
        supported = len(pairs) < len(recorded)
        if supported and not _short_support(live, recorded, pairs, original, duration, closed):
            return None
        points = sorted(p for p, _ in pairs)
        starts = sorted(t for _, t in pairs)
        anchor = median_low(starts)
        witnessed = False
        if starts[-1] - starts[0] > 85:
            if supported:
                return None
            anchor = _repayment(pairs, phase, original, duration)
            if anchor is None:
                step = _short_step(pairs, phase, duration)
                if step is None:
                    return None
                anchor, witnessed = step
                if witnessed and not -100 <= closed - anchor - duration <= 250:
                    return None
        tail = closed - anchor - duration
        if points[0] > 100 or abs(anchor - original) > 5500:
            return None
        if supported:
            # All timing comes from the unique matches.
            if phase is not None:
                return phase.lock(anchor, original, duration, closed)
            return anchor
        if len(points) == 1:
            # One key alone does not establish continuity. Require a second
            # clock (the last write), tightly bounded on a short final GOP.
            if duration > 3000 or abs(tail) > 150 or abs(anchor - original) > 1200:
                return None
            # At shutdown a single final GOP can inherit a measured queue,
            # but one picture must never establish or advance that queue.
            if (phase and phase.last and phase.applied is not None
                    and abs(anchor-original-phase.last.measured) <= 85):
                # Use the position actually indexed, including a partial
                # correction. A final GOP must not skip the remaining steps.
                return original + phase.applied
        elif points[-1] - points[0] < duration * .42 or not -200 <= tail <= 1050:
            return None
        # A camera can write short files for the whole session. Start the
        # chain only with at least two independent concordant pictures.
        if phase is not None and len(points) >= 2:
            return phase.lock(anchor, original, duration, closed, witnessed=witnessed)
        return anchor
    if len(pairs) < 6:
        return None
    anchor = median_low(t for _,t in pairs)
    stable = [p for p,t in pairs if abs(t-anchor) <= 220]
    step = None
    if ingress and phase is not None and phase.last is not None and len(stable) < len(pairs):
        # Keep the late plateau even when the earlier one alone covers
        # 80%. Otherwise the next file would begin with an unknown delay.
        repaid = _repayment(pairs, phase, original, duration)
        step = ((repaid, False) if repaid is not None else
                _step_anchor(pairs, duration, original + phase.last.measured,
                             confirmed=phase.last.confirmed and not phase.last.queue))
    witnessed = False
    if step is not None:
        anchor, witnessed = step
    elif (len(stable) < max(6, .8*len(pairs)) or min(stable) > duration*.25
          or max(stable) < duration*.75 or max(stable)-min(stable) < duration*.60):
        return None
    if abs(anchor-original) > 5500 or not -300 <= closed-anchor-duration <= 1300:
        return None
    if ingress and phase is not None:
        # A mixed minute has no single arrival time. If the close does
        # not corroborate the delayed portion, reject the observation
        # before lock() can seed the following file with the late time.
        if witnessed and not -100 <= closed-anchor-duration <= 550:
            return None
        return phase.lock(anchor, original, duration, closed, witnessed=witnessed)
    return anchor


def matched_start(path, info, live, original, duration, *, ingress=False, phase=None):
    """Indexer only. A gap in the tap or any unfamiliar format is harmless."""
    if not live or not 100 <= duration <= 180000:
        return None
    if not ingress and (len(live) < 6 or duration < 10000):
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
            return estimate(live,recorded,original,duration,info.st_mtime_ns//1000000,
                            ingress=ingress, phase=phase)
        finally:
            os.close(fd)
    except (OSError,ValueError,KeyError,IndexError,struct.error,ArithmeticError):
        return None
