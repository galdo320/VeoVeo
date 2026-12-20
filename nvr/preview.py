"""Shared on-demand camera profiles owned by the web service.

The two permanent feeds already have producers (recorder and motion). Only
additional profiles enter this pool. Each has one copy-only RTSP reader,
irrespective of browser count. An expired viewer cannot hold a session open.
"""
import atexit
import json
import re
import secrets
import subprocess
import threading
import time

from . import common as C, record_health
from .onboarding import SetupError
from .record import clear_playlist, end_process, fresh_playlist, hls_output

QUALITY = re.compile(r'p(?:[0-9]|1[0-5])')
LEASE = 18  # Renewed by the visible tab every six seconds.
MAX_WORKERS = 12
MAX_PER_CAMERA = 2
LIVE_RESERVE = 64 * 1024**2
_lock = threading.Lock()
_workers = {}


def _source(cid, quality):
    row = C.db().execute(
        "SELECT c.secret, s.v FROM cameras c LEFT JOIN settings s ON s.k='stream_meta_'||c.id "
        "WHERE c.id=? AND c.enabled=1", (cid,)).fetchone()
    if not row:
        raise SetupError('missing_camera')
    if not row['secret']:
        raise SetupError('invalid_selection')
    catalog = json.loads(row['v'] or '{}') or {}
    streams = json.loads(C.decrypt(row['secret']))
    url = streams.get('extra', {}).get(quality)
    profile = next((p for p in catalog.get('profiles', []) if p['id'] == quality), None)
    if not profile or not url or url in (streams['main'], streams.get('sub')):
        raise SetupError('invalid_selection')
    return url, profile.get('video_codec')


class _Relay(threading.Thread):
    def __init__(self, cid, quality, url, codec):
        super().__init__(daemon=True, name='preview-' + cid + '-' + quality)
        self.key = cid, quality
        self.url = url
        self.codec = codec
        self.state = 'connecting'
        self.viewers = {}
        self.stop_flag = threading.Event()

    def active(self):
        with _lock:
            now = time.monotonic()
            self.viewers = {key: exp for key, exp in self.viewers.items() if exp > now}
            if not self.viewers:
                self.stop_flag.set()
            return not self.stop_flag.is_set()

    def pause(self, seconds):
        end = time.monotonic() + seconds
        while self.active() and time.monotonic() < end:
            self.stop_flag.wait(.25)

    def may_read(self):
        # A previous writer's playlist may still look fresh during a restart.
        cid = self.key[0]
        return (fresh_playlist(cid) and not record_health.reserving_input(cid)
                and C.disk_usage(C.LIVE_DIR)[1] >= LIVE_RESERVE)

    def run(self):
        try:
            failures = 0
            while self.active():
                # A configuration change or removal may race the first lease.
                try:
                    if _source(*self.key)[0] != self.url:
                        break
                except (SetupError, ValueError):
                    break
                # Never compete for camera slots during recorder startup or recovery.
                if not self.may_read():
                    self.state = 'waiting'
                    self.pause(1)
                    continue
                proc = None
                try:
                    self.state = 'reconnecting' if failures else 'connecting'
                    clear_playlist(*self.key)
                    cmd = [C.FFMPEG, '-hide_banner', '-loglevel', 'error'] + C.input_args(self.url)
                    cmd += ['-map', '0:v:0', '-an', '-c:v', 'copy']
                    if self.codec in ('hevc', 'h265'):
                        cmd += ['-tag:v', 'hvc1']
                    proc = C.spawn(cmd + hls_output(*self.key), stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL)
                    since = time.monotonic()
                    while self.active() and proc.poll() is None:
                        if not self.may_read():
                            break
                        if fresh_playlist(*self.key):
                            self.state = 'online'
                            if time.monotonic() - since > 30:
                                failures = 0
                        elif self.state == 'online' or time.monotonic() - since > 14:
                            break
                        self.stop_flag.wait(.2)
                except (OSError, ValueError, subprocess.SubprocessError):
                    pass  # The command and camera URL must stay out of logs.
                finally:
                    self.state = 'reconnecting'
                    end_process(proc)
                if self.active():
                    if failures == 0:
                        C.log(self.key[0], 'Live stream interrupted', self.key[1], 'warn')
                    failures = min(5, failures + 1)
                    self.pause(2 ** (failures - 1))
        finally:
            self.stop_flag.set()
            try:
                clear_playlist(*self.key)
            except OSError:
                pass
            with _lock:
                if _workers.get(self.key) is self:
                    _workers.pop(self.key)
            C.close_db()


def request(cid, quality, session, release=False, viewer=''):
    """One lease per (authenticated session, tab, camera, profile)."""
    if (not isinstance(quality, str) or not QUALITY.fullmatch(quality) or
            not C.SAFE_ID.fullmatch(cid) or not isinstance(viewer, str) or len(viewer) > 64):
        raise SetupError('invalid_selection')
    key = (cid, quality)
    with _lock:
        if 'preview_id' not in session:
            session['preview_id'] = secrets.token_hex(12)
        owner = (session['preview_id'], viewer)
        job = _workers.get(key)
        if release:
            if job:
                job.viewers.pop(owner, None)
            return dict(ok=True, ready=False, state='released')
    url, codec = _source(*key)
    with _lock:
        job = _workers.get(key)
        if job and (job.stop_flag.is_set() or job.url != url):
            job.stop_flag.set()
            return dict(ok=True, ready=False, state='reconnecting')
        if not job:
            if len(_workers) >= MAX_WORKERS or sum(k[0] == cid for k in _workers) >= MAX_PER_CAMERA:
                return dict(ok=True, ready=False, state='busy')
            job = _workers[key] = _Relay(cid, quality, url, codec)
        if owner not in job.viewers and len(job.viewers) >= 256:
            return dict(ok=True, ready=False, state='busy')
        job.viewers[owner] = time.monotonic() + LEASE
        if job.ident is None:
            try:
                job.start()
            except RuntimeError:
                _workers.pop(key)
                raise SetupError('busy') from None
        return dict(ok=True, ready=job.state == 'online', state=job.state)


def allowed(cid, quality):
    """Stale files left by a killed process are never served."""
    with _lock:
        job = _workers.get((cid, quality))
        return bool(job and not job.stop_flag.is_set() and job.state == 'online')


def status(cid):
    with _lock:
        return {q: job.state == 'online' for (cam, q), job in _workers.items()
                if cid == cam and not job.stop_flag.is_set()}


def stop_camera(cid):
    with _lock:
        for (cam, _), job in _workers.items():
            if cam == cid:
                job.stop_flag.set()


@atexit.register
def shutdown():
    with _lock:
        jobs = list(_workers.values())
        for job in jobs:
            job.stop_flag.set()
    deadline = time.monotonic() + 5
    for job in jobs:
        job.join(timeout=max(0, deadline - time.monotonic()))
