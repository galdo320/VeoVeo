"""Publish a tested component independently of the signed VeoVeo app."""
import base64
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys

REPO = 'galdo320/VeoVeo'
TAG = 'tsnet-stable-1'
FEED = 'channel.json'
MANIFEST = Path('manifest.json')
BUNDLE = Path('bundle.json')
CANDIDATE = Path('candidate')


def stable(version):
    if not re.fullmatch(r'1\.(?:0|[1-9]\d{0,4})\.(?:0|[1-9]\d{0,4})', version, re.ASCII):
        raise ValueError('Expected a stable Tailscale release')
    values = tuple(map(int, version.split('.')))
    if values[1] % 2:
        raise ValueError('Development series')
    return values


def gh(*args):
    return subprocess.check_output(['gh', *args])


def check():
    release = json.loads(gh('api', 'repos/tailscale/tailscale/releases/latest'))
    if release['draft'] or release['prerelease'] or not release['tag_name'].startswith('v'):
        raise ValueError('Expected a published stable release')
    version = release['tag_name'][1:]
    baseline = re.search(r'^require tailscale.com v([\d.]+)$', Path('remote/go.mod').read_text(), re.M)[1]
    if stable(version) < stable(baseline):
        raise ValueError('Unexpected upstream rollback')
    tags = json.loads(gh('release', 'list', '-R', REPO, '--limit', '200', '--json', 'tagName'))
    if any(row['tagName'] == TAG for row in tags):
        raw = gh('release', 'download', TAG, '-R', REPO, '-p', FEED, '-O', '-')
        current = json.loads(base64.b64decode(json.loads(raw)['manifest'], validate=True))['version']
        if stable(version) <= stable(current):
            print('Already published', current)
            return
    with open(os.environ['GITHUB_OUTPUT'], 'a') as out:
        print('version=' + version, file=out)
    print('Testing Tailscale', version)


def files(version):
    stable(version)
    return (CANDIDATE / f'VeoVeo-Tailscale-{version}-linux-amd64.gz',
            CANDIDATE / 'VeoVeo-Tailscale-Notices.txt')


def manifest(version):
    binary, notices = files(version)
    if set(CANDIDATE.iterdir()) != {binary, notices} or any(
            p.is_symlink() or not p.is_file() for p in (binary, notices)):
        raise ValueError('Unexpected candidate files')
    if not (0 < binary.stat().st_size <= 16 << 20 and 0 < notices.stat().st_size <= 4 << 20):
        raise ValueError('Unexpected candidate sizes')
    with gzip.open(binary, 'rb') as source:
        raw = source.read((48 << 20) + 1)
    if len(raw) > 48 << 20 or not raw.startswith(b'\x7fELF\x02\x01') or raw[18:20] != b'\x3e\x00':
        raise ValueError('Expected Linux amd64')
    data = dict(component='veoveo-tsnet-linux-amd64', protocol=1, version=version,
                packed=sha256(binary.read_bytes()).hexdigest(), sha256=sha256(raw).hexdigest(),
                notices=sha256(notices.read_bytes()).hexdigest(), source=os.environ['GITHUB_SHA'])
    MANIFEST.write_text(json.dumps(data, sort_keys=True) + '\n')


def publish(version):
    binary, notices = files(version)
    license_file = notices.with_name('VeoVeo-Tailscale-' + version + '-Notices.txt')
    notices.rename(license_file)
    payload = {k: base64.b64encode(p.read_bytes()).decode('ascii')
               for k, p in [('manifest', MANIFEST), ('bundle', BUNDLE)]}
    Path(FEED).write_text(json.dumps(payload) + '\n')
    # Upload both immutable payloads before making the new pointer visible.
    tags = json.loads(gh('release', 'list', '-R', REPO, '--limit', '200', '--json', 'tagName'))
    if not any(row['tagName'] == TAG for row in tags):
        gh('release', 'create', TAG, '-R', REPO, '--target', os.environ['GITHUB_SHA'],
           '--prerelease', '--latest=false', '--title', 'VeoVeo · Automatic Tailscale component feed',
           '--notes', 'Machine downloads for enabled VeoVeo recorders. For a new installation, '
           'use the [Synology installer](https://github.com/galdo320/VeoVeo#readme).',
           str(binary), str(license_file), FEED)
    else:
        gh('release', 'upload', TAG, '-R', REPO, '--clobber', str(binary), str(license_file))
        gh('release', 'upload', TAG, '-R', REPO, '--clobber', FEED)
    for path in (binary, license_file, Path(FEED)):
        if gh('release', 'download', TAG, '-R', REPO, '-p', path.name, '-O', '-') != path.read_bytes():
            raise ValueError('Public download differs')
    print('Verified the public component', version)


if __name__ == '__main__':
    if sys.argv[1] == 'check':
        check()
    else:
        {'manifest': manifest, 'publish': publish}[sys.argv[1]](os.environ['TSNET_VERSION'])
