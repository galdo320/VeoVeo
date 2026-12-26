"""Inspect native Mac downloads as bytes, without installing or executing them."""
from hashlib import sha256
import json
from pathlib import PurePosixPath
import plistlib
from tempfile import TemporaryFile
import zipfile

from macos.Scripts.audit_bundle import (EXECUTABLES, HERE, REVIEWS, fingerprints,
                                        release, require, review_payload, third_party_group)
from tools import privacy_guard as guard
from tools.privacy_archives import MAX_FILE, MIB

PREFIX = 'VeoVeo.app/Contents/'
MEDIA = ('ffmpeg-8.1.4.tar.xz', 'opus-1.6.1.tar.gz', 'pkgconf-2.5.1.tar.xz', 'nasm-2.16.03.tar.xz')


def _members(archive, restored, bundle):
    seen = set()
    available = 512 * MIB
    require(not archive.comment and 0 < len(archive.filelist) <= 2000, 'unexpected ZIP metadata')
    for member in archive.infolist():
        key = member.orig_filename
        require(key == member.filename and key.isascii() and key not in seen and
                not set(key.split('/')).intersection(('', '.', '..')) and
                not any(c in key for c in ('\\', ':', '!', '\x00')) and
                not PurePosixPath(key).is_absolute(), 'unexpected Mac path')
        seen.add(key)
        require(not member.extra and not member.comment and not member.flag_bits and
                member.compress_type == zipfile.ZIP_DEFLATED and
                member.file_size <= min(MAX_FILE, available), 'unexpected Mac ZIP entry')
        executable = bundle and key.startswith((PREFIX+'MacOS/', PREFIX+'Frameworks/'))
        expected = 0o100755 if executable else 0o100644
        require(member.external_attr >> 16 == expected, 'unexpected Mac file permissions')
        data = archive.read(member)
        require(len(data) == member.file_size, 'truncated Mac file')
        available -= len(data)
        # Regenerate exactly the format emitted by the audited archiver.
        # Detect hidden bytes, unlisted members and local-header metadata.
        info = zipfile.ZipInfo(key)
        info.create_system = 3
        info.external_attr = expected << 16
        restored.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)
        yield key, data


def _bundle(entries):
    required = {'Info.plist', '_CodeSignature/CodeResources', 'Resources/VeoVeo-Demo.html',
                'Resources/VeoVeo.icns', 'Resources/Wordmark.svg', 'Resources/Photopatio.jpg'}
    required.update('MacOS/'+name for name in EXECUTABLES)
    required.update('Resources/Service/'+f for f in release.runtime_files() if f.startswith(('web/', 'nvr/')))
    required.update('Resources/Service/'+f for f in ('benchmark.py', 'dvr.py', 'extensions.py', 'relay.yml'))
    manifests = {}
    terms = guard._machine_terms()
    for path, data in entries:
        key = path.removeprefix(PREFIX)
        require(path != key and (key in required or third_party_group(key)), 'unexpected Mac package file')
        required.discard(key)
        if key == 'Info.plist':
            info = plistlib.loads(data)
            require(info.get('CFBundleShortVersionString') == release.VERSION and
                    info.get('CFBundleVersion') == release.mac_build() and
                    info.get('CFBundleIdentifier') == 'com.veoveo.recorder.mac' and
                    info.get('CFBundleExecutable') == 'VeoVeo', 'unexpected Mac package identity')
        review_payload(key, data, manifests, terms)
    require(not required and fingerprints(manifests) == json.loads(REVIEWS.read_bytes()),
            'incomplete bundle or unreviewed Mac dependency')


def _sources(entries):
    deps = json.loads((HERE/'dependencies.json').read_bytes())
    expected = {'Media/downloads/'+name:deps[name][1] for name in MEDIA}
    for name, source in [('build-media.sh', 'build-media.sh'), ('README.md', 'MEDIA.md'),
                         ('ffmpeg-8.1.4-rtsp.patch', 'ffmpeg-8.1.4-rtsp.patch')]:
        body = (HERE/source).read_bytes()
        guard.inspect_source('macos/Scripts/'+source, body)
        expected['Media/'+name] = sha256(body).hexdigest()
    for path, data in entries:
        require(expected.pop(path, None) == sha256(data).hexdigest(), 'unreviewed media source')
    require(not expected, 'incomplete media sources')


def inspect_mac(path):
    bundle = path.name.endswith('-universal.zip')
    suffix = 'universal' if bundle else 'media-sources'
    require(path.name == f'VeoVeo-{release.VERSION}-macOS-{suffix}.zip' and
            0 < path.stat().st_size <= 256*MIB, 'unexpected Mac download')
    with path.open('rb') as stream, TemporaryFile() as clean:
        with zipfile.ZipFile(stream) as original, zipfile.ZipFile(clean, 'w') as restored:
            review = _bundle if bundle else _sources
            review(_members(original, restored, bundle))
        stream.seek(0)
        clean.seek(0)
        while data := stream.read(MIB):
            require(clean.read(len(data)) == data, 'unreviewed Mac ZIP bytes')
        require(not clean.read(1), 'incomplete Mac archive')
