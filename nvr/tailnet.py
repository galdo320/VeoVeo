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


ROOT = Path('/private/tailscale')
ASSET = ('https://github.com/galdo320/VeoVeo/releases/download/v0.8.13/'
         'VeoVeo-Tailscale-0.8.13-linux-amd64.gz')
PACKED_SHA256 = 'a10c6d3f6a65e013c781e28872d090a7868bd7dc351c4644c62d80c5b28625ec'
SHA256 = '69424155bce9ed9e6f8dd4b1fa4f28d10bf9356c1c34afcce682246491cc6fbc'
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


def download():
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), Redirect())
    limit = 16 * 1024 * 1024
    with opener.open(ASSET, timeout=25) as response:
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


def verified(path):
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
        return digest.hexdigest() == SHA256


def install(path, data):
    if hashlib.sha256(data).hexdigest() != PACKED_SHA256:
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
        if not verified(temp):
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
    elif state in ('offline', 'starting', 'approval'):
        return dict(state=state)
    raise ValueError('Invalid state')


class Node:
    def __init__(self, root):
        self.root = root
        self.flag = root / 'enabled'
        self.lock = threading.RLock()
        self.process = self.stop = None
        self.started = 0
        self.info = dict(state='off')

    def status(self):
        with self.lock:
            info = self.info if supported() else dict(state='unsupported')
            if info['state'] == 'starting' and time.monotonic() - self.started > 60:
                # Leave the node alive so a network recovery still takes effect.
                info = dict(state='offline')
            return dict(ok=True, supported=supported(), enabled=self.stop is not None,
                        ip='', url='', error='', library='1.106.7') | info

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
                self.stop = None
            if self.process:
                self.terminate(self.process)
                self.process = None
            self.info = dict(state='off')

    @staticmethod
    def terminate(proc):
        proc.stdin.close()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()

    def action(self, action):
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
                    threading.Thread(target=self.worker, args=(self.stop,), daemon=True).start()
            except (OSError, RuntimeError):
                self.info = dict(state='error', error='start')
            return self.status()

    def worker(self, stop):
        path = self.root / 'client'
        failures = 0
        while not stop.is_set():
            stage = 'verify'
            proc = None
            try:
                if not verified(path):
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
                failures += 1
                if failures >= 4 or stage == 'verify':
                    self.info = dict(state='error', error=stage)
                    return
                self.info = dict(state='offline')
            stop.wait(2 ** failures)


node = Node(ROOT)
