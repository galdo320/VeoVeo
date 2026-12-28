"""Motion evidence for people and vehicles in a short series of snapshots."""
from collections import Counter
from functools import lru_cache
import time

import numpy as np

from .ai import LABELS


def _box(detection, shape):
    h, w = shape
    if detection.get('box') is None:
        return None
    x, y, dx, dy = detection['box']
    left, right = max(0, round(x*w)), min(w, round((x+dx)*w))
    top, bottom = max(0, round(y*h)), min(h, round((y+dy)*h))
    if min(right-left, bottom-top) >= 3:
        return left, top, right, bottom


def supported_people(samples):
    """Keep confident people at rest. Check uncertain boxes against nearby pixels.

    A static object can trigger the same weak prediction in many frames. Use
    the existing gray thumbnails, never an extra inference or camera request.
    Leave the original window intact for the next overlapping classification.
    """
    @lru_cache(maxsize=11)  # Adjacent pairs in a 12-frame window.
    def changes(i):
        a, b = samples[i][1], samples[i + 1][1]
        if a is None or b is None or a.shape != b.shape:
            return None
        delta = a.astype(np.int16) - b
        diff = np.abs(delta - np.median(delta)) >= 16
        baseline = diff.mean()
        return (diff, baseline) if baseline < .18 else None

    def supported(i, d):
        if d['label'] != 'person' or d.get('score', 0) >= .65:
            return True
        for j in (i - 1, i + 1):
            if not 0 <= j < len(samples):
                continue
            pair = changes(min(i, j))
            if pair is None:
                continue
            diff, baseline = pair
            box = _box(d, diff.shape)
            if not box:
                continue
            x, y, r, b = box
            region = diff[y:b, x:r]
            # A small posture change can support a repeated detection. A
            # single glimpse needs more change, e.g. a fast crossing.
            repeated = any(other['label'] == 'person' and
                           (old := _box(other, diff.shape)) and _same_spot(box, old)
                           for other in samples[j][0])
            minimum = max(.05 if repeated else .14, baseline + .04)
            if np.count_nonzero(region) >= max(6, minimum * region.size):
                return True
        return False

    return [([d for d in objects if supported(i, d)], gray)
            for i, (objects, gray) in enumerate(samples)]


def _distance(a, b):
    # Center distance in units of mean object width / height. A change of
    # class (e.g. car vs truck) must not break an otherwise stationary track.
    distance = 0
    for axis in (0, 1):
        x, y = a[axis], b[axis]
        w, v = a[axis+2]-x, b[axis+2]-y
        if max(w, v) > 2.5 * min(w, v):
            return float('inf')
        distance = max(distance, abs(2*(x-y)+w-v) / max(16, w+v))
    return distance


def _same_spot(a, b):
    # Partially hidden vehicles often shrink to one end of the original
    # box or become a different class. Overlap covers those missed matches.
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return (w > 0 and h > 0 and
            w*h >= .60 * min((c[2]-c[0])*(c[3]-c[1]) for c in (a, b)))


def _displaced(a, b):
    # Require both edges to advance along an axis. A detector box growing,
    # contracting or twitching a pixel is not evidence of translation.
    for axis in (0, 1):
        left = b[axis] - a[axis]
        right = b[axis+2] - a[axis+2]
        size = a[axis+2]-a[axis] + b[axis+2]-b[axis]
        if left*right > 0 and abs(left+right) >= max(6, .28*size):
            return True
    return False


class Parking:
    """A bounded, per-camera hint for ambiguous disappearances. RAM only."""
    def __init__(self):
        self.spots = []

    def known(self, box):
        return any(_same_spot(box, old) for old, _ in self.spots)

    def remember(self, box, now):
        self.spots = [(old,t) for old,t in self.spots if not _same_spot(box, old)][-23:]
        self.spots.append((box, now))


def _tracks(frames):
    tracks = []
    for i, boxes in enumerate(frames):
        # Match the nearest pairs first. A passing car must not displace a
        # better match to a parked one. Allow one missed detection.
        pairs = [(_distance(track[-1][1], box), t, k)
                 for t, track in enumerate(tracks) if i-track[-1][0] <= 2
                 for k, (box, _) in enumerate(boxes)]
        matched = set()
        for distance, t, k in sorted(pairs):
            if distance > 1.5:
                break
            if k not in matched and tracks[t][-1][0] < i:
                tracks[t].append((i, *boxes[k]))
                matched.add(k)
        for k, item in enumerate(boxes):
            if k not in matched:
                tracks.append([(i, *item)])
    return tracks


def moving_vehicles(samples, parking=None):
    """Return only vehicle detections supported by movement, per input frame.

    Inputs are chronological (detections, uint8 gray thumbnail) pairs. A
    lone picture cannot distinguish a parked car from one driving past.
    """
    result = [[] for _ in samples]
    indexes = [i for i, (_, gray) in enumerate(samples) if gray is not None]
    if len(indexes) < 2:
        return result
    if parking is None:
        parking = Parking()
    now = time.monotonic()
    parking.spots = [(box,t) for box,t in parking.spots if now-t <= 24*3600]
    frames, images, masks = [], [], []
    for index in indexes:
        detections, gray = samples[index]
        visible = np.ones(gray.shape, dtype=bool)
        boxes = []
        for d in sorted(detections, key=lambda item: -item.get('score', 0)):
            box = _box(d, gray.shape)
            if not box:
                continue
            if d['label'] == 'person':
                x, y, r, b = box
                visible[max(0, y-1):b+1, max(0, x-1):r+1] = False
            elif d['label'] in LABELS['vehicle']:
                # YOLOX suppresses duplicates per class, not across classes.
                if all(_distance(box, other) > .18 for other, _ in boxes):
                    boxes.append((box, d))
        frames.append(boxes)
        images.append(gray.astype(np.int16))
        masks.append(visible)

    @lru_cache(maxsize=66)  # At most 12 thumbnails, 66 distinct pairs.
    def difference(i, j):
        delta = images[i] - images[j]
        # Remove global exposure changes and ignore pedestrians in either
        # frame. Masked pixels still count in the box area denominator.
        diff = (np.abs(delta - np.median(delta)) >= 22) & masks[i] & masks[j]
        # Reject widespread camera shake or a light switch, but keep a
        # large vehicle passing through an otherwise quiet background.
        background = diff.copy()
        for box, _ in frames[i] + frames[j]:
            x, y, r, b = box
            background[y:b, x:r] = False
        if np.count_nonzero(background) > .18 * diff.size:
            diff.fill(False)
        return diff

    def changed(i, j, box, appearance=False):
        x, y, r, b = box
        diff = difference(min(i, j), max(i, j))
        region = diff[y:b, x:r]
        count = np.count_nonzero(region)
        if count < 8 or count < .14 * region.size:
            return False
        if appearance:
            # Without a second position, require a large, localized change
            # across the vehicle, not a sliver of motion on one side.
            if count < .32 * region.size or parking.known(box):
                return False
            # Looking past a temporary loss of detection prevents both a
            # false departure and a false arrival when an occlusion clears.
            direction = 1 if j > i else -1
            if any(_same_spot(box, old) for boxes in frames[j::direction] for old, _ in boxes):
                return False
            margin = max(3, min(r-x, b-y)//2)
            outer = diff[max(0, y-margin):b+margin, max(0, x-margin):r+margin]
            surround = (np.count_nonzero(outer)-count) / max(1, outer.size-region.size)
            if (count / region.size <= surround + .14 or
                    any((region.mean(axis=k) >= .15).mean() < .55 for k in (0, 1))):
                return False
        # Headlights can brighten a parked car and momentarily obscure it
        # from the detector. Reject the same local pattern at a new contrast.
        area = np.s_[max(0, y-2):b+2, max(0, x-2):r+2]
        visible = masks[i][area] & masks[j][area]
        left, right = images[i][area][visible], images[j][area][visible]
        left, right = left - left.mean(), right - right.mean()
        return left @ right <= .86 * np.sqrt((left @ left) * (right @ right))

    for track in _tracks(frames):
        if len(track) >= 3 and _distance(track[0][1], track[-1][1]) < .18:
            # A car crossing in front of a parked truck can inherit its
            # track while the truck is occluded. Do not let those stationary
            # endpoints win the class vote or become the caption subject.
            passing = [item for item in track if _distance(track[0][1], item[1]) >= .18]
            if passing:
                track = passing
        evidence = set()
        for k, (i, a, _) in enumerate(track):
            for j, b, _ in track[k+1:]:
                if i in evidence and j in evidence:
                    continue
                if (_displaced(a, b) and changed(i, j, a) and changed(i, j, b)
                        and not any(other != b and _same_spot(a, other) for other, _ in frames[j])
                        and not any(other != a and _same_spot(b, other) for other, _ in frames[i])):
                    evidence.update((i, j))
        # Check only the ends, never an intermittent detector miss in the
        # middle. A one-frame pass must differ from both neighbors if present.
        if not evidence:
            for (i, box, _), j in ((track[0], track[0][0]-1), (track[-1], track[-1][0]+1)):
                if 0 <= j < len(frames):
                    if changed(i, j, box, appearance=True):
                        evidence.add(i)
                    elif len(track) == 1:
                        evidence.clear()
                        break
            if len(track) == 1 and track[0][2].get('score', 0) < .55:
                continue
        if not evidence:
            if len(track) >= 3 and all(_distance(track[0][1], box) < .20 for _, box, _ in track):
                parking.remember(track[0][1], now)
            continue
        # Use the whole track to settle the class. At an arrival or departure
        # the first/last detection may be a poorly classified partial view.
        votes = Counter()
        for _, _, d in track:
            votes[d['label']] += d['score']
        winner = votes.most_common(1)[0][0]
        reliable = [(i, d) for i, _, d in track if d['label'] == winner]
        nearest = min(abs(i-j) for i, _ in reliable for j in evidence)
        for i, d in reliable:
            if any(abs(i-j) == nearest for j in evidence):
                if d.get('_paint') == 'red':
                    # A red claim needs a second, nearby view of this same
                    # vehicle. A visible non-red panel vetoes a transient flash.
                    adjacent = [other.get('_paint') for j, other in reliable
                                if 0 < abs(j-i) <= 2 and j in evidence]
                    if 'red' not in adjacent or 'lit' in adjacent:
                        d = dict(d, _paint='lit')
                result[indexes[i]].append(d)
    return result
