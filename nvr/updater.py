"""Image-resident release coordinator. No Docker socket, camera data or host shell."""
import json
import os
from pathlib import Path
import shutil
import socketserver
import threading
import time

from . import release_feed as feed
from .supervisor import BASE_VERSION, predates_image, release_dir
from .update_client import CONTROL, ROLES, STORE

BUSY = ('checking', 'downloading', 'restarting')


def number(version):
    if not isinstance(version, str) or not feed.VERSION_PATTERN.fullmatch(version):
        raise feed.FeedError('invalid_release')
    return tuple(map(int, version.split('.')))


class Coordinator:
    def __init__(self, store=STORE, timeout=40):
        self.store = Path(store)
        self.file = self.store / 'state.json'
        self.timeout = timeout
        self.lock = threading.Condition()
        self.signals = {}
        self.state = dict(current=BASE_VERSION, previous='', phase='idle', target='',
                          repo='', fingerprint='', latest='', checked=0, error='')
        self.channel = feed.channel()
        if not self.file.exists() and (os.getenv('VEO_PUBLISHER') or os.getenv('VEO_KEY_SHA256')):
            repo, pin = feed.validate_source(os.getenv('VEO_PUBLISHER'), os.getenv('VEO_KEY_SHA256'))
            self._save(repo=repo, fingerprint=pin)
        if self.file.exists():
            self.state.update(json.loads(self.file.read_text()))
            for field in ('current', 'previous'):
                if self.state[field]:
                    number(self.state[field])
            if self.state['repo']:
                feed.validate_source(self.state['repo'], self.state['fingerprint'])
            # Preserve the trusted publisher across a runtime upgrade. Drop
            # stale activation targets and incompatible rollback pointers.
            if predates_image(self.state['current']):
                self.state.update(current=BASE_VERSION, previous='', phase='idle',
                                  target='', latest='', checked=0, error='')
            elif self.state['previous'] and predates_image(self.state['previous']):
                self.state['previous'] = ''
            if self.state['phase'] in BUSY:
                self._fail('interrupted')

    def _save(self, **changes):
        # Only publish an activation after all services report readiness.
        state = {**self.state, **changes}
        tmp = self.file.with_suffix('.tmp')
        with tmp.open('w') as f:
            json.dump(state, f)
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(self.file)
        self.state = state

    def _fail(self, code):
        failure = dict(phase='failed', error=code, target='')
        try:
            self._save(**failure)
        except OSError:
            # Even a full volume must release a pending switch. The on-disk
            # 'current' pointer still names the last committed version.
            self.state.update(failure)

    def _healthy(self, version):
        threshold = time.monotonic() - 4
        return all(self.signals.get(role, ('', 0))[0] == version and
                   self.signals[role][1] > threshold for role in ROLES)

    def heartbeat(self, message):
        # This socket is also mounted in discovery. It never accepts commands.
        role = message.get('role')
        with self.lock:
            if role not in ROLES:
                return {'rejected': 'Invalid service.'}
            version = message.get('version') if message.get('ready') is True else ''
            self.signals[role] = (version, time.monotonic())
            self.lock.notify_all()
            s = self.state
            return {'version': s['target'] if s['phase'] == 'restarting' else s['current']}

    def handle(self, data):
        name = data.get('action')
        version = data.get('version')
        with self.lock:
            s = self.state
            healthy = self._healthy(s['current'])
            if name == 'status':
                return {**s, 'ready': healthy, 'channel': self.channel}
            if s['phase'] in BUSY:
                return {'rejected': 'busy'}
            if name == 'configure':
                if s['repo']:
                    return {'rejected': 'invalid_source'}
                try:
                    repo, pin = feed.validate_source(data.get('repo'), data.get('fingerprint'))
                except feed.FeedError as exc:
                    return {'rejected': exc.code}
            else:
                repo, pin = s['repo'], s['fingerprint']
                if not repo or name not in ('check', 'install', 'rollback'):
                    return {'rejected': 'invalid_source'}
            if name in ('rollback', 'install'):
                if name == 'install':
                    allowed = (s['phase'] == 'available' and version == s['latest']
                               and number(version) > number(s['current']))
                else:
                    allowed = bool(s['previous'] and version == s['previous'])
                if not allowed:
                    return {'rejected': 'version_changed'}
                if not healthy:
                    return {'rejected': 'not_ready'}
                if data.get('validate_only'):
                    return dict(s)
            phase = {'install': 'downloading', 'rollback': 'restarting'}.get(name, 'checking')
            try:
                self._save(phase=phase, error='', target=version if phase != 'checking' else '')
            except OSError:
                return {'rejected': 'storage_error'}
            threading.Thread(target=self._run, args=(name, repo, pin, version), daemon=True).start()
            return dict(self.state)

    def _run(self, name, repo, pin, version):
        try:
            if name in ('check', 'configure'):
                latest = feed.check(repo)['version']
                if name == 'configure':
                    feed.check_key(repo, pin, latest)
                with self.lock:
                    newer = number(latest) > number(self.state['current'])
                    self._save(repo=repo, fingerprint=pin, latest=latest, checked=int(time.time()),
                               phase='available' if newer else 'current')
                return
            if name == 'install':
                # Only clear abandoned update directories. Keep the running and
                # previous app until the new version has been acknowledged.
                for folder in self.store.glob('app-*'):
                    v = folder.name[4:]
                    if (feed.VERSION_PATTERN.fullmatch(v) and v not in
                            (self.state['current'], self.state['previous']) and folder.is_dir()):
                        shutil.rmtree(folder)
                feed.stage(repo, pin, version, release_dir(version, self.store))
            with self.lock:
                self._save(phase='restarting')
                if not self.lock.wait_for(lambda: self._healthy(version), timeout=self.timeout):
                    self._fail('health_failed')
                    return
                self._save(current=version, target='',
                           previous=self.state['current'] if name == 'install' else '',
                           phase='updated' if name == 'install' else 'rolled_back')
        except Exception as exc:
            with self.lock:
                self._fail(exc.code if isinstance(exc, feed.FeedError) else 'storage_error')


class Request(socketserver.StreamRequestHandler):
    timeout = 2

    def handle(self):
        try:
            data = json.loads(self.rfile.readline(2048))
            if isinstance(data, dict):
                reply = self.server.callback(data)
                self.wfile.write(json.dumps(reply).encode() + b'\n')
        except (OSError, ValueError, RecursionError):
            pass


class Bus(socketserver.UnixStreamServer):
    request_queue_size = 16

    def __init__(self, path, callback):
        if path.is_socket():
            path.unlink()
        self.callback = callback
        super().__init__(str(path), Request)
        path.chmod(0o600)


def serve():
    manager = Coordinator()
    with Bus(STORE / 'health.sock', manager.heartbeat) as health, Bus(CONTROL, manager.handle) as control:
        threading.Thread(target=health.serve_forever, daemon=True).start()
        control.serve_forever()


if __name__ == '__main__':
    serve()
