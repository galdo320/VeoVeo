"""Image-resident service launcher. Children can switch code without Docker access."""
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time

from .update_client import ROLES, STORE, UpdateError, rpc

BASE = Path(__file__).resolve().parents[1]
BASE_VERSION = re.search(r"^VERSION = '([0-9.]+)'$", (BASE / 'nvr/api.py').read_text(), re.M)[1]
VERSION = re.compile(r'(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}')


def release_dir(version, store=STORE):
    if not isinstance(version, str) or not VERSION.fullmatch(version):
        raise ValueError('Invalid version')
    return BASE if version == BASE_VERSION else store / ('app-' + version)


def predates_image(version):
    """The image sets the lowest version supported by its worker protocol."""
    if not isinstance(version, str) or not VERSION.fullmatch(version):
        raise ValueError('Invalid version')
    return tuple(map(int, version.split('.'))) < tuple(map(int, BASE_VERSION.split('.')))


def installed(store=STORE):
    """Only committed releases survive a cold start."""
    try:
        version = json.loads((store / 'state.json').read_text())['current']
        return BASE_VERSION if predates_image(version) else version
    except FileNotFoundError:
        return BASE_VERSION


class Child:
    def __init__(self, role, version):
        root = release_dir(version)
        cmd = [sys.executable, '-B', '-m']
        cmd += ['nvr.discovery'] if role == 'discovery' else ['nvr.main', role]
        self.version = version
        self.since = None
        self.fd, write_fd = os.pipe()
        os.set_blocking(self.fd, False)
        env = dict(os.environ, NVR_READY_FD=str(write_fd), NVR_WEB=str(root / 'web'))
        env.pop('PYTHONPATH', None)
        try:
            self.proc = subprocess.Popen(cmd, cwd=root, env=env, start_new_session=True,
                                         pass_fds=(write_fd,))
        except Exception:
            os.close(self.fd)
            raise
        finally:
            os.close(write_fd)

    def healthy(self):
        if self.since is None:
            try:
                if os.read(self.fd, 1) == b'R':
                    self.since = time.monotonic()
            except BlockingIOError:
                pass
        return self.since is not None and time.monotonic() - self.since >= 3 and self.proc.poll() is None

    def stop(self):
        os.close(self.fd)
        # Stop FFmpeg descendants as well as the Python process.
        try:
            os.killpg(self.proc.pid, signal.SIGTERM)
            self.proc.wait(timeout=6)
        except (ProcessLookupError, subprocess.TimeoutExpired):
            pass
        try:
            os.killpg(self.proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        self.proc.wait()


def supervise(role):
    if role not in ROLES:
        raise SystemExit('Unknown VeoVeo role')
    running = True

    def stop(*_):
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    child = None
    try:
        while running:
            version = child.version if child else ''
            try:
                reply = rpc({'role': role, 'version': version, 'ready': bool(child and child.healthy())},
                            STORE / 'health.sock')
                wanted = reply['version']
            except UpdateError:
                # The recorder must keep working without the update service.
                wanted = installed()
            if child and (version != wanted or child.proc.poll() is not None):
                child.stop()
                child = None
            if child is None:
                try:
                    child = Child(role, wanted)
                except OSError:
                    print('VeoVeo could not start %s %s' % (role, wanted), flush=True)
            time.sleep(1)
    finally:
        if child:
            child.stop()


if __name__ == '__main__':
    supervise(sys.argv[1])
