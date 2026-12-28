"""Low-priority subprocess. Reuse only motion samples, never open an RTSP input."""
from collections import Counter, deque
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import signal
import sqlite3
import sys
import tempfile
import threading
import time

from . import ai, ai_assets, common as C, record_health, native
from .vehicle_motion import Parking, moving_vehicles, supported_people

MAX_FRAMES = 12
# Three overlapping windows per event, even for continuous motion.
MAX_SAMPLES = 32
MAX_JPEG = 512 * 1024
# A single caption on a low-power recorder may already take several minutes.
# Keep at most four queued JPEGs, and do not retain work through a long outage.
MAX_WAIT = 15 * 60


@dataclass
class Event:
    labels: set = field(default_factory=set)
    votes: Counter = field(default_factory=Counter)
    frames: list = field(default_factory=list)
    times: list = field(default_factory=list)
    best_ms: int = 0
    samples: list = field(default_factory=list)
    start_ms: int = 0
    best: bytes = b''
    subject: dict = field(default_factory=dict)
    parking: Parking = field(default_factory=Parking)
    seen: set = field(default_factory=set)
    stamp: int = 0
    updated: float = 0

    def sample(self, path, detector, templates, now):
        if len(self.seen) >= MAX_SAMPLES:
            return False
        try:
            if path.is_symlink() or not path.is_file():
                return False
            with path.open('rb') as f:
                # FFmpeg atomically replaces the snapshot on every frame.
                # Read timestamp and bytes from the same open file.
                info = os.fstat(f.fileno())
                # Different pictures can share a time on a coarse filesystem.
                # Reject older files here and repeated content below.
                if (info.st_mtime_ns < self.stamp or info.st_mtime_ns < self.start_ms * 1_000_000
                        or not 0 < info.st_size <= MAX_JPEG or not -1 <= now - info.st_mtime < 5):
                    return False
                self.stamp = info.st_mtime_ns
                image = f.read(MAX_JPEG + 1)
            # Distinct votes must stay distinct even after a window rolls.
            fingerprint = hash(image)
            if len(image) > MAX_JPEG or fingerprint in self.seen:
                return False
            objects, gray = detector.sample(image)
            detected = [v for v in objects if v['label'] in ai.SUPPORTED]
            if templates and any(v['label'] == 'person' for v in detected):
                self.votes.update({m['id'] for m in detector.recognize(image, templates)})
            if len(self.frames) == MAX_FRAMES:
                self.classify()
                # Keep continuity for a crossing at the window boundary.
                # Overlap never reruns YOLOX or votes twice for a face.
                del self.frames[:-2]
                del self.times[:-2]
                del self.samples[:-2]
            self.samples.append((detected, gray))
            self.frames.append(image)
            self.times.append(self.stamp // 1_000_000)
            self.seen.add(fingerprint)
            return True
        except (ValueError, OSError):
            return False

    def classify(self):
        """Use the same movement evidence for filters, alerts and caption selection."""
        def priority(d):
            person = d['label'] == 'person'
            score = d.get('score', 0)
            vehicle = d['label'] in ai.LABELS['vehicle']
            if (person or vehicle) and d.get('box'):
                # Prefer a complete view to a person or a bumper at the edge.
                x, y, w, h = d['box']
                if min(x, y, 1-x-w, 1-y-h) < .01:
                    score -= .20 if vehicle else .10
            return (person, d['label'] in ai.LABELS['animal'], score)

        rank = priority(self.subject) if self.subject else ()
        samples = supported_people(self.samples)
        motion = moving_vehicles(samples, self.parking)
        for i, (image, (objects, _), moving) in enumerate(zip(self.frames, samples, motion)):
            keep = [d for d in objects if d['label'] not in ai.LABELS['vehicle']] + moving
            if not keep:
                continue
            self.labels.update(d['label'] for d in keep)
            subject = max(keep, key=priority)
            score = priority(subject)
            # A winning frame can appear again in the next overlapping
            # window. A newly visible neutral panel on its track can veto
            # red without replacing the event's picture or its timestamp.
            if (image is self.best and self.subject.get('_paint') == 'red'
                    and subject.get('box') == self.subject.get('box')
                    and subject['label'] == self.subject['label']
                    and subject.get('_paint') != 'red'):
                self.subject = dict(self.subject, _paint='lit')
            if score > rank:
                rank, self.best, self.subject = score, image, subject
                self.best_ms = self.times[i] if i < len(self.times) else 0

    def store(self, key):
        self.classify()
        event_id, cam, start = key
        # More than one distinct frame is required. Never store an unknown face.
        matches = sorted(k for k, count in self.votes.items() if count >= 2 and 'person' in self.labels)
        flags = [int(not self.labels.isdisjoint(group)) for group in ai.LABELS.values()]
        added = C.db().execute(
            'INSERT OR IGNORE INTO event_ai(event_id,labels,matches,description,person,vehicle,animal) '
            "SELECT id,?,?,'',?,?,? FROM events WHERE id=? AND cam=? AND start_ms=?",
            (json.dumps(sorted(self.labels)),json.dumps(matches),*flags,event_id,cam,start)).rowcount
        if added and self.best_ms:
            from .event_video import offer_reference
            offer_reference(key, self.best, self.best_ms, self.subject.get('box'))
        return added

    @property
    def best_has_vehicle(self):
        return self.subject.get('label') in ai.LABELS['vehicle']

    @property
    def vehicle_paint(self):
        if self.best_has_vehicle:
            return self.subject['label'], self.subject.get('_paint', 'unknown')
        return None

    def caption_frames(self, detector):
        if not self.best or not self.subject.get('box'):
            return []
        try:
            image = detector.subject_image(self.best, self.subject['box'])
            return [image] if 0 < len(image) <= MAX_JPEG else []
        except ValueError:
            # Never fall back to an unrelated wide shot or lose event labels.
            return []


def reserve():
    """Memory available to this process, including any container cap."""
    if native.BUNDLED:
        return native.counters()[3]
    if sys.platform != 'linux':
        return float('inf')
    available = 0
    with open('/proc/meminfo') as f:
        for line in f:
            if line.startswith('MemAvailable:'):
                available = int(line.split()[1]) * 1024
                break
    for limit, used in [('memory.max','memory.current'),('memory/memory.limit_in_bytes','memory/memory.usage_in_bytes')]:
        try:
            root = Path('/sys/fs/cgroup')
            cap = int((root/limit).read_text())
            available = min(available, cap-int((root/used).read_text()))
        except (OSError,ValueError):
            continue
    return available


class Analysis:
    def __init__(self, detector, gemma_dir=None, executable=None, notify=None, model='gemma'):
        self.model = model
        self.detector, self.gemma_dir, self.executable = detector, gemma_dir, executable
        self.notify = notify or (lambda sample: None)
        self.pending = {}
        self.parking = {}
        self.jobs = deque(maxlen=4)
        self.interrupt = threading.Event()
        self.throttle = threading.Event()
        self.count = self.last_ms = 0
        self.caption_result = dict(caption_state='idle', caption_ms=0, caption_count=0,
                                   caption_last_ms=0, caption_reason='')
        self.caption_started = 0
        self.cancel_reason = self.pause_reason = self.wait_reason = ''
        self.next_caption = 0
        self.task = None
        self.cpu_previous = None
        self.cpu = 0

    def pressure(self, cameras):
        """Keep all inference stopped while any camera is struggling."""
        if native.BUNDLED:
            current, _, _, budget = native.counters()
        elif sys.platform == 'linux':
            with open('/proc/stat') as f:
                ticks = [int(v) for v in f.readline().split()[1:9]]
            current = (sum(ticks), ticks[3]+ticks[4])
        if native.BUNDLED or sys.platform == 'linux':
            prev, self.cpu_previous = self.cpu_previous, current
            if prev and current[0] > prev[0]:
                self.cpu = 1-(current[1]-prev[1])/(current[0]-prev[0])
        if (budget if native.BUNDLED else reserve()) < (1 << 30):
            return 'memory'
        for cam in cameras:
            if cam['recording']:
                sample = record_health.read(cam['id'])
                if not sample['valid']:
                    return 'recording'
                if C.now_ms() - sample['last_write_ms'] > 6000:
                    return 'write'
        return 'cpu' if self.cpu > .80 else ''

    def _active(self):
        return self.task is not None and self.task.is_alive()

    @property
    def caption_error(self):
        return not self._active() and self.caption_result['caption_state'] == 'error'

    def progress(self, state):
        active = self._active()
        sample = dict(status=state, analyzed=self.count, last_ms=self.last_ms,
                      caption_pending=len(self.jobs), **self.caption_result)
        if active:
            # Round only live updates. Keep the full elapsed time on completion.
            elapsed = max(0, int(time.monotonic() - self.caption_started)) * 1000
            if self.interrupt.is_set():
                phase, reason = 'cancelled', self.cancel_reason or 'other'
            elif self.throttle.is_set():
                phase, reason = 'paused', self.pause_reason
            else:
                phase, reason = 'running', ''
            sample.update(caption_state=phase, caption_reason=reason, caption_ms=elapsed)
        elif self.jobs:
            sample.update(caption_state='queued', caption_reason=self.pause_reason or self.wait_reason)
        return sample

    def save_caption(self, key, text):
        # This is a separate thread-local connection. Yield to recorder writes
        # and retry a busy database without running inference a second time.
        for attempt in range(4):
            if self.interrupt.is_set():
                return False
            try:
                db = C.db()
                db.execute('PRAGMA busy_timeout=250')
                return db.execute(
                    "UPDATE event_ai SET description=? WHERE event_id=? AND description='' AND EXISTS "
                    '(SELECT 1 FROM events WHERE id=? AND cam=? AND start_ms=?)',
                    (text[:500], key[0], *key)).rowcount == 1
            except sqlite3.OperationalError as exc:
                code = getattr(exc, 'sqlite_errorcode', 0) & 255
                if code not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) or attempt == 3:
                    raise
                self.interrupt.wait(.25 * (attempt + 1))

    def caption(self, key, frames, has_vehicle=False, vehicle=None):
        from . import ai_gemma
        started = time.monotonic()
        state, reason = 'cancelled', 'other'
        try:
            text = ai_gemma.describe(frames, self.gemma_dir, executable=self.executable,
                                     language=ai.effective_locale(), model=self.model, timeout=300, cancel=self.interrupt.is_set,
                                     pause=self.throttle.is_set, omit_vehicles=not has_vehicle, vehicle=vehicle)
            if text and self.save_caption(key, text):
                state, reason = 'completed', ''
        except sqlite3.Error:
            state, reason = 'error', 'storage'
        except Exception as exc:
            # A failed description cannot invalidate a detector result.
            state = 'error'
            if isinstance(exc, ai_gemma.GemmaError) and exc.code in ('timeout','inference','output'):
                reason = exc.code
        finally:
            if state != 'completed' and self.interrupt.is_set():
                state, reason = 'cancelled', self.cancel_reason or 'other'
            elapsed = round((time.monotonic() - started) * 1000)
            previous = self.caption_result
            # Publish one immutable snapshot. A following job can start immediately.
            self.caption_result = dict(
                caption_state=state, caption_reason=reason, caption_ms=elapsed,
                caption_count=previous['caption_count'] + int(state == 'completed'),
                caption_last_ms=elapsed if state == 'completed' else previous['caption_last_ms'])
            C.close_db()

    def enqueue(self, now, key, frames, has_vehicle, vehicle=None):
        job = (now, key, frames, has_vehicle, vehicle)
        if len(self.jobs) == self.jobs.maxlen:
            # At capacity, a busy camera can refresh its own slot without
            # pushing a quieter camera out or jumping in front of it.
            cameras = [item[1][1] for item in self.jobs]
            if key[1] in cameras:
                self.jobs[cameras.index(key[1])] = job
                return
            for index, cam in enumerate(cameras):
                if cam in cameras[index + 1:]:
                    del self.jobs[index]
                    break
        self.jobs.append(job)

    def dispatch(self, now):
        # Refreshed slots can be newer than the slots behind them.
        for i in reversed(range(len(self.jobs))):
            if now - self.jobs[i][0] <= MAX_WAIT:
                continue
            del self.jobs[i]
            if not self.jobs and not self._active():
                self.caption_result = dict(self.caption_result, caption_state='cancelled',
                                           caption_reason='timeout', caption_ms=0)
        if self._active() or self.throttle.is_set():
            return
        self.interrupt.clear()
        self.cancel_reason = self.wait_reason = ''
        if not self.jobs or now < self.next_caption:
            return
        from .ai_gemma import MIN_GIB
        if reserve() < (MIN_GIB[self.model] << 30):
            self.wait_reason = 'memory'
            return
        # Never spend a model run on a deleted event or a reused event ID.
        _, *job = self.jobs.popleft()
        if not C.db().execute(
                "SELECT 1 FROM events e JOIN event_ai a ON a.event_id=e.id WHERE "
                "e.id=? AND e.cam=? AND e.start_ms=? AND a.description=''", job[0]).fetchone():
            return
        self.task = threading.Thread(target=self.caption,args=job,daemon=True)
        self.next_caption = now + 15
        self.caption_started = time.monotonic()
        self.task.start()

    def step(self, now):
        cameras = C.db().execute('SELECT id,recording,motion_enabled FROM cameras WHERE enabled=1').fetchall()
        reason = self.pause_reason = self.pressure(cameras)
        if reason == 'memory':
            self.next_caption = now + 30
            if not self.interrupt.is_set():
                self.cancel_reason = reason
            self.interrupt.set()
            if self.jobs and not self._active():
                self.caption_result = dict(self.caption_result, caption_state='cancelled',
                                           caption_reason=reason, caption_ms=0)
            self.jobs.clear()
            self.pending.clear()
            return 'paused'
        if reason:
            # Invalid health can mean a transient camera disconnect. Do no
            # work until recovery, but preserve the suspended caption and queue.
            self.throttle.set()
            for key, ev in list(self.pending.items()):
                if now - ev.updated > MAX_WAIT:
                    del self.pending[key]
            self.dispatch(now)
            return 'paused'
        self.throttle.clear()
        observed = set()
        enabled = {cam['id'] for cam in cameras if cam['motion_enabled']}
        self.parking = {cid:p for cid,p in self.parking.items() if cid in enabled}
        for cam in cameras:
            cid = cam['id']
            if not cam['motion_enabled'] or not C.SAFE_ID.fullmatch(cid):
                continue
            folder = Path(C.LIVE_DIR) / 'live' / cid
            try:
                start = int((folder / 'ai-motion').read_text('ascii'))
            except (OSError,ValueError):
                continue
            if start < self.since or start > now*1000 + 1000:
                continue
            key = (cid, start)
            if key not in self.pending and len(self.pending) >= 16:
                continue
            observed.add(key)
            if key not in self.pending:
                self.pending[key] = Event(start_ms=start, parking=self.parking.setdefault(cid, Parking()))
            ev = self.pending[key]
            ev.updated = now
            if ev.sample(folder / 'snapshot.jpg', self.detector, self.templates, now):
                self.count += 1
                self.last_ms = C.now_ms()
        for (cid,start),ev in list(self.pending.items()):
            if (cid,start) in observed:
                continue
            row = C.db().execute('SELECT id FROM events WHERE cam=? AND start_ms=?',(cid,start)).fetchone()
            if not row and now-ev.updated < 5:
                continue
            del self.pending[(cid,start)]
            if not row or not ev.frames:
                continue
            key = (row[0],cid,start)
            if ev.store(key) and self.gemma_dir and ev.labels:
                frames = ev.caption_frames(self.detector)
                if frames:
                    self.enqueue(now, key, frames, ev.best_has_vehicle, ev.vehicle_paint)
        self.dispatch(now)
        return 'error' if self.caption_error else 'running' if self.count else 'waiting'

    def run(self, stop):
        self.since = C.now_ms()
        self.templates = ({k:v['vector'] for k,v in ai.people().items()}
                          if ai.settings()['faces'] else {})
        try:
            last = None
            while not stop.is_set():
                state = self.step(time.time())
                sample = self.progress(state)
                if sample != last:
                    self.notify(sample)
                    last = sample
                stop.wait(.45)
        finally:
            self.interrupt.set()
            if self.task:
                self.task.join(timeout=2)
            C.close_db()


def main():
    from .ai_vision import Vision
    os.nice(15)
    if hasattr(os, 'sched_getaffinity'):
        # Bound the CLI and numerical libraries together to one allowed core.
        os.sched_setaffinity(0, {max(os.sched_getaffinity(0))})
    enrolling = sys.argv[1] == 'enroll'
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    cfg = ai.settings()
    if reserve() < (1 << 30):
        if enrolling:
            raise ValueError('unavailable')
        print(json.dumps(dict(status='paused', analyzed=0, last_ms=0)), flush=True)
        while reserve() < (1 << 30):
            if stop.wait(5):
                return
    with tempfile.TemporaryDirectory(prefix='veo-analysis-') as work:
        def prepare(part):
            try:
                return ai_assets.prepare(part, work)
            except (ValueError, OSError):
                if not enrolling:
                    print(json.dumps(dict(status='error',analyzed=0,last_ms=0,invalid=part)),flush=True)
                raise
        prepare('vision')
        vision = Vision(ai_assets.root(), faces=cfg['faces'], paint=cfg['gemma'])
        if enrolling:
            try:
                result = vision.enroll(sys.stdin.buffer.read(640 * 1024 + 1))
            except ValueError as exc:
                result = str(exc)
            print(json.dumps(result))
            return
        if not cfg['enabled']:
            return
        model = ai.selected_model()
        binary = prepare(model) if cfg['gemma'] else None
        worker = Analysis(vision, ai_assets.root() if binary else None, binary, model=model,
                          notify=lambda s: print(json.dumps(s),flush=True))
        worker.run(stop)


if __name__ == '__main__':
    main()
