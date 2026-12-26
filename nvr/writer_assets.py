"""Optional Linux RTSP writer. Its two digests are in the signed app.

The general media tools, playback, uploads, TLS and the Mac bundle do not
depend on this download. An unavailable writer never blocks recording.
"""
import gzip
import hashlib
from io import BytesIO
import os
from pathlib import Path
import platform
import stat
import subprocess
import sys
import tempfile
import threading

from . import common as C

VERSION = '0.9.12'
ROOT = 'https://github.com/galdo320/VeoVeo/releases/download/v' + VERSION + '/'
BUNDLED = Path('/usr/local/share/veoveo')
# gzip size and SHA-256, executable size and SHA-256
PINS = {
    'amd64': (1635089, 'd9ba9050cefd2f21c4c178c2a9247b3427b7f9d547cd509373be620175d78115',
              3755776, '3e6b7c2237550a9a1b37a106bc8b430aa4946af53a9c6ec6bf020c2b2d9883e6'),
    'arm64': (1590076, 'df1aac987f8e05901da64ddb6a1f3ebee5e002ccc63905d6cb316c827dca7b54',
              3277216, 'ec40a1ccaa6fc8d84f57e0fabb3e85a398047b77cdf8ecc580977ee88adc8a1a'),
}
_available = False


def asset(arch):
    if arch not in PINS:
        raise ValueError('Unsupported architecture')
    return 'VeoVeo-Writer-' + VERSION + '-linux-' + arch + '.gz'


def arch_name():
    return {'x86_64': 'amd64', 'aarch64': 'arm64', 'arm64': 'arm64'}.get(platform.machine())


def _check(data, size, digest):
    if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError('Unexpected writer content')


def expand(data, arch):
    size, packed, length, digest = PINS[arch]
    _check(data, size, packed)
    with gzip.GzipFile(fileobj=BytesIO(data)) as src:
        program = src.read(length + 1)
    _check(program, length, digest)
    if not program.startswith(b'\x7fELF'):
        raise ValueError('Invalid writer format')
    return program


def _folder(arch):
    return Path(C.DATA_DIR) / 'video-tools' / PINS[arch][3]


def checked_fd(arch):
    """Hash the open inode that will be executed, including on every respawn."""
    folder = _folder(arch)
    for root in (folder.parent, folder):
        meta = root.lstat()
        if not stat.S_ISDIR(meta.st_mode) or meta.st_uid != os.geteuid() or meta.st_mode & 0o077:
            raise ValueError('Unexpected writer directory')
    fd = os.open(folder / 'ffmpeg', os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        length, digest = PINS[arch][2:]
        if (not stat.S_ISREG(info.st_mode) or info.st_size != length or info.st_nlink != 1
                or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o500):
            raise ValueError('Unexpected writer permissions')
        with os.fdopen(fd, 'rb', closefd=False) as handle:
            _check(handle.read(length + 1), length, digest)
        os.lseek(fd, 0, os.SEEK_SET)
        return fd
    except BaseException:
        os.close(fd)
        raise


def _install(arch):
    try:
        os.close(checked_fd(arch))
        return
    except (OSError, ValueError):
        pass
    name = asset(arch)
    limit = PINS[arch][0]
    try:
        with (BUNDLED / name).open('rb') as src:
            data = src.read(limit + 1)
    except FileNotFoundError:
        from . import release_feed
        data = release_feed._fetch(ROOT + name, limit)
    program = expand(data, arch)
    folder = _folder(arch)
    for root in (folder.parent, folder):
        root.mkdir(mode=0o700, exist_ok=True)
        meta = root.lstat()
        if not stat.S_ISDIR(meta.st_mode) or meta.st_uid != os.geteuid() or meta.st_mode & 0o077:
            raise ValueError('Unexpected writer directory')
    with tempfile.TemporaryDirectory(dir=folder) as stage:
        path = Path(stage) / 'ffmpeg'
        with path.open('xb') as dst:
            dst.write(program)
            dst.flush()
            os.fchmod(dst.fileno(), 0o500)
            os.fsync(dst.fileno())
        os.replace(path, folder / 'ffmpeg')


def _prepare(arch):
    global _available
    try:
        _install(arch)
        # Exercise the exact same child launcher as a real recording. A
        # probe of the file alone misses kernel/loader incompatibilities.
        child = C.spawn(['ffmpeg', '-version'], env=dict(os.environ, VEOVEO_USE_WRITER='1'),
                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        try:
            out, _ = child.communicate(timeout=3)
        except subprocess.TimeoutExpired:
            child.kill()
            child.communicate()
            raise
        if child.returncode or not out.startswith(b'ffmpeg version 5.1.9 '):
            raise ValueError('Unexpected writer version')
        _available = True
    except Exception:
        C.log('recorder', 'Using the system video writer', 'Optional RTSP component unavailable', 'warn')


def prepare():
    # The bootstrap passes this descriptor to the supervised service only.
    arch = arch_name()
    if (not sys.platform.startswith('linux') or 'NVR_READY_FD' not in os.environ
            or C.FFMPEG != 'ffmpeg' or not arch):
        return
    worker = threading.Thread(target=_prepare, args=(arch,), name='rtsp-writer', daemon=True)
    worker.start()
    # An offline update, slow DNS or filtered GitHub must not indefinitely
    # delay the first connection. Never restart a running camera to switch.
    worker.join(timeout=3)


def supported(url, audio):
    return bool(_available and url.startswith('rtsp://') and audio in ('', 'aac', 'pcm_alaw', 'pcm_mulaw'))


def execute(args):
    """Called in the supervised child. The parent handles any failure."""
    arch = arch_name()
    if not arch or args[0] != 'ffmpeg':
        return
    try:
        fd = checked_fd(arch)
        try:
            # Use the verified inode, including under loaders that support
            # Linux procfs but cannot execute an fd through execveat.
            os.execve('/proc/self/fd/' + str(fd), args, os.environ)
        finally:
            os.close(fd)
    except (OSError, ValueError):
        return
