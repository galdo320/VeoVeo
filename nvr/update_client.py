"""Local-only update control shared by the web process and image bootstrap."""
from contextlib import closing
import json
import os
from pathlib import Path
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
        return rpc(data)
    finally:
        _action_lock.release()


if __name__ == '__main__':
    try:
        status = rpc({'action': 'status'})
        if not status.get('current') or ('--all-ready' in sys.argv and not status.get('ready')):
            raise SystemExit(1)
    except UpdateError as exc:
        raise SystemExit(str(exc))
