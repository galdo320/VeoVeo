"""VeoVeo Mac DVR. One owner, private storage and loopback-only services."""
import argparse
from contextlib import ExitStack, suppress
import fcntl
import json
import os
from pathlib import Path
import platform
import secrets
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time

SERVICE = Path(__file__).resolve().parent
TOOLS = Path(sys.executable).resolve().parent
HERE = '127.0.0.1'


def configure():
    # Numeric extensions live alongside the other signed dylibs, not in a
    # user-writable directory or a Python environment on the host.
    import extensions
    extensions.install()
    os.umask(0o077)
    os.environ.update(PATH='/usr/bin:/bin', SSL_CERT_FILE=str(SERVICE.parent / 'cacert.pem'),
                      OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1', VECLIB_MAXIMUM_THREADS='1',
                      OPENCV_FOR_THREADS_NUM='1', OPENCV_LOG_LEVEL='ERROR')


def private_dir(folder):
    if not folder.is_absolute() or ':' in str(folder) or '\n' in str(folder):
        raise ValueError('Invalid recording folder')
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    info = folder.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError('Use a private folder')


def write_json(path, data):
    # Never follow a stale symlink after a crash.
    with tempfile.NamedTemporaryFile(dir=path.parent, mode='w', delete=False) as tmp:
        json.dump(data, tmp)
    os.replace(tmp.name, path)


def worker(role):
    if role == 'web':
        from nvr import api, realtime
        realtime.SIGNAL_PORT = int(os.environ['VEO_SIGNAL_PORT'])
        realtime.PUBLISH_PORT = int(os.environ['VEO_PUBLISH_PORT'])
        ready = Path(os.environ['NVR_DATA']).parent / 'runtime.json'

        def announce(port):
            write_json(ready, dict(port=port, owner=os.getppid(), web=os.getpid(),
                                   setup=api.first_run.pending()))

        def exit_web(*_):
            raise SystemExit(0)

        signal.signal(signal.SIGTERM, exit_web)
        api.main(local_ready=announce)
    elif role == 'discovery':
        from nvr import discovery
        discovery.main()
    else:
        from nvr import main
        sys.argv = ['veoveo', role]
        main.main()


def relay(live):
    with ExitStack() as held:
        def reserve(kind):
            sock = held.enter_context(socket.socket(socket.AF_INET, kind))
            sock.bind((HERE, 0))
            return sock.getsockname()[1]

        rtsp, http = reserve(socket.SOCK_STREAM), reserve(socket.SOCK_STREAM)
        udp = reserve(socket.SOCK_DGRAM)
        os.environ.update(VEO_SIGNAL_PORT=str(http), VEO_PUBLISH_PORT=str(rtsp))
        config = live / 'relay.yml'
        template = (SERVICE / 'relay.yml').read_text()
        config.write_text(template.replace(':18554', ':' + str(rtsp))
                          .replace(':18889', ':' + str(http)).replace(':8189', ':' + str(udp)))
        return [str(TOOLS / 'mediamtx'), str(config)]


def end_group(p, sig):
    with suppress(ProcessLookupError):
        os.killpg(p.pid, sig)


def watch_analysis_owner():
    """Stop only our dedicated inference session if its web owner crashes."""
    import threading
    pid = os.getpid()
    owner = int(os.environ.pop('VEO_ANALYSIS_OWNER', '0'))
    if owner < 2 or os.getsid(0) != pid or os.getpgrp() != pid:
        raise RuntimeError('Invalid analysis session')

    def watch():
        while os.getppid() == owner:
            time.sleep(.5)
        # A caption may be suspended by the recorder. Terminate the isolated
        # session even if the worker cannot run its normal cleanup handler.
        os.killpg(pid, signal.SIGKILL)

    threading.Thread(target=watch, name='analysis-owner', daemon=True).start()


def supervise(home, live, trial):
    model = os.environ.pop('VEO_TRIAL_MODEL', '') if trial else ''
    weights = os.environ.pop('VEO_TRIAL_LIBRARY', '') if trial else ''
    for key in list(os.environ):
        if key.startswith(('NVR_', 'VEO_', 'MTX_', 'PYTHON', 'DYLD_')):
            del os.environ[key]
    for folder in ('config', 'setup', 'recordings'):
        private_dir(home / folder)
    os.environ.update(NVR_DATA=str(home/'config'), NVR_ROOTS=str(home/'recordings'),
                      VEO_SETUP_DIR=str(home/'setup'), NVR_LIVE=str(live), NVR_WEB=str(SERVICE/'web'),
                      NVR_DISCOVERY_DIR=str(live), NVR_PORT='0', VEO_WEBRTC='1',
                      NVR_FFMPEG=str(TOOLS/'ffmpeg'), NVR_FFPROBE=str(TOOLS/'ffprobe'))
    if trial:
        os.environ['NVR_SEGMENT_SECONDS'] = '12'
    ready = home / 'runtime.json'
    ready.unlink(missing_ok=True)
    from nvr import common as C
    # A new Mac recorder lives on the startup disk. Keep room for macOS.
    # init_db inserts defaults only for keys that the user hasn't configured.
    C.DEFAULTS['retention_free_gb'] = '20'
    C.init_db()
    C.ensure_dirs()
    roles = ['recorder', 'motion', 'storage', 'web']
    if not trial:
        roles.append('discovery')
    commands = {'relay': relay(live)}
    if trial:
        import benchmark
        commands.update(benchmark.sources(SERVICE, TOOLS, C))
        if model in ('gemma', 'gemma4b') and weights:
            commands['trial-caption'] = [sys.executable, '--trial-caption', model]
    commands.update({role: [sys.executable, '--worker', role] for role in roles})
    C.close_db()
    parent = os.getppid()
    halted = False

    def halt(*_):
        nonlocal halted
        halted = True

    for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(s, halt)
    procs, next_try = {}, {}
    last_test = 0
    try:
        while not halted and os.getppid() == parent:
            now = time.monotonic()
            for role, command in commands.items():
                p = procs.get(role)
                if p and p.poll() is None:
                    continue
                if role == 'trial-caption':
                    # One attempt per trial. Start only once all four live
                    # players have confirmed video and audio in the test UI.
                    if p:
                        end_group(p, signal.SIGKILL)
                        procs.pop(role)
                        next_try[role] = float('inf')
                        if not (home/'trial-caption.json').exists():
                            write_json(home/'trial-caption.json', dict(state='error', ms=0))
                        continue
                    if not (home/'measure').is_file():
                        continue
                if p:
                    print('Worker exited', role, p.returncode, file=sys.stderr)
                    end_group(p, signal.SIGKILL)
                    procs.pop(role)
                if role == 'web':
                    ready.unlink(missing_ok=True)
                if now < next_try.get(role, 0):
                    continue
                env = dict(os.environ, VEO_TRIAL_LIBRARY=weights) if role == 'trial-caption' else None
                procs[role] = subprocess.Popen(command, cwd=SERVICE, start_new_session=True, env=env,
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL if role == 'relay' else None)
                next_try[role] = now + (2 if role.startswith('sample') else 5)
            if trial and now - last_test > 2:
                last_test = now
                result = benchmark.check(C)
                if result:
                    write_json(home / 'trial.json', result)
            time.sleep(.3)
    finally:
        ready.unlink(missing_ok=True)
        # Let the recorder finalize pending fragments before reaping its group.
        for role, p in procs.items():
            if role in ('recorder', 'web'):
                p.terminate()
            else:
                end_group(p, signal.SIGTERM)
        limit = time.monotonic() + 13
        for p in procs.values():
            with suppress(subprocess.TimeoutExpired):
                p.wait(timeout=max(.1, limit - time.monotonic()))
            end_group(p, signal.SIGKILL)
            p.wait()
        C.close_db()


def self_check():
    import cv2
    import numpy as np
    import _sqlite3, hashlib, ssl
    from nvr import native, api
    assert native.BUNDLED and native.counters()[1]
    assert ssl.create_default_context().get_ca_certs()
    assert hasattr(hashlib, 'scrypt') and _sqlite3.sqlite_version
    img = np.ones((48, 48, 3), np.uint8)
    assert cv2.imdecode(cv2.imencode('.jpg', img)[1], 1).shape == img.shape
    for name in ('mediamtx', 'ffmpeg', 'ffprobe', 'llama-mtmd-cli'):
        flag = '-version' if name.startswith('ff') else '--version'
        subprocess.run([native.executable(name), flag], check=True, timeout=15,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print(json.dumps(dict(arch=platform.machine(), version=api.VERSION, cv=cv2.__version__,
                          array=np.__version__, sqlite=_sqlite3.sqlite_version, ram=native.counters()[1])))


def main():
    configure()
    parser = argparse.ArgumentParser(allow_abbrev=False)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--home', type=Path)
    action.add_argument('--trial', type=Path)
    action.add_argument('--trial-caption', choices=('gemma','gemma4b'))
    action.add_argument('--worker', choices=('web', 'motion', 'storage', 'discovery', 'recorder'))
    action.add_argument('--inference', choices=('run', 'enroll'))
    action.add_argument('--check', action='store_true')
    opt = parser.parse_args()
    if opt.check:
        return self_check()
    if opt.trial_caption:
        import benchmark
        home = Path(os.environ['NVR_DATA']).parent
        if home.name != 'Trial' or not (home/'measure').is_file():
            raise ValueError('Invalid trial')
        state, ms = benchmark.test_caption(SERVICE, opt.trial_caption, Path(os.environ['VEO_TRIAL_LIBRARY']))
        write_json(home/'trial-caption.json', dict(state=state, ms=ms))
        return
    if opt.inference:
        if opt.inference == 'run':
            watch_analysis_owner()
        from nvr import ai_worker
        sys.argv = ['veoveo', opt.inference]
        return ai_worker.main()
    if opt.worker:
        return worker(opt.worker)
    home = opt.home or opt.trial
    if opt.trial:
        # Trials cannot seed, open or reset an existing DVR.
        if not home.is_absolute() or home.name != 'Trial':
            raise ValueError('Invalid test destination')
        home.mkdir(exist_ok=False, mode=0o700)
    private_dir(home)
    fd = os.open(home/'dvr.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'r+b') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        # Unix stream paths on macOS are limited to 103 bytes including dirs.
        with tempfile.TemporaryDirectory(prefix='vv-', dir='/private/tmp') as tmp:
            supervise(home, Path(tmp), bool(opt.trial))


if __name__ == '__main__':
    main()
