"""Local DSM service smoke test. Run as an unprivileged user with Python and numpy.

Only the web listener is redirected, in a temporary copy, to a loopback port.
No camera requests, network discovery or release downloads are performed.
"""
from contextlib import closing
from hashlib import pbkdf2_hmac
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from nvr import update_client


def run(folder):
    for name in ('config', 'recordings', 'live', 'control', 'updates', 'discovery',
                 'private', 'private/setup', 'enrollment'):
        (folder / name).mkdir(mode=0o700)
    shutil.copytree(ROOT / 'nvr', folder / 'nvr', ignore=shutil.ignore_patterns('__pycache__'))
    (folder / 'web').symlink_to(ROOT / 'web', target_is_directory=True)
    api = folder / 'nvr/api.py'
    code = api.read_text()
    bind = ("host = '127.0.0.1' if native.BUNDLED else '0.0.0.0'\n"
            "    srv = (_LoopbackServer if native.BUNDLED else ThreadingHTTPServer)((host, C.PORT), Handler)")
    if code.count(bind) != 1:
        raise RuntimeError('Review listener binding before running the local test')
    api.write_text(code.replace(bind, bind.replace('0.0.0.0', '127.0.0.1')))
    with socket.socket() as reserve:
        reserve.bind(('127.0.0.1', 0))
        port = reserve.getsockname()[1]

    account = folder / 'enrollment/admin'
    recovery = folder / 'private/setup/VeoVeo-Recovery.txt'
    password, salt = secrets.token_urlsafe(24), secrets.token_bytes(16)
    proof = pbkdf2_hmac('sha256', password.encode(), salt, 600000, 32)
    account.write_text(f'Owner\n{salt.hex()}\n{proof.hex()}\n')
    account.chmod(0o600)
    control = folder / 'control/control.sock'
    state = folder / 'updates/state.json'
    env = dict(PATH=os.environ['PATH'], HOME=str(folder), TMPDIR=str(folder),
               NVR_DATA=str(folder / 'config'), NVR_ROOTS=str(folder / 'recordings'),
               NVR_LIVE=str(folder / 'live'), NVR_UPDATES=str(folder / 'updates'),
               NVR_UPDATE_BUS=str(control.parent), NVR_DISCOVERY_DIR=str(folder / 'discovery'),
               NVR_PORT=str(port), PYTHONUNBUFFERED='1', OPENBLAS_NUM_THREADS='1')
    running = {}

    def start(role):
        args = ['nvr.supervisor', role]
        options = {}
        if role == 'updater':
            args = ['nvr.updater']
            options.update(VEO_CHANNEL='preview', VEO_PUBLISHER='example/test',
                           VEO_KEY_SHA256='1' * 64)
        if role == 'web':
            options.update(VEO_DSM_ACCOUNT=str(account), VEO_SETUP_DIR=str(recovery.parent))
        running[role] = subprocess.Popen([sys.executable, '-B', '-m', *args], cwd=folder,
                                         env={**env, **options}, stdin=subprocess.DEVNULL,
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def stop():
        for p in running.values():
            if p.poll() is None:
                p.terminate()
        for p in running.values():
            try:
                p.wait(timeout=12)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
        running.clear()

    def http(path='/', startup=False, login=False):
        headers = {'X-VeoVeo-Startup': '1'} if startup else {}
        data = None
        if login:
            data = json.dumps(dict(user='Owner', password=password))
            headers['Content-Type'] = 'application/json'
        with closing(HTTPConnection('127.0.0.1', port, timeout=3)) as conn:
            conn.request('POST' if login else 'GET', path, data, headers)
            reply = conn.getresponse()
            body = reply.read()
            if path == '/' and reply.status == 200:
                assert b'<title>VeoVeo</title>' in body
            if login:
                assert json.loads(body).get('ok') is True
            return reply.status

    def ready():
        return update_client.rpc({'action': 'status'}, control).get('ready') is True

    def wait_for(label, check):
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            for role, p in running.items():
                if p.poll() is not None:
                    raise RuntimeError(f'{role} exited during {label}')
            try:
                if check():
                    return
            except (OSError, update_client.UpdateError):
                pass
            time.sleep(.2)
        raise RuntimeError(f'Timeout during {label}')

    try:
        start('web')
        wait_for('web enrollment', lambda: http() == 200)
        assert not account.exists() and recovery.stat().st_size == 44
        assert not (recovery.parent / 'VeoVeo-Setup.txt').exists()
        assert http(startup=True) == 503
        initial = recovery.read_bytes()
        start('updater')
        wait_for('coordinator initialization', lambda: state.is_file() and not ready())
        assert http(startup=True) == 503
        print('PASS web accessible without a setup code, DSM probe rejects missing services')
        for attempt in ('initial start', 'restart'):
            if attempt == 'restart':
                stop()
                start('updater')
                start('web')
            for role in ('recorder', 'storage', 'motion', 'discovery'):
                start(role)
            wait_for(attempt, ready)
            assert http(startup=True) == 200 and http('/api/login', login=True) == 200
            assert recovery.read_bytes() == initial and not account.exists()
            assert (folder / 'live/cache').is_dir()
            assert json.loads(state.read_text())['repo'] == 'example/test'
            for path in [control, folder / 'updates/health.sock', folder / 'discovery/discovery.sock']:
                assert path.is_socket()
                # Connecting without a discovery command does not perform LAN discovery.
                with socket.socket(socket.AF_UNIX) as sock:
                    sock.settimeout(2)
                    sock.connect(str(path))
            with closing(sqlite3.connect(folder / 'config/veoveo.db')) as db:
                assert db.execute('SELECT COUNT(*) FROM users').fetchone() == (1,)
                assert db.execute('SELECT COUNT(*) FROM cameras').fetchone() == (0,)
            print(f'PASS {attempt}: updater, five live workers, three sockets, sign-in and recovery continuity')
    finally:
        stop()


if __name__ == '__main__':
    if not __debug__ or os.geteuid() == 0:
        raise SystemExit('Run without optimization as an unprivileged user.')
    with tempfile.TemporaryDirectory(dir='/tmp', prefix='vv-') as root:
        run(Path(root))
