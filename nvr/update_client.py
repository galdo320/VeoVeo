"""Local-only update control shared by the web process and image bootstrap."""
from contextlib import closing
import json
import os
from pathlib import Path
import re
import shutil
import socket
import sqlite3
import sys
import tempfile
import threading
import time

CONTROL = Path(os.getenv('NVR_UPDATE_BUS', '/control')) / 'control.sock'
STORE = Path(os.getenv('NVR_UPDATES', '/updates'))
ROLES = ('web', 'recorder', 'storage', 'motion', 'discovery')
_action_lock = threading.Lock()
CHECK_INTERVAL = 6 * 3600
CHECK_RETRY = 15 * 60
SWITCH_HOLD = 24 * 3600


class UpdateError(Exception):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


def ready():
    """Signal completion of service setup to the supervising parent, once."""
    fd = os.environ.pop('NVR_READY_FD', None)
    if fd is not None:
        with os.fdopen(int(fd), 'wb') as out:
            out.write(b'R')


def rpc(request, path=CONTROL):
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as channel:
            channel.settimeout(2)
            channel.connect(str(path))
            channel.sendall(json.dumps(request).encode() + b'\n')
            with channel.makefile('rb') as stream:
                response = json.loads(stream.readline(4096))
        if not isinstance(response, dict):
            raise ValueError
    except (OSError, ValueError) as exc:
        raise UpdateError(503, 'The update service is unavailable.') from exc
    if response.get('rejected'):
        raise UpdateError(409, response['rejected'])
    return response


def _version(value):
    # Match the image's release format without importing its bootstrap code.
    if isinstance(value, str) and re.fullmatch(r'(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}', value):
        return tuple(map(int, value.split('.')))
    return ()


class UpdateNotices:
    """One web worker checks through the trusted updater, even with no tabs open."""
    def __init__(self):
        self.available = ''
        self.last = None
        self.due = 0
        self.checking = False
        self.wake = threading.Event()
        self.stopping = False
        self.thread = None

    def start(self, version):
        if self.thread and self.thread.is_alive():
            return
        self.stopping = False
        self.wake.clear()
        self.thread = threading.Thread(target=self.run, args=(version,), name='update-notices', daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping = True
        self.wake.set()
        if self.thread:
            self.thread.join(timeout=3)
        self.available = ''

    def accepted(self, action):
        # Called with _action_lock held. Discard a status read already in flight.
        self.available = ''
        self.checking = action in ('check', 'configure')
        self.last = None
        self.wake.set()

    def run(self, version):
        pause = 10  # Let the supervisor commit a successful service switch first.
        while True:
            self.wake.wait(pause)
            self.wake.clear()
            if self.stopping:
                return
            pause = self.poll(version)

    def poll(self, version):
        try:
            status = rpc({'action': 'status'})
            if not _action_lock.acquire(blocking=False):
                return 2
            try:
                if self.wake.is_set() or self.stopping:
                    return 2
                return self.observe(status, version)
            finally:
                _action_lock.release()
        except UpdateError:
            self.available = ''
            return 60

    def observe(self, status, version):
        phase, checked = status.get('phase'), status.get('checked', 0)
        if (not status.get('repo') or not status.get('fingerprint') or not _version(version)
                or status.get('current') != version or status.get('ready') is not True or type(checked) is not int
                or phase not in ('idle', 'current', 'available', 'updated', 'rolled_back', 'failed')):
            self.available = ''
            if phase == 'checking':
                return 2
            return 10 if status.get('ready') is False else 60

        now = time.monotonic()
        key = phase, checked, status.get('error')
        if key != self.last:
            # The updater timestamps successful checks only. Keep a monotonic
            # deadline so failures and a changed system clock cannot cause a loop.
            delay = max(0, min(CHECK_INTERVAL, checked + CHECK_INTERVAL - int(time.time()))) if checked else 0
            if phase in ('rolled_back', 'failed'):
                # Checking overwrites the updater's last result. Give the owner
                # a day to see a rollback or an installation failure.
                retry = phase == 'failed' and self.checking and status.get('error') == 'unavailable'
                delay = CHECK_RETRY if retry else SWITCH_HOLD
            elif phase == 'updated':
                delay = max(60, delay)
            self.last, self.due, self.checking = key, now + delay, False
        if now >= self.due:
            self.available = ''
            self.due = now + CHECK_RETRY
            if rpc({'action': 'check'}).get('phase') == 'checking':
                # Two consecutive network failures have identical status keys.
                # Count the next retry from completion of this check in either case.
                self.last = None
                self.checking = True
            return 2
        latest = status.get('latest')
        self.available = latest if phase == 'available' and _version(latest) > _version(version) else ''
        return min(60, self.due - now)


notices = UpdateNotices()


def snapshot():
    """Back up SQLite including its WAL and keep its camera key with it."""
    from . import common as C
    backups = Path(C.DATA_DIR) / 'update-backups'
    backups.mkdir(mode=0o700, exist_ok=True)
    temp = Path(tempfile.mkdtemp(dir=backups))
    try:
        until = time.monotonic() + 90

        def progress(*_):
            if time.monotonic() > until:
                raise TimeoutError('Snapshot took too long')
        with closing(sqlite3.connect(temp / 'veoveo.db')) as dest:
            C.db().backup(dest, pages=512, progress=progress)
            if dest.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
                raise sqlite3.DatabaseError('Snapshot check failed')
            if Path(C.KEY_PATH).is_file():
                shutil.copyfile(C.KEY_PATH, temp / 'secret.key')
                (temp / 'secret.key').chmod(0o600)
            elif dest.execute('SELECT 1 FROM cameras WHERE secret IS NOT NULL LIMIT 1').fetchone():
                raise OSError('Missing camera key')
        temp.rename(backups / ('auto-%019d' % time.time_ns()))
    except Exception:
        shutil.rmtree(temp, ignore_errors=True)
        raise
    copies = sorted(backups.glob('auto-' + '[0-9]' * 19))
    for old in copies[:-3]:
        if old.is_dir() and not old.is_symlink():
            shutil.rmtree(old, ignore_errors=True)


def action(data):
    name = data.get('action')
    expected = {'configure': {'repo', 'fingerprint'}, 'check': set(),
                'install': {'version'}, 'rollback': {'version'}}
    if (not isinstance(name, str) or name not in expected or set(data) != expected[name] | {'action'}
            or any(not isinstance(v, str) or not 0 < len(v) <= 160 for v in data.values())):
        raise UpdateError(400, 'Invalid update request.')
    if not _action_lock.acquire(blocking=False):
        raise UpdateError(409, 'An update request is in progress.')
    try:
        if name in ('install', 'rollback'):
            rpc({**data, 'validate_only': True})
            try:
                snapshot()
            except (OSError, sqlite3.Error) as exc:
                raise UpdateError(503, 'backup_failed') from exc
        result = rpc(data)
        notices.accepted(name)
        return result
    finally:
        _action_lock.release()


if __name__ == '__main__':
    try:
        status = rpc({'action': 'status'})
        if not status.get('current') or ('--all-ready' in sys.argv and not status.get('ready')):
            raise SystemExit(1)
    except UpdateError as exc:
        raise SystemExit(str(exc))
