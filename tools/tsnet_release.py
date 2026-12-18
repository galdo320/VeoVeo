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
from tempfile import TemporaryDirectory

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.privacy_git import check_history
from tools.privacy_guard import check_assets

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
    # Keep unexpected API responses and runner paths out of public logs.
    return subprocess.check_output(['gh', *args], stderr=subprocess.PIPE)


def inventory():
    # Never interpret an API error as an absent feed. Include drafts from
    # interrupted first publications, and paginate both releases and assets.
    result = gh('api', '--paginate', f'repos/{REPO}/releases?per_page=100',
                '--jq', f'.[] | select(.tag_name == "{TAG}") | [.id, .draft, .prerelease]').strip()
    if not result:
        return None, {}
    release_id, draft, preview = json.loads(result)
    if not preview:
        raise ValueError('Expected a dedicated component prerelease')
    pages = json.loads(gh('api', '--paginate', '--slurp',
                          f'repos/{REPO}/releases/{release_id}/assets?per_page=100'))
    assets = {}
    for page in pages:
        for row in page:
            # GitHub can leave an empty starter after an interrupted upload.
            if row['state'] == 'uploaded' and row['size'] > 0:
                assets[row['name']] = True
            elif row['state'] == 'starter' and row['size'] == 0:
                assets[row['name']] = False
            else:
                raise ValueError('Unexpected release asset state')
    return draft, assets


def download(name):
    return gh('release', 'download', TAG, '-R', REPO, '-p', name, '-O', '-')


def published(version, assets):
    # Recheck at publication too. An old rerun cannot roll back the channel,
    # even during the short gap left by a failed --clobber of channel.json.
    for name, uploaded in assets.items():
        match = re.fullmatch(r'VeoVeo-Tailscale-([0-9.]+)-(?:linux-amd64\.gz|Notices\.txt)', name)
        if uploaded and match and stable(match[1]) > stable(version):
            raise ValueError('A newer component has already been uploaded')
    if not assets.get(FEED):
        return None
    obj = json.loads(download(FEED))
    current = json.loads(base64.b64decode(obj['manifest'], validate=True))
    if stable(current['version']) > stable(version):
        raise ValueError('Refusing to roll back the component feed')
    return current


def check():
    release = json.loads(gh('api', 'repos/tailscale/tailscale/releases/latest'))
    if release['draft'] or release['prerelease'] or not release['tag_name'].startswith('v'):
        raise ValueError('Expected a published stable release')
    version = release['tag_name'][1:]
    baseline = re.search(r'^require tailscale.com v([\d.]+)$', Path('remote/go.mod').read_text(), re.M)[1]
    if stable(version) < stable(baseline):
        raise ValueError('Unexpected upstream rollback')
    draft, assets = inventory()
    current = published(version, assets)
    if (not draft and current and current['version'] == version
            and assets.get(files(version)[0].name) and assets.get(notice_name(version))):
        print('Already published', version)
        return
    with open(os.environ['GITHUB_OUTPUT'], 'a') as out:
        print('version=' + version, file=out)
    print('Testing Tailscale', version)


def files(version):
    stable(version)
    return (CANDIDATE / f'VeoVeo-Tailscale-{version}-linux-amd64.gz',
            CANDIDATE / 'VeoVeo-Tailscale-Notices.txt')


def notice_name(version):
    return f'VeoVeo-Tailscale-{version}-Notices.txt'


def candidate_files(version):
    binary, notices = files(version)
    if (CANDIDATE.is_symlink() or not CANDIDATE.is_dir()
            or set(CANDIDATE.iterdir()) != {binary, notices}
            or any(p.is_symlink() or not p.is_file() for p in (binary, notices))):
        raise ValueError('Unexpected candidate files')
    if not (0 < binary.stat().st_size <= 16 << 20 and 0 < notices.stat().st_size <= 4 << 20):
        raise ValueError('Unexpected candidate sizes')
    return binary, notices


def source_commit():
    sha = os.environ['GITHUB_SHA']
    if not re.fullmatch('[0-9a-f]{40}', sha):
        raise ValueError('Invalid manifest source')
    return sha


def manifest(version):
    binary, notices = candidate_files(version)
    check_assets((binary, notices))
    if MANIFEST.is_symlink():
        raise ValueError('Invalid manifest destination')
    with gzip.open(binary, 'rb') as source:
        raw = source.read((48 << 20) + 1)
    if len(raw) > 48 << 20 or not raw.startswith(b'\x7fELF\x02\x01') or raw[18:20] != b'\x3e\x00':
        raise ValueError('Expected Linux amd64')
    data = dict(component='veoveo-tsnet-linux-amd64', protocol=1, version=version,
                packed=sha256(binary.read_bytes()).hexdigest(), sha256=sha256(raw).hexdigest(),
                notices=sha256(notices.read_bytes()).hexdigest(), source=source_commit())
    MANIFEST.write_text(json.dumps(data, sort_keys=True) + '\n')


def publish(version):
    # Stage the exact release bytes privately. Inspect both the unencoded
    # signing inputs and the final envelope before any call to GitHub.
    source = source_commit()
    check_history(source)
    binary, notices = candidate_files(version)
    for path, limit in ((MANIFEST, 65536), (BUNDLE, 1 << 20)):
        if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= limit:
            raise ValueError('Unexpected signing input')
    with TemporaryDirectory() as temp:
        stage = Path(temp)
        archive = stage / binary.name
        license_file = stage / notice_name(version)
        feed = stage / FEED
        archive.write_bytes(binary.read_bytes())
        license_file.write_bytes(notices.read_bytes())
        manifest_file, bundle = stage / MANIFEST.name, stage / BUNDLE.name
        manifest_file.write_bytes(MANIFEST.read_bytes())
        bundle.write_bytes(BUNDLE.read_bytes())
        payload = {k: base64.b64encode(p.read_bytes()).decode('ascii')
                   for k, p in [('manifest', manifest_file), ('bundle', bundle)]}
        feed.write_text(json.dumps(payload) + '\n')
        check_assets((archive, license_file, manifest_file, bundle, feed))
        signed = json.loads(manifest_file.read_bytes())
        if (signed['version'] != version or signed['source'] != source
                or signed['packed'] != sha256(archive.read_bytes()).hexdigest()
                or signed['notices'] != sha256(license_file.read_bytes()).hexdigest()):
            raise ValueError('Candidate changed after signing')
        _publish(version, signed, archive, license_file, feed)


def _publish(version, signed, binary, license_file, feed):
    draft, assets = inventory()
    current = published(version, assets)
    same = current and current['version'] == version
    if same and any(signed[k] != current[k] for k in ('packed', 'sha256', 'notices')):
        raise ValueError('Published version has different digests')
    # Upload both immutable payloads before making the new pointer visible.
    if draft is None:
        gh('release', 'create', TAG, '-R', REPO, '--target', signed['source'],
           '--prerelease', '--latest=false', '--title', 'VeoVeo · Automatic Tailscale component feed',
           '--notes', 'Machine downloads for enabled VeoVeo recorders. For a new installation, '
           'use the [Synology installer](https://github.com/galdo320/VeoVeo#readme).')
    for path in (binary, license_file):
        if not assets.get(path.name):
            # Only empty, never-published starter assets may be replaced.
            flags = ['--clobber'] if path.name in assets else []
            gh('release', 'upload', TAG, '-R', REPO, *flags, str(path))
        if download(path.name) != path.read_bytes():
            raise ValueError('Immutable component differs')
    if not same:
        flags = ['--clobber'] if FEED in assets else []
        gh('release', 'upload', TAG, '-R', REPO, *flags, str(feed))
        if download(FEED) != feed.read_bytes():
            raise ValueError('Published feed differs')
    if draft:
        gh('release', 'edit', TAG, '-R', REPO, '--draft=false', '--latest=false')
    print('Verified the public component', version)


if __name__ == '__main__':
    try:
        if sys.argv[1] == 'check':
            check()
        else:
            {'manifest': manifest, 'publish': publish}[sys.argv[1]](os.environ['TSNET_VERSION'])
    except Exception as exc:
        # Parser exceptions can include extracted text or local paths.
        raise SystemExit(f'Component release stopped ({type(exc).__name__}).') from None
