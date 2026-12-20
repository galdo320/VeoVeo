"""Opt-in private viewing for the Synology x86-64 package.

The signed application pins the optional helper. Only the web worker owns
its state, and closing the worker's pipe also stops the private listeners.
"""
import gzip
import hashlib
import io
import ipaddress
import json
import os
from pathlib import Path
import platform
import re
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from urllib.parse import urlsplit

from . import ts_updates


ROOT = Path('/private/tailscale')
ASSET = ('https://github.com/galdo320/VeoVeo/releases/download/v0.8.20/'
         'VeoVeo-Tailscale-0.8.20-linux-amd64.gz')
PACKED_SHA256 = '638950a5cd37af7ee18d29a4bca46dfbac5c4bf58014a73adb3be2f0a80b10f8'
SHA256 = 'af14373d0e7d43c0885f5a481e4085fc0065ed23fbf902d51039578dbe3e7dc0'
MAX_BINARY = 48 * 1024 * 1024


def supported():
    return (sys.platform == 'linux' and platform.machine() == 'x86_64'
            and os.getenv('VEO_DSM_ACCOUNT') == '/enrollment/admin'
            and os.getenv('VEO_SETUP_DIR') == '/private/setup')


class Redirect(urllib.request.HTTPRedirectHandler):
    max_redirections = 3

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if target.scheme != 'https' or target.netloc not in (
                'release-assets.githubusercontent.com', 'objects.githubusercontent.com',
                'github-releases.githubusercontent.com', 'objects-origin.githubusercontent.com'):
            raise ValueError('Invalid asset host')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url=ASSET, limit=16 << 20):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), Redirect())
    with opener.open(url, timeout=25) as response:
        data = response.read(limit + 1)
        if response.status != 200 or not 0 < len(data) <= limit:
            raise OSError('Invalid download')
        return data


def private(path, mode):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if info.st_mode != mode or info.st_uid != os.geteuid():
        raise PermissionError('Invalid private storage')
    return True


def verified(path, expected=None):
    if not private(path, stat.S_IFREG | 0o500):
        return False
    with path.open('rb') as f:
        digest = hashlib.sha256()
        size = 0
        for chunk in iter(lambda: f.read(256 * 1024), b''):
            size += len(chunk)
            if size > MAX_BINARY:
                return False
            digest.update(chunk)
        return digest.hexdigest() == (expected or SHA256)


def install(path, data, packed=None, expected=None):
    if hashlib.sha256(data).hexdigest() != (packed or PACKED_SHA256):
        raise ValueError('Invalid archive')
    temp = None
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as src, tempfile.NamedTemporaryFile(
                dir=path.parent, delete=False) as out:
            temp = Path(out.name)
            while chunk := src.read(256 * 1024):
                if out.tell() + len(chunk) > MAX_BINARY:
                    raise ValueError('Invalid size')
                out.write(chunk)
            out.flush()
            os.fchmod(out.fileno(), 0o500)
            os.fsync(out.fileno())
        if not verified(temp, expected):
            raise ValueError('Invalid component')
        os.replace(temp, path)
    finally:
        if temp:
            temp.unlink(missing_ok=True)


def event(line):
    msg = json.loads(line)
    state = msg['state']
    if state == 'online':
        ip = ipaddress.IPv4Address(msg['ip'])
        if ip in ipaddress.IPv4Network('100.64.0.0/10') and str(ip) != '100.100.100.100':
            return dict(state=state, ip=str(ip))
    elif state == 'login':
        if re.fullmatch(r'https://login\.tailscale\.com/a/[A-Za-z0-9_-]{1,256}', msg['url']):
            return dict(state=state, url=msg['url'])
    elif state in ('offline', 'starting', 'approval', 'busy', 'drained'):
        return dict(state=state)
    raise ValueError('Invalid state')


class Node:
    def __init__(self, root):
        self.root = root
        self.flag = root / 'enabled'
        self.lock = threading.RLock()
        self.process = self.stop = None
        self.updates = None
        self.started = 0
        self.info = dict(state='off')

    def status(self):
        with self.lock:
            info = self.info if supported() else dict(state='unsupported')
            if info['state'] == 'starting' and time.monotonic() - self.started > 60:
                # Leave the node alive so a network recovery still takes effect.
                info = dict(state='offline')
            if self.updates and self.updates.trial and info['state'] in ('approval', 'login'):
                info = dict(state='starting')
            return dict(ok=True, supported=supported(), enabled=self.stop is not None,
                        ip='', url='', error='', library=self.updates.library if self.updates else ts_updates.BASE,
                        update=self.updates.status() if self.updates else None) | info

    def resume(self):
        if not supported():
            return
        try:
            if private(self.root, stat.S_IFDIR | 0o700) and private(self.flag, stat.S_IFREG | 0o600):
                self.action('enable')
        except OSError:
            self.info = dict(state='error', error='start')

    def shutdown(self):
        with self.lock:
            if self.stop:
                self.stop.set()
                self.updates.wake.set()
                self.updates = None
                self.stop = None
            if self.process:
                self.terminate(self.process)
                self.process = None
            self.info = dict(state='off')

    @staticmethod
    def terminate(proc):
        try:
            proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()

    def action(self, action):
        if supported() and action in ('auto_off', 'auto_on', 'check'):
            with self.lock:
                if not self.updates:
                    raise ValueError('Remote access is disabled')
                try:
                    self.updates.configure(action)
                except OSError:
                    self.updates.phase = 'error'
                return self.status()
        if not supported() or action not in ('enable', 'disable', 'retry'):
            raise ValueError('Unsupported action')
        with self.lock:
            if action == 'enable' and self.stop:
                return self.status()
            self.shutdown()
            try:
                self.root.mkdir(mode=0o700, exist_ok=True)
                if not private(self.root, stat.S_IFDIR | 0o700):
                    raise OSError()
                if action == 'disable':
                    self.flag.unlink(missing_ok=True)
                else:
                    if not private(self.flag, stat.S_IFREG | 0o600):
                        self.flag.touch(mode=0o600, exist_ok=False)
                    self.started = time.monotonic()
                    self.info = dict(state='starting')
                    self.stop = threading.Event()
                    self.updates = ts_updates.Manager(self, self.stop)
                    threading.Thread(target=self.worker, args=(self.stop, self.updates), daemon=True).start()
            except (OSError, RuntimeError):
                self.info = dict(state='error', error='start')
            return self.status()

    def worker(self, stop, updates):
        updates.load()
        if stop.is_set():
            return
        threading.Thread(target=updates.monitor, daemon=True).start()
        failures = 0
        while not stop.is_set():
            stage = 'verify'
            proc = None
            handover = False
            with self.lock:
                chosen = updates.selected()
                testing = updates.trial is not None
            path = chosen[0] if chosen else self.root / 'client'
            try:
                if chosen:
                    if not verified(path, chosen[1]['sha256']):
                        raise ValueError('Component changed')
                elif not verified(path):
                    with self.lock:
                        if stop.is_set():
                            return
                        self.info = dict(state='downloading')
                    stage = 'download'
                    data = download()
                    with self.lock:
                        if stop.is_set():
                            return
                        stage = 'verify'
                        install(path, data)
                    del data
                stage = 'start'
                with self.lock:
                    if stop.is_set():
                        return
                    if testing and updates.trial is not chosen:
                        continue
                    ts_updates.recover(self.root, updates.active)
                    if testing:
                        ts_updates.snapshot(self.root, chosen[1]['sha256'])
                    self.started = time.monotonic()
                    self.info = dict(state='starting')
                    proc = subprocess.Popen([str(path), '--state', str(self.root / 'state')],
                                            cwd=self.root, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=subprocess.DEVNULL, env={'PATH': '/usr/bin:/bin'})
                    self.process = proc
                while line := proc.stdout.readline(2049):
                    if len(line) > 2048:
                        break
                    info = event(line)
                    with self.lock:
                        if stop.is_set():
                            return
                        if info['state'] in ('busy', 'drained'):
                            if not updates.signal(info['state']):
                                raise ValueError('Unexpected update response')
                            if info['state'] == 'drained':
                                self.info = dict(state='starting')
                                handover = True
                                break
                            continue
                        if info['state'] == 'starting':
                            self.started = time.monotonic()
                        self.info = info
                        if info['state'] == 'online':
                            failures = 0
            except Exception:
                # Never expose enrollment URLs, node state or upstream errors in logs.
                pass
            finally:
                if proc:
                    with self.lock:
                        if self.process is proc:
                            self.terminate(proc)
                            self.process = None
                        proc.stdout.close()
            with self.lock:
                if stop.is_set():
                    return
                if handover:
                    continue
                if testing and chosen is not updates.active:
                    if updates.trial:
                        updates.reject()
                    continue
                if updates.draining:
                    updates.signal('busy')
                failures += 1
                if stage == 'verify':
                    self.info = dict(state='error', error=stage)
                    return
                if failures >= 4:
                    self.info = dict(state='error', error=stage)
                else:
                    self.info = dict(state='offline')
            stop.wait(min(600, 2 ** min(10, failures)))


node = Node(ROOT)
