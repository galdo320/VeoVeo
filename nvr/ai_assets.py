"""Opt-in model downloads. Images and names are never arguments to the downloader."""
from contextlib import contextmanager
from functools import lru_cache
import gzip
import hashlib
import io
import os
from pathlib import Path
import platform
import shutil
import stat
import sys
import tempfile
import threading
from urllib.parse import urlsplit
import urllib.request
import zipfile

from . import common as C, native

_WHEELS = {
    'x86_64': ('https://files.pythonhosted.org/packages/4b/33/b5db29a6c00eb8f50708110d8d453747ca125c8b805bc437b289dbdcc057/'
               'opencv_python_headless-4.13.0.92-cp37-abi3-manylinux_2_28_x86_64.whl',
               60391106, '0bd48544f77c68b2941392fcdf9bcd2b9cdf00e98cb8c29b2455d194763cf99e'),
    'aarch64': ('https://files.pythonhosted.org/packages/8f/b4/b7bcbf7c874665825a8c8e1097e93ea25d1f1d210a3e20d4451d01da30aa/'
                'opencv_python_headless-4.13.0.92-cp37-abi3-manylinux_2_28_aarch64.whl',
                35010236, 'eb60e36b237b1ebd40a912da5384b348df8ed534f6f644d8e0b4f103e272ba7d'),
}
_RUNNER = ('https://github.com/galdo320/VeoVeo/releases/download/v0.9.22/VeoVeo-GemmaRuntime-0.9.22-linux-amd64.gz',
           3129865, '0eef28c6b357c2d951d7e5b5b2ced9d01df9a93b79bc811dc22981ef59794bfd')
_RUNNER_SHA = '49aa5f59fbd8ec8deced9a80400b53450821f53b5ba2f6035ec3635b4c9a1f87'
_HOSTS = {'huggingface.co', 'us.aws.cdn.hf.co', 'cas-bridge.xethub.hf.co', 'cdn-lfs.hf.co', 'cdn-lfs-us-1.hf.co',
          'github.com', 'media.githubusercontent.com', 'release-assets.githubusercontent.com',
          'objects.githubusercontent.com', 'files.pythonhosted.org'}
_lock = threading.Lock()
_busy = set()
_errors = set()


def root():
    return Path(C.DATA_DIR) / 'local-ai'


@lru_cache(maxsize=1)
def gemma_supported():
    if native.BUNDLED:
        return os.access(native.executable('llama-mtmd-cli'), os.X_OK)
    if platform.machine() != 'x86_64':
        return False
    try:
        return 'sse4_2' in Path('/proc/cpuinfo').read_text().split()
    except OSError:
        return False


def files(component):
    if native.BUNDLED:
        from .ai_gemma import BUNDLES
        from .ai_vision import MODELS
        if component == 'vision':
            return dict(MODELS)
        return dict(BUNDLES.get(component, {})) if gemma_supported() else {}
    if sys.platform != 'linux':
        return {}
    if component == 'vision' and platform.machine() in _WHEELS:
        from .ai_vision import MODELS
        return {**MODELS, 'opencv.whl': _WHEELS[platform.machine()]}
    if component in ('gemma', 'gemma4b') and gemma_supported():
        from .ai_gemma import BUNDLES
        return {**BUNDLES[component], 'runtime.gz': _RUNNER}
    return {}


@contextmanager
def _component(path, size):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size != size:
        raise ValueError('unavailable')
    def opener(name, flags):
        return os.open(name, flags | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0))
    with open(path, 'rb', opener=opener) as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            raise ValueError('unavailable')
        yield stream
        if not os.path.samestat(info, path.lstat()):
            raise ValueError('unavailable')


def valid(path, spec, *, full):
    try:
        if not full:
            info = path.lstat()
            return stat.S_ISREG(info.st_mode) and info.st_size == spec[1]
        # A full check is for download or worker startup, never the status
        # poll. Equal metadata can describe different bytes on coarse clocks.
        with _component(path, spec[1]) as stream:
            return hashlib.file_digest(stream, 'sha256').hexdigest() == spec[2]
    except (OSError, ValueError):
        return False


def _archive(path, spec):
    # Only the small runtime archives are buffered. Model weights are
    # streamed above. Unpack the very bytes that passed verification.
    try:
        with _component(path, spec[1]) as stream:
            data = stream.read(spec[1] + 1)
    except OSError as exc:
        raise ValueError('unavailable') from exc
    if len(data) != spec[1] or hashlib.sha256(data).hexdigest() != spec[2]:
        raise ValueError('unavailable')
    return io.BytesIO(data)


class _Redirect(urllib.request.HTTPRedirectHandler):
    max_redirections = 5

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urlsplit(newurl)
        if url.scheme != 'https' or url.netloc not in _HOSTS:
            raise ValueError('unsupported redirect')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(path, spec, reserve=0):
    url, size, digest = spec
    if valid(path, spec, full=True):
        return
    if urlsplit(url).scheme != 'https' or urlsplit(url).netloc not in _HOSTS:
        raise ValueError('unsupported source')
    if shutil.disk_usage(path.parent).free < size + reserve + (2 << 30):
        raise OSError('insufficient space')
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _Redirect())
    with tempfile.TemporaryDirectory(prefix='.downloading-',dir=path.parent) as stage:
        tmp = Path(stage) / path.name
        h = hashlib.sha256()
        with opener.open(url, timeout=45) as src, tmp.open('xb') as dst:
            if src.status != 200:
                raise OSError('download failed')
            while block := src.read(512 * 1024):
                if dst.tell() + len(block) > size:
                    raise ValueError('invalid size')
                if dst.tell() % (32 << 20) == 0 and shutil.disk_usage(stage).free < reserve + (2 << 30):
                    raise OSError('insufficient space')
                h.update(block)
                dst.write(block)
            if dst.tell() != size or h.hexdigest() != digest:
                raise ValueError('invalid component')
        tmp.chmod(0o400)
        tmp.replace(path)


def status(component):
    manifest = files(component)
    if not manifest:
        return 'unsupported'
    if component in _busy:
        return 'downloading'
    if component in _errors:
        return 'error'
    if all(valid(root() / name, spec, full=False) for name, spec in manifest.items()):
        return 'ready'
    return 'missing'


def model_options():
    from .ai_gemma import BUNDLES, MIN_GIB
    from .ai_worker import reserve
    try:
        ram = reserve()
        available = shutil.disk_usage(C.DATA_DIR).free
        if (C.setting('retention_mode') in ('free','combined','capacity')
                and os.stat(C.setting('root')).st_dev == os.stat(C.DATA_DIR).st_dev):
            available -= int(C.setting('retention_free_gb')) << 30
    except (OSError, ValueError):
        ram = available = 0
    options = []
    for key in BUNDLES:
        manifest = files(key)
        state = status(key)
        remaining = sum(spec[1] for name, spec in manifest.items()
                        if not valid(root() / name, spec, full=False))
        reason = ('platform' if state == 'unsupported' else
                  'memory' if ram < MIN_GIB[key] << 30 else
                  'storage' if remaining and available < remaining + (2 << 30) else '')
        try:
            installed = sum(size for _, size in model_files(key))
        except (OSError, ValueError):
            installed = 0
        options.append(dict(id=key, status=state, minimum=MIN_GIB[key], download=remaining,
                            installed=installed, reason=reason))
    return options


def model_files(key):
    """Only the two data files unique to a model. Never shared code or photos."""
    from .ai_gemma import BUNDLES
    if not isinstance(key, str) or key not in BUNDLES or root().is_symlink():
        raise ValueError('invalid')
    result = []
    for name in BUNDLES[key]:
        if Path(name).name != name or not name.endswith('.gguf') or any(
                name in others for k, others in BUNDLES.items() if k != key):
            raise ValueError('invalid')
        path = root() / name
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError('invalid')
        result.append((path, info.st_size))
    return result


def remove_model(key):
    with _lock:
        if _busy:
            raise ValueError('busy')
        entries = model_files(key)
        if not entries:
            raise ValueError('unavailable')
        fd = os.open(root(), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for path, _ in entries:
                os.unlink(path.name, dir_fd=fd)
        finally:
            os.close(fd)
        _errors.discard(key)


def report_invalid(component):
    if component in ('vision','gemma','gemma4b'):
        _errors.add(component)


def download(component):
    manifest = files(component)
    if not manifest:
        raise ValueError('unavailable')

    def install():
        try:
            root().mkdir(mode=0o700, exist_ok=True)
            if root().is_symlink():
                raise ValueError('invalid directory')
            # Only remove unfinished single-file stages left by a previous
            # process. A single dashboard owns this directory and download lock.
            for path in root().glob('.downloading-*'):
                if not path.is_symlink() and path.is_dir():
                    for name in manifest:
                        (path/name).unlink(missing_ok=True)
                    if not any(path.iterdir()):
                        path.rmdir()
            for name, spec in manifest.items():
                reserve = 0
                if (C.setting('retention_mode') in ('free','combined','capacity')
                        and os.stat(C.setting('root')).st_dev == root().stat().st_dev):
                    reserve = int(C.setting('retention_free_gb')) << 30
                fetch(root() / name, spec, reserve)
            _errors.discard(component)
        except Exception:
            # Some hosts include signed redirect information in error messages.
            _errors.add(component)
        finally:
            _busy.discard(component)
            C.close_db()

    with _lock:
        if _busy:
            raise ValueError('busy')
        _busy.add(component)
        threading.Thread(target=install, name='ai-download', daemon=True).start()


def prepare(component, destination):
    """Only import or execute code unpacked from the verified, pinned assets."""
    manifest = files(component)
    archive = None if native.BUNDLED else ('opencv.whl' if component == 'vision' else 'runtime.gz')
    if not manifest or (archive and archive not in manifest):
        raise ValueError('unavailable')
    if not all(valid(root() / name, spec, full=True) for name, spec in manifest.items() if name != archive):
        raise ValueError('unavailable')
    if native.BUNDLED:
        return None if component == 'vision' else native.executable('llama-mtmd-cli')
    if component == 'vision':
        with _archive(root() / archive, manifest[archive]) as package, zipfile.ZipFile(package) as wheel:
            wheel.extractall(destination)
        sys.path.insert(0, str(destination))
        return
    runner = Path(destination) / 'llama-mtmd-cli'
    with _archive(root() / archive, manifest[archive]) as package:
        with gzip.GzipFile(fileobj=package, mode='rb') as src, runner.open('xb') as dest:
            shutil.copyfileobj(src, dest)
    with runner.open('rb') as f:
        if hashlib.file_digest(f,'sha256').hexdigest() != _RUNNER_SHA:
            raise ValueError('invalid binary')
    runner.chmod(0o500)
    return str(runner)
