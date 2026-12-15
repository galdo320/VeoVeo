"""Fetch signed application releases from a pinned, public GitHub source."""
import ast
import hashlib
from http.client import HTTPException
from io import BytesIO
import json
import os
from pathlib import Path
import re
import stat
import subprocess
from tempfile import TemporaryDirectory
import urllib.error
import urllib.request
from urllib.parse import urlsplit
import zipfile
import zlib


RUNTIME = 2
PART = r'(?:0|[1-9][0-9]{0,5})'
VERSION_PATTERN = re.compile(fr'{PART}\.{PART}\.{PART}')
MAX_ARCHIVE = 16 * 1024 * 1024
MAX_EXPANDED = 48 * 1024 * 1024
MAX_FILE = 8 * 1024 * 1024
MAX_ENTRIES = 256
REQUIRED_FILES = {
    'web/realtime.js', 'web/first-run.js', 'nvr/upgrade_data.py', 'nvr/first_run.py', 'nvr/realtime.py',
    'web/layouts.js', 'web/filmstrip.js', 'web/zoom.js', 'web/mobile.css',
    'manifest.json', 'nvr/__init__.py', 'nvr/api.py', 'nvr/common.py',
    'nvr/main.py', 'nvr/record.py', 'nvr/storage.py', 'nvr/motion.py',
    'nvr/discovery.py', 'nvr/update_client.py', 'web/index.html', 'web/core.js',
    'nvr/clock.py', 'web/clock.js', 'web/zoom.js', 'web/live.js', 'web/live-grid.css',
    'web/start.js', 'web/updates.js', 'web/updates.css', 'web/style.css',
    'web/export.js', 'web/views.js', 'web/setup.js', 'web/icons.js', 'web/vendor/hls.light.min.js',
}
BOOTSTRAP = {'nvr/supervisor.py', 'nvr/updater.py', 'nvr/release_feed.py'}
ASSET_HOSTS = {
    'release-assets.githubusercontent.com', 'objects.githubusercontent.com',
    'github-releases.githubusercontent.com', 'objects-origin.githubusercontent.com',
}


class FeedError(Exception):
    """A fixed code suitable for display via a translated client message."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _repo(value):
    if not isinstance(value, str):
        raise FeedError('invalid_source')
    value = value.strip()
    if (not re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?/[A-Za-z0-9._-]{1,100}', value)
            or value.lower().endswith(('/.', '/..', '.git'))):
        raise FeedError('invalid_source')
    return value


def validate_source(repo, fingerprint):
    """Normalize a repository slug and SHA-256 of the exact public PEM bytes."""
    if not isinstance(fingerprint, str):
        raise FeedError('invalid_source')
    pin = fingerprint.strip().lower()
    if not re.fullmatch(r'[0-9a-f]{64}|(?:[0-9a-f]{2}:){31}[0-9a-f]{2}', pin):
        raise FeedError('invalid_source')
    return _repo(repo), pin.replace(':', '')


def asset_names(version):
    if not isinstance(version, str) or not VERSION_PATTERN.fullmatch(version):
        raise FeedError('invalid_release')
    base = 'VeoVeo-App-' + version
    return base + '.zip', base + '.zip.sig', base + '.pub.pem'


class _AssetRedirect(urllib.request.HTTPRedirectHandler):
    """Only release downloads may redirect, and only to GitHub's asset hosts."""

    max_redirections = 3

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if req.host == 'api.github.com' or target.scheme != 'https' or target.netloc not in ASSET_HOSTS:
            raise FeedError('invalid_release')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _fetch(url, limit, *, metadata=False):
    request = urllib.request.Request(url, headers={
        'User-Agent': 'VeoVeo-updater/1',
        'Accept': 'application/vnd.github+json' if metadata else 'application/octet-stream',
    })
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _AssetRedirect())
        with opener.open(request, timeout=15) as response:
            data = response.read(limit + 1)
            if (response.status != 200 or not 0 < len(data) <= limit
                    or int(response.headers.get('Content-Length', len(data))) != len(data)):
                raise FeedError('invalid_release')
            return data
    except urllib.error.HTTPError as exc:
        exc.close()
        if exc.code == 404:
            raise FeedError('no_release' if metadata else 'invalid_release') from None
        raise FeedError('unavailable') from None
    except (OSError, HTTPException, ValueError):
        raise FeedError('unavailable') from None


def channel():
    name = os.environ.get('VEO_CHANNEL', 'stable')
    if name not in ('preview', 'stable'):
        raise FeedError('invalid_source')
    return name


def _candidate(row, preview):
    tag = row['tag_name']
    if (row['draft'] is not False or type(row['prerelease']) is not bool
            or (row['prerelease'] and not preview)
            or not isinstance(tag, str) or not tag.startswith('v')
            or not VERSION_PATTERN.fullmatch(tag[1:])):
        return None
    return tag[1:]


def check(repo):
    """The preview channel also sees previews. Download paths still come from validated tags."""
    repo = _repo(repo)
    preview = channel() == 'preview'
    endpoint = '?per_page=30' if preview else '/latest'
    data = _fetch(f'https://api.github.com/repos/{repo}/releases{endpoint}', 2 * 1024 * 1024, metadata=True)
    try:
        payload = json.loads(data)
        rows = payload if preview else [payload]
        if not isinstance(rows, list):
            raise FeedError('invalid_release')
        versions = {}
        for row in rows:
            v = _candidate(row, preview)
            if not v:
                continue
            values = tuple(map(int, v.split('.')))
            if preview and values < (0, 8, 0):
                continue
            versions[values] = (v, row)
        if not versions:
            raise FeedError('no_release' if preview else 'invalid_release')
        version, info = versions[max(versions)]
        names = [a['name'] for a in info['assets'] if a['state'] == 'uploaded']
        if any(names.count(name) != 1 for name in asset_names(version)):
            raise FeedError('invalid_release')
    except (KeyError, TypeError, ValueError, RecursionError):
        raise FeedError('invalid_release') from None
    return {'version': version, 'url': f'https://github.com/{repo}/releases/tag/v{version}'}


def allowed_file(name):
    if name in BOOTSTRAP:
        return False
    return bool(re.fullmatch(
        r'nvr/[a-zA-Z_][a-zA-Z0-9_]*\.py'
        r'|web/(?:demo/|vendor/)?[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}'
        r'\.(?:js|css|html|svg|png|jpg|woff2|webmanifest|txt)', name))


def api_version(data):
    """Read the literal version without importing application code."""
    versions = [node.value.value for node in ast.parse(data).body
                if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
                and any(isinstance(t, ast.Name) and t.id == 'VERSION' for t in node.targets)]
    if len(versions) != 1 or not isinstance(versions[0], str) or not VERSION_PATTERN.fullmatch(versions[0]):
        raise FeedError('invalid_release')
    return versions[0]


def check_key(repo, fingerprint, version):
    """Confirm the publisher key before saving the administrator's pin."""
    repo, pin = validate_source(repo, fingerprint)
    _, _, pem = asset_names(version)
    key = _fetch(f'https://github.com/{repo}/releases/download/v{version}/{pem}', 8192)
    if hashlib.sha256(key).hexdigest() != pin:
        raise FeedError('untrusted_key')
    return key


def _verify(payload, signature, public_key, workspace):
    if len(signature) not in (256, 384, 512):
        raise FeedError('bad_signature')
    keyfile = workspace / 'public.pem'
    sigfile = workspace / 'signature'
    keyfile.write_bytes(public_key)
    sigfile.write_bytes(signature)
    try:
        result = subprocess.run(
            ['openssl', 'dgst', '-sha256', '-verify', str(keyfile), '-signature', str(sigfile)],
            input=payload, capture_output=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        raise FeedError('verification_unavailable') from None
    if result.returncode != 0:
        raise FeedError('bad_signature')


def unpack(payload, version, target):
    """Validate a signed package and write only runtime files to a private directory."""
    try:
        if len(payload) > MAX_ARCHIVE:
            raise FeedError('invalid_release')
        with zipfile.ZipFile(BytesIO(payload)) as package:
            entries = package.infolist()
            if (len(entries) > MAX_ENTRIES
                    or sum(e.file_size for e in entries) > MAX_EXPANDED
                    or len({e.filename.lower() for e in entries}) != len(entries)
                    or not REQUIRED_FILES.issubset(package.namelist())):
                raise FeedError('invalid_release')
            for entry in entries:
                if (entry.orig_filename != entry.filename
                        or entry.filename != 'manifest.json' and not allowed_file(entry.filename)
                        or stat.S_IFMT(entry.external_attr >> 16) not in (0, stat.S_IFREG)
                        or entry.compress_type not in (zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED)
                        or entry.flag_bits & 1 or not 0 <= entry.file_size <= MAX_FILE):
                    raise FeedError('invalid_release')
            manifest = json.loads(package.read('manifest.json'))
            if not isinstance(manifest, dict) or manifest.get('version') != version:
                raise FeedError('invalid_release')
            if (type(manifest.get('runtime')) is not int or manifest['runtime'] != RUNTIME
                    or type(manifest.get('format')) is not int or manifest['format'] != 1):
                raise FeedError('incompatible')
            if api_version(package.read('nvr/api.py')) != version:
                raise FeedError('invalid_release')
            for entry in entries:
                if entry.filename == 'manifest.json':
                    continue
                data = package.read(entry)
                if len(data) != entry.file_size:
                    raise FeedError('invalid_release')
                if entry.filename.endswith('.py'):
                    compile(data, entry.filename, 'exec')
                path = target / entry.filename
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open('xb') as stream:
                    stream.write(data)
    except (zipfile.BadZipFile, zlib.error, EOFError, SyntaxError, ValueError, TypeError,
            RecursionError, RuntimeError, OverflowError, NotImplementedError):
        raise FeedError('invalid_release') from None


def stage(repo, fingerprint, version, destination):
    """Verify and stage the exact confirmed version. Never modify an active tree."""
    repo, pin = validate_source(repo, fingerprint)
    package, sig, _ = asset_names(version)
    if check(repo)['version'] != version:
        raise FeedError('version_changed')
    # Construct every URL locally. No API response field supplies a URL or path.
    base = f'https://github.com/{repo}/releases/download/v{version}/'
    destination = Path(destination)
    try:
        if destination.exists() or destination.is_symlink():
            raise FeedError('storage_error')
        with TemporaryDirectory(dir=destination.parent, prefix='.stage-') as directory:
            workspace = Path(directory)
            key = check_key(repo, pin, version)
            signature = _fetch(base + sig, 1024)
            payload = _fetch(base + package, MAX_ARCHIVE)
            _verify(payload, signature, key, workspace)
            target = workspace / 'app'
            unpack(payload, version, target)
            target.rename(destination)
    except OSError:
        raise FeedError('storage_error') from None
