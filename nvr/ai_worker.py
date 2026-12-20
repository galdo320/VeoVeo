"""Low-priority subprocess. Reuse only motion samples, never open an RTSP input."""
from collections import Counter, deque
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import signal
import sys
import tempfile
import threading
import time

from . import ai, ai_assets, common as C, record_health

MAX_FRAMES = 12
MAX_JPEG = 512 * 1024


@dataclass
class Event:
    labels: set = field(default_factory=set)
    votes: Counter = field(default_factory=Counter)
    frames: list = field(default_factory=list)
    best: bytes = b''
    rank: tuple = ()
    stamp: int = 0
    updated: float = 0

    def sample(self, path, detector, templates, now):
        if len(self.frames) >= MAX_FRAMES:
            return False
        try:
            info = path.lstat()
            if (path.is_symlink() or not path.is_file() or info.st_mtime_ns == self.stamp
                    or not 0 < info.st_size <= MAX_JPEG or not -1 <= now - info.st_mtime < 5):
                return False
            self.stamp = info.st_mtime_ns
            with path.open('rb') as f:
                image = f.read(MAX_JPEG + 1)
            if len(image) > MAX_JPEG or image in self.frames:
                return False
            detected = [v for v in detector.detect(image) if v['label'] in ai.SUPPORTED]
            labels = {v['label'] for v in detected}
            # One representative frame keeps the visual encoder affordable on
            # low-power machines. Prefer scenes with people over parked cars.
            rank = ('person' in labels, len(labels), max((v.get('score',0) for v in detected), default=0))
            if rank > self.rank:
                self.rank, self.best = rank, image
            self.labels.update(labels)
            if templates and 'person' in labels:
                self.votes.update({m['id'] for m in detector.recognize(image, templates)})
            self.frames.append(image)
            return True
        except (ValueError, OSError):
            return False

    def store(self, key):
        event_id, cam, start = key
        # More than one distinct frame is required. Never store an unknown face.
        matches = sorted(k for k, count in self.votes.items() if count >= 2)
        flags = [int(not self.labels.isdisjoint(group)) for group in ai.LABELS.values()]
        return C.db().execute(
            'INSERT OR IGNORE INTO event_ai(event_id,labels,matches,description,person,vehicle,animal) '
            "SELECT id,?,?,'',?,?,? FROM events WHERE id=? AND cam=? AND start_ms=?",
            (json.dumps(sorted(self.labels)),json.dumps(matches),*flags,event_id,cam,start)).rowcount

    def keyframes(self):
        return [self.best] if self.best else []


def reserve():
    """Memory available to this process, including any container cap."""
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
    def __init__(self, detector, gemma_dir=None, executable=None, notify=None):
        self.detector, self.gemma_dir, self.executable = detector, gemma_dir, executable
        self.notify = notify or (lambda sample: None)
        self.pending = {}
        self.jobs = deque(maxlen=4)
        self.interrupt = threading.Event()
        self.throttle = threading.Event()
        self.count = self.last_ms = 0
        self.caption_error = False
        self.next_caption = 0
        self.task = None
        self.cpu_previous = None
        self.cpu = 0

    def pressure(self, cameras):
        if sys.platform == 'linux':
            with open('/proc/stat') as f:
                ticks = [int(v) for v in f.readline().split()[1:9]]
            current = (sum(ticks), ticks[3]+ticks[4])
            prev, self.cpu_previous = self.cpu_previous, current
            if prev and current[0] > prev[0]:
                self.cpu = 1-(current[1]-prev[1])/(current[0]-prev[0])
        if reserve() < (1 << 30):
            return True
        for cam in cameras:
            if cam['recording']:
                sample = record_health.read(cam['id'])
                if not sample['valid'] or C.now_ms()-sample['last_write_ms'] > 6000:
                    return True
        return False

    def caption(self, key, frames):
        from . import ai_gemma
        try:
            text = ai_gemma.describe(frames, self.gemma_dir, executable=self.executable,
                                     language='es', timeout=300, cancel=self.interrupt.is_set,
                                     pause=self.throttle.is_set)
            if not self.interrupt.is_set() and text:
                C.db().execute('UPDATE event_ai SET description=? WHERE event_id=? AND EXISTS '
                               '(SELECT 1 FROM events WHERE id=? AND cam=? AND start_ms=?)',
                               (text[:500],key[0],*key))
                self.caption_error = False
        except Exception:
            # A failed description cannot invalidate a detector result.
            self.caption_error = not self.interrupt.is_set()
        finally:
            C.close_db()

    def dispatch(self, now):
        if self.task and self.task.is_alive():
            return
        if self.interrupt.is_set():
            self.interrupt.clear()
        while self.jobs and now-self.jobs[0][0] > 120:
            self.jobs.popleft()
        if not self.jobs or now < self.next_caption or reserve() < (6 << 30):
            return
        _, key, frames = self.jobs.popleft()
        self.task = threading.Thread(target=self.caption,args=(key,frames),daemon=True)
        self.next_caption = now + 15
        self.task.start()

    def step(self, now):
        cameras = C.db().execute('SELECT id,recording,motion_enabled FROM cameras WHERE enabled=1').fetchall()
        if self.pressure(cameras):
            self.next_caption = now + 30
            self.interrupt.set()
            self.jobs.clear()
            self.pending.clear()
            return 'paused'
        if self.cpu > .80:
            self.throttle.set()
            return 'paused'
        self.throttle.clear()
        observed = set()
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
            ev = self.pending.setdefault(key, Event())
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
                self.jobs.append((now,key,ev.keyframes()))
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
                sample = dict(status=state, analyzed=self.count, last_ms=self.last_ms)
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
        vision = Vision(ai_assets.root(), faces=cfg['faces'])
        if enrolling:
            try:
                result = vision.enroll(sys.stdin.buffer.read(640 * 1024 + 1))
            except ValueError as exc:
                result = str(exc)
            print(json.dumps(result))
            return
        if not cfg['enabled']:
            return
        binary = prepare('gemma') if cfg['gemma'] else None
        worker = Analysis(vision, ai_assets.root() if binary else None, binary,
                          notify=lambda s: print(json.dumps(s),flush=True))
        worker.run(stop)


if __name__ == '__main__':
    main()
