"""Exercise five supervised services and a real signed switch on loopback.

Run separately with python3 -B -m testlab.update_lab. Add --fail-worker to
exercise automatic fallback after the real timeout. No cameras, external
network, Docker daemon, permanent signing key or existing configuration needed.
"""
import argparse
from contextlib import ExitStack, closing
import http.client
from http.cookiejar import CookieJar
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time
from unittest.mock import patch
import urllib.error
import urllib.request

from nvr import release_feed as feed
from tools import build_github_release as publisher


REPO = 'VeoVeo-Lab/recorder'


def fixture(work, fail_worker):
    """Build the same code at the next patch version with a synthetic UI marker."""
    base = work / 'image'
    for name in ('web', 'nvr'):
        shutil.copytree(publisher.ROOT / name, base / name,
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '.DS_Store'))
    api = base / 'nvr/api.py'
    source = api.read_text()
    binding = ("host = '127.0.0.1' if native.BUNDLED else '0.0.0.0'\n"
               "    srv = (_LoopbackServer if native.BUNDLED else ThreadingHTTPServer)((host, C.PORT), Handler)")
    if source.count(binding) != 1:
        raise RuntimeError('Review the web server binding before running this lab.')
    local = source.replace('0.0.0.0', '127.0.0.1')
    current = feed.api_version(local)
    major, minor, revision = current.split('.')
    next_version = f'{major}.{minor}.{int(revision) + 1}'
    api.write_text(local.replace(f"VERSION = '{current}'", f"VERSION = '{next_version}'"))
    index = base / 'web/index.html'
    initial = index.read_bytes()
    index.write_bytes(initial + b'\n<!-- signed-update-lab -->')
    storage = base / 'nvr/storage.py'
    healthy_storage = storage.read_text()
    if fail_worker:
        assert healthy_storage.count('update_client.ready()') == 1
        storage.write_text(healthy_storage.replace('update_client.ready()', 'pass'))
    private = work / 'temporary-key.pem'
    subprocess.run(['openssl', 'genrsa', '-out', str(private), '2048'], check=True, capture_output=True)
    out = work / 'assets'
    version, pin = publisher.build(private, out, root=base)
    assert version == next_version
    api.write_text(local)
    index.write_bytes(initial)
    storage.write_text(healthy_storage)

    def fetch(url, limit, *, metadata=False):
        if metadata:
            preview = feed.channel() == 'preview'
            endpoint = '?per_page=30' if preview else '/latest'
            assert url == f'https://api.github.com/repos/{REPO}/releases{endpoint}'
            item = {'tag_name': 'v' + version, 'prerelease': preview, 'draft': False,
                    'assets': [{'name': name, 'state': 'uploaded'} for name in feed.asset_names(version)]}
            return json.dumps([item] if preview else item).encode()
        downloads = {f'https://github.com/{REPO}/releases/download/v{version}/{name}': out / name
                     for name in feed.asset_names(version)}
        data = downloads[url].read_bytes()
        assert len(data) <= limit
        return data

    return base, current, version, pin, fetch


def eventually(probe, timeout=45):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        try:
            result = probe()
            if result:
                return result
        except urllib.error.HTTPError as exc:
            exc.close()
            if exc.code != 503:
                raise
        except (ConnectionError, TimeoutError, urllib.error.URLError, http.client.IncompleteRead):
            pass
        time.sleep(0.25)
    raise AssertionError('Timed out waiting for ' + probe.__name__)


def run(work, stack, fail_worker):
    base, current, version, pin, fetch = fixture(work, fail_worker)
    with socket.socket() as port:
        port.bind(('127.0.0.1', 0))
        number = port.getsockname()[1]
    config = {k: v for k, v in os.environ.items() if not k.startswith('NVR_')}
    for key in ('DATA', 'LIVE', 'ROOTS', 'UPDATES', 'UPDATE_BUS', 'DISCOVERY_DIR'):
        d = work / key.lower()
        d.mkdir()
        config['NVR_' + key] = str(d)
    if feed.channel() == 'preview':
        config.update(VEO_PUBLISHER=REPO, VEO_KEY_SHA256=pin)
    config.update(NVR_PORT=str(number), NVR_PASSWORD=secrets.token_urlsafe(24))
    config.pop('PYTHONPATH', None)
    stack.enter_context(patch.dict(os.environ, config, clear=True))

    # The application reads these paths when first imported.
    from nvr import common as C, updater, update_client
    if (Path(C.DB_PATH).parent != work / 'data' or update_client.STORE != work / 'updates'
            or update_client.CONTROL.parent != work / 'update_bus'):
        raise RuntimeError('Run the lab in a clean Python process.')
    db = C.init_db()
    stack.callback(db.close)
    C.set_setting('retention_mode', 'never')
    C.set_setting('retention_days', 47)
    for i in range(4):
        db.execute('INSERT INTO cameras(id,name,host,enabled,secret,added_ms) VALUES(?,?,?,0,?,?)',
                   (f'cam{i}', f'Test camera {i}', f'192.0.2.{i + 1}', C.encrypt('synthetic'), C.now_ms()))
    marker = work / 'roots' / 'sample.mp4'
    marker.write_bytes(b'recording fixture')
    stack.enter_context(patch.object(feed, '_fetch', side_effect=fetch))
    Thread(target=updater.serve, daemon=True).start()
    eventually(lambda: update_client.CONTROL.is_socket() and (work / 'updates/health.sock').is_socket())

    workers = []

    def shutdown():
        for worker in workers:
            worker.terminate()
        for worker in workers:
            worker.wait(timeout=15)

    stack.callback(shutdown)
    for role in update_client.ROLES:
        workers.append(subprocess.Popen([sys.executable, '-B', '-m', 'nvr.supervisor', role],
                                        cwd=base, stdout=subprocess.DEVNULL))

    site = f'http://127.0.0.1:{number}'
    browser = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(CookieJar()))

    def api(path, data=None):
        request = urllib.request.Request(site + '/api/' + path,
            None if data is None else json.dumps(data).encode(),
            headers={'Content-Type': 'application/json', 'Sec-Fetch-Site': 'same-origin'})
        with browser.open(request, timeout=4) as response:
            return json.load(response)

    def wait_for(phase):
        def in_phase():
            status = api('updates')
            if status['phase'] == 'failed' and phase != 'failed':
                raise AssertionError(f"Update failed with {status.get('error')}")
            return status if status['phase'] == phase and status['ready'] else None
        return eventually(in_phase, timeout=100)

    def verify(expected):
        assert all(worker.poll() is None for worker in workers)
        state = api('state')
        assert state['version'] == expected and state['settings']['retention_days'] == 47
        assert {c['name'] for c in state['cameras']} == {f'Test camera {i}' for i in range(4)}
        with browser.open(site + '/', timeout=4) as response:
            assert (b'signed-update-lab' in response.read()) == (expected == version)
        assert marker.read_bytes() == b'recording fixture'
        assert api('me')['user'] == 'admin'

    eventually(lambda: api('login', {'password': config['NVR_PASSWORD']})['ok'])
    verify(current)
    if feed.channel() == 'preview':
        status = api('updates')
        assert status['channel'] == 'preview' and status['repo'] == REPO and status['fingerprint'] == pin
        # A configured recorder discovers the release without a button click.
        # No installation, backup or restart before administrator confirmation.
        eventually(lambda: api('state').get('update_available') == version)
        assert api('updates')['phase'] == 'available'
        assert not (work / 'data/update-backups').exists()
        verify(current)
        print('PASS  Background notice before any manual check or installation', flush=True)
    else:
        api('updates', dict(action='configure', repo=REPO, fingerprint=pin))
        assert wait_for('available')['latest'] == version
    api('updates', dict(action='check'))
    assert wait_for('available')['latest'] == version
    api('updates', dict(action='install', version=version))
    if fail_worker:
        eventually(lambda: api('state')['version'] == version)
        status = wait_for('failed')
        assert status['current'] == current and status['error'] == 'health_failed'
        verify(current)
        print(f'PASS  {current} → {version} → {current}  Automatic fallback after a worker missed readiness')
        return
    assert wait_for('updated')['previous'] == current
    verify(version)
    assert 'update_available' not in api('state')
    print(f'PASS  {current} → {version}  Signed install with five supervised services', flush=True)
    api('updates', dict(action='rollback', version=current))
    assert wait_for('rolled_back')['current'] == current
    verify(current)
    assert 'update_available' not in api('state')
    backups = list((work / 'data/update-backups').glob('auto-*'))
    assert len(backups) == 2
    for backup in backups:
        assert (backup / 'secret.key').read_bytes() == Path(C.KEY_PATH).read_bytes()
        with closing(sqlite3.connect(backup / 'veoveo.db')) as conn:
            assert conn.execute('PRAGMA quick_check').fetchone() == ('ok',)
            assert conn.execute('SELECT COUNT(*) FROM cameras').fetchone() == (4,)
    print(f'PASS  {version} → {current}  Rollback, same session, settings, four cameras and two backups')


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Enable Python assertions for this lab.')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fail-worker', action='store_true', help='Test automatic rollback on startup failure')
    args = parser.parse_args()
    # Short path for Unix sockets on macOS.
    with TemporaryDirectory(dir='/tmp', prefix='nc-lab-') as directory, ExitStack() as resources:
        run(Path(directory).resolve(), resources, args.fail_worker)
