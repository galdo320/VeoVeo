"""Verified, independent updates of the opt-in Tailscale process.

No access to the recorder supervisor, cameras, media or database is needed.
Only the remote process may grant a handover, after closing admission while
idle. Until a healthy replacement is confirmed the old selection stays on disk.
"""
import base64
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import time

BASE = '1.106.7'
RELEASES = 'https://github.com/galdo320/VeoVeo/releases/download/'
CHANNEL = RELEASES + 'tsnet-stable-1/'
VERIFIER = RELEASES + 'v0.8.17/VeoVeo-TSVerify-0.8.17-linux-amd64.gz'
PACKED_PIN = '88f1e5b33ad4130c920e0c7cb4d801a243fb61cc2559e4f7464e81a34d77130d'
PIN = 'f0b98f2dc640dce31b9905cc270de19fada7223d1aa09891492d061db7deae8c'
DAY = 86400
RETRY = 3600
QUIET = 120
RECHECK = 30
DRAIN_LIMIT = 20
GRACE = 15
START_LIMIT = 60
LIMIT = 2 << 20


def version(value):
    if not isinstance(value, str) or not re.fullmatch(r'1\.(?:0|[1-9]\d{0,4})\.(?:0|[1-9]\d{0,4})', value, re.ASCII):
        raise ValueError('Invalid version')
    parts = tuple(map(int, value.split('.')))
    if parts[1] % 2:
        raise ValueError('Development version')
    return parts


def read(path, limit=LIMIT):
    from .tailnet import private
    if not private(path, stat.S_IFREG | 0o600):
        return b''
    with path.open('rb') as src:
        data = src.read(limit + 1)
    if not 0 < len(data) <= limit:
        raise ValueError('Invalid size')
    return data


def atomic(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def execute(executable, *args):
    return subprocess.run([str(executable), *args], cwd=executable.parent,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, timeout=20, check=True,
                          env={'PATH': '/usr/bin:/bin'}).stdout.strip()


def authenticate(root, envelope, *, fetch):
    from .tailnet import download, install, verified
    if not 0 < len(envelope) <= LIMIT:
        raise ValueError('Invalid update')
    obj = json.loads(envelope)
    raw, bundle = (base64.b64decode(obj[k], validate=True) for k in ('manifest', 'bundle'))
    if not 0 < len(raw) <= 65536 or not 0 < len(bundle) <= 1 << 20:
        raise ValueError('Invalid signature size')
    verifier = root / 'tsverify'
    if not verified(verifier, PIN):
        if not fetch:
            raise ValueError('Missing verifier')
        install(verifier, download(VERIFIER), PACKED_PIN, PIN)
    with tempfile.TemporaryDirectory(dir=root) as scratch:
        payload = Path(scratch) / 'manifest'
        proof = Path(scratch) / 'bundle'
        payload.write_bytes(raw)
        proof.write_bytes(bundle)
        execute(verifier, str(payload), str(proof))
    entry = json.loads(raw)
    if (entry['component'] != 'veoveo-tsnet-linux-amd64' or type(entry['protocol']) is not int
            or entry['protocol'] != 1 or version(entry['version']) < version(BASE)
            or any(not re.fullmatch('[0-9a-f]{64}', entry[k]) for k in ('packed', 'sha256', 'notices'))
            or not re.fullmatch('[0-9a-f]{40}', entry['source'])):
        raise ValueError('Incompatible component')
    return entry


def stage(root, entry):
    from .tailnet import download, install, verified
    path = root / ('client-' + entry['sha256'])
    if not verified(path, entry['sha256']):
        url = CHANNEL + 'VeoVeo-Tailscale-' + entry['version'] + '-linux-amd64.gz'
        install(path, download(url), entry['packed'], entry['sha256'])
    if (execute(path, '--version').decode('ascii') != entry['version']
            or json.loads(execute(path, '--self-test')) != {'state': 'ok'}):
        raise ValueError('Component self-test failed')
    return path


def snapshot(root, digest):
    """After the old process exits, save only its private node directory."""
    from .tailnet import private
    state = root / 'state'
    if not private(state, stat.S_IFDIR | 0o700):
        return  # No persisted identity on this first start.
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        backup = Path(tmp) / 'state'
        shutil.copytree(state, backup, symlinks=True)
        if any(p.is_symlink() for p in backup.rglob('*')):
            raise ValueError('Invalid state directory')
        os.replace(backup, root / ('restore-' + digest))


def recover(root, committed):
    """Resolve an interrupted trial using the atomic signed selection as commit point."""
    from .tailnet import private
    discarded = root / 'discarded-state'
    if private(discarded, stat.S_IFDIR | 0o700):
        shutil.rmtree(discarded)
    for path in root.glob('restore-*'):
        if not re.fullmatch('restore-[0-9a-f]{64}', path.name):
            continue
        if not private(path, stat.S_IFDIR | 0o700):
            continue
        if committed and path.name == 'restore-' + committed[1]['sha256']:
            shutil.rmtree(path)
        else:
            state = root / 'state'
            if private(state, stat.S_IFDIR | 0o700):
                os.replace(state, discarded)
            os.replace(path, state)
            if private(discarded, stat.S_IFDIR | 0o700):
                shutil.rmtree(discarded)


class Manager:
    """One manager for each enable cycle. State transitions use the node lock."""
    def __init__(self, node, stop):
        self.node, self.stop, self.root = node, stop, node.root
        self.active = self.pending = self.trial = None
        self.draining = self.manual = False
        self.late_from = None
        self.library = BASE
        self.auto = not (self.root / 'paused').exists()
        self.phase = 'idle' if self.auto else 'paused'
        self.checked, self.latest = 0, ''
        self.next_check = 0
        self.not_before = time.monotonic() + QUIET
        self.next_attempt = self.not_before
        self.wake = threading.Event()
        self.bad = ''
        self.expected = ''
        self.deadline = self.online_since = self.drain_by = 0

    def status(self):
        return dict(automatic=self.auto, state=self.phase, latest=self.latest, checked=self.checked)

    def configure(self, action):
        if self.phase == 'installing':
            return
        if action == 'auto_off':
            atomic(self.root / 'paused', b'1')
            self.auto = self.manual = False
            self.pending = None
            self.phase = 'paused'
        elif action == 'auto_on':
            (self.root / 'paused').unlink(missing_ok=True)
            self.auto = True
            self.next_check = 0
            self.phase = 'idle'
        elif action == 'check' and self.phase not in ('checking', 'pending'):
            self.manual = True
            self.phase = 'checking'
        self.wake.set()

    def load(self):
        from .tailnet import verified
        try:
            stored = read(self.root / 'active.json')
            if stored:
                entry = authenticate(self.root, stored, fetch=False)
                path = self.root / ('client-' + entry['sha256'])
                if version(entry['version']) > version(BASE) and verified(path, entry['sha256']):
                    self.active = (path, entry, stored)
                    self.library = entry['version']
            self.bad = read(self.root / 'rejected', 64).decode('ascii')
        except Exception:
            # Invalid local metadata never authorizes code execution.
            self.phase = 'error'

    def selected(self):
        return self.trial or self.active

    def monitor(self):
        while not self.stop.is_set():
            self.wake.wait(1)
            self.wake.clear()
            with self.node.lock:
                if self.stop.is_set():
                    return
                now = time.monotonic()
                if self.trial:
                    self.observe(now)
                    continue
                if self.draining:
                    if now >= self.drain_by:
                        # Don't kill a viewer or block subsequent checks on a lost reply.
                        self.late_from = self.node.process
                        self.draining = False
                        self.next_attempt = now + RETRY
                        self.phase = 'error'
                    continue
                if self.pending and self.auto and now < self.next_check:
                    if now >= self.next_attempt and self.node.info['state'] == 'online':
                        self.request_drain()
                    continue
                if not self.manual and (not self.auto or now < self.next_check
                                        or self.node.info['state'] != 'online'):
                    continue
                self.manual = False
                self.pending = None
                self.phase = 'checking'
            self.check()

    def check(self):
        from .tailnet import download
        try:
            data = download(CHANNEL + 'channel.json', LIMIT)
            entry = authenticate(self.root, data, fetch=True)
            with self.node.lock:
                if self.stop.is_set():
                    return
                self.checked = int(time.time())
                self.latest = entry['version']
                self.next_check = time.monotonic() + DAY
                if not self.auto:
                    self.phase = 'paused'
                    return
                if version(self.latest) <= version(self.library):
                    self.phase = 'current'
                    return
                if self.bad == entry['sha256']:
                    self.phase = 'rollback'
                    return
            path = stage(self.root, entry)
            with self.node.lock:
                if self.stop.is_set() or not self.auto:
                    return
                self.pending = (path, entry, data)
                self.phase = 'pending'
                self.next_attempt = self.not_before
        except Exception:
            # Temporary network or verification failures leave viewers alone.
            with self.node.lock:
                self.next_check = time.monotonic() + RETRY
                self.phase = 'error'

    def request_drain(self):
        proc = self.node.process
        self.next_attempt = time.monotonic() + RECHECK
        if not proc or proc.poll() is not None:
            return
        try:
            proc.stdin.write(b'drain\n')
            proc.stdin.flush()
            self.expected = self.node.info['ip']
            self.draining = True
            self.drain_by = time.monotonic() + DRAIN_LIMIT
            self.phase = 'installing'
        except (OSError, ValueError):
            self.phase = 'pending'

    def signal(self, state):
        if state not in ('busy', 'drained'):
            return False
        if not self.draining:
            # A delayed response may arrive during backoff. A drained helper
            # has already stopped accepting traffic and will exit by itself.
            return self.late_from is not None and self.late_from is self.node.process
        self.draining = False
        if state == 'busy':
            self.phase = 'pending'
        elif not self.pending or not self.auto or time.monotonic() >= self.drain_by:
            self.phase = 'pending' if self.auto else 'paused'
        else:
            self.trial, self.pending = self.pending, None
            self.deadline = time.monotonic() + START_LIMIT
            self.online_since = 0
        return True

    def observe(self, now):
        info = self.node.info
        if (info['state'] == 'online' and info.get('ip') == self.expected
                and self.node.process and self.node.process.poll() is None):
            if not self.online_since:
                self.online_since = now
            if now - self.online_since >= GRACE:
                try:
                    atomic(self.root / 'active.json', self.trial[2])
                except OSError:
                    self.reject()
                    return
                old, self.active, self.trial = self.active, self.trial, None
                self.library = self.active[1]['version']
                self.phase = 'current'
                try:
                    recover(self.root, self.active)
                except OSError:
                    pass  # A later restart also cleans a committed backup.
                if old:
                    try:
                        old[0].unlink(missing_ok=True)
                    except OSError:
                        pass
                return
        else:
            self.online_since = 0
        if now >= self.deadline or info['state'] in ('login', 'approval', 'online') and info.get('ip') != self.expected:
            self.reject()

    def reject(self):
        # The old selection is still on disk. The worker restores its state before launch.
        self.bad = self.trial[1]['sha256']
        self.trial = None
        self.phase = 'rollback'
        try:
            atomic(self.root / 'rejected', self.bad.encode())
        except OSError:
            pass
        if self.node.process:
            self.node.terminate(self.node.process)
            self.node.process = None
        self.node.info = dict(state='starting')
