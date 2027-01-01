"""Review the signed VeoVeo release offline. Only --publish contacts GitHub."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from nvr.ai_assets import _RUNNER as GEMMA_RUNTIME
from nvr import release_feed
from nvr.release_feed import asset_names
from nvr.writer_assets import PINS as WRITER_PINS, expand as verify_writer
from tools import build_github_release, release, synology_spk
from tools.downloads import INSTALLER_VERSION, asset_label, format_notes
from tools.privacy_archives import MAX_CONTAINER
from tools.privacy_git import check_history
from tools.privacy_guard import check_assets

REPO = 'galdo320/VeoVeo'
PIN = 'cba60f9dbf626463dd968e754eaaa20691e325cf6bab7219b836c2c65e4a17c5'
SUMS = 'SHA256SUMS.txt'
NOTES = 'notes.md'


class Blocked(ValueError):
    """Fixed messages safe to display without leaking private input."""


def writer_name(arch):
    """Name in a full kit release, independent of the runtime's pinned download."""
    if arch not in WRITER_PINS:
        raise Blocked('Unknown writer architecture.')
    return f'VeoVeo-Writer-{release.VERSION}-linux-{arch}.gz'


def inventory():
    version = release.VERSION
    app, sig, pem = asset_names(version)
    if not re.fullmatch(r'[0-9]{4}', synology_spk.BUILD):
        raise Blocked('Invalid Synology build number.')
    spk = f'VeoVeo-{version}-{synology_spk.BUILD}-x86_64.spk'
    files = [
        SUMS, app, sig, pem, spk, spk + '.sig', spk + '.sha256',
        'VeoVeo-Demo.html', 'VeoVeo-Synology-Setup.html', 'Verify-VeoVeo.html',
        f'VeoVeo-Synology-Sources-{version}.tar',
        f'VeoVeo-{version}-macOS-universal.zip',
        f'VeoVeo-{version}-macOS-media-sources.zip',
    ]
    for platform in ('Mac', 'Windows', 'Synology'):
        files.append(f'VeoVeo-{platform}-{version}.zip')
    for component in ('TSVerify', 'Tailscale', 'GemmaRuntime'):
        files.extend([f'VeoVeo-{component}-{version}-linux-amd64.gz', f'VeoVeo-{component}-Notices.txt'])
    files.append('VeoVeo-Writer-Notices.txt')
    files.extend(writer_name(arch) for arch in WRITER_PINS)
    return sorted(files), app, spk, pem


def _snapshot(source, target):
    # Copy bytes only. Do not bring along local resource forks or attributes.
    info = source.lstat()
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_CONTAINER:
        raise Blocked('Expected a non-empty regular release file.')
    digest = sha256()
    with source.open('rb') as src, target.open('xb') as dst:
        if not os.path.samestat(info, os.fstat(src.fileno())):
            raise Blocked('Release input changed while staging.')
        while chunk := src.read(1024 * 1024):
            if dst.tell() + len(chunk) > info.st_size:
                raise Blocked('Release input grew while staging.')
            digest.update(chunk)
            dst.write(chunk)
        if dst.tell() != info.st_size:
            raise Blocked('Incomplete release file.')
    return digest.hexdigest()


def _run(*command, cwd=ROOT):
    result = subprocess.run(command, cwd=cwd, check=True, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            env=dict(os.environ, GH_HOST='github.com', GH_PROMPT_DISABLED='1',
                                     GIT_NO_LAZY_FETCH='1', GIT_OPTIONAL_LOCKS='0'))
    return result.stdout.strip()


def _integrity(stage, hashes, app, spk, pem):
    def line(name):
        return f'{hashes[name]}  {name}\n'.encode('ascii')

    # Compare exact bytes so omissions, duplicates, paths and comments all fail.
    expected = b''.join(line(name) for name in sorted(hashes) if name != SUMS)
    if hashes[SUMS] != sha256(expected).hexdigest() or hashes[spk + '.sha256'] != sha256(line(spk)).hexdigest():
        raise Blocked('Release checksums do not match.')
    if hashes[pem] != PIN:
        raise Blocked('Unexpected public signing key.')
    runtime = f'VeoVeo-GemmaRuntime-{release.VERSION}-linux-amd64.gz'
    if hashes.get(runtime) != GEMMA_RUNTIME[2] or (stage/runtime).stat().st_size != GEMMA_RUNTIME[1]:
        raise Blocked('Gemma runtime does not match the verified downloader.')
    for arch, (size, digest, _, _) in WRITER_PINS.items():
        name = writer_name(arch)
        if hashes.get(name) != digest or (stage/name).stat().st_size != size:
            raise Blocked('RTSP writer does not match the verified downloader.')
        try:
            verify_writer((stage/name).read_bytes(), arch)
        except (OSError, ValueError, EOFError):
            raise Blocked('Unexpected RTSP writer contents.') from None
    for payload in (app, spk):
        if (stage / (payload + '.sig')).stat().st_size != 384:
            raise Blocked('Invalid signature size.')
        _run('openssl', 'dgst', '-sha256', '-verify', pem, '-signature', payload + '.sig',
             payload, cwd=stage)


def _verified_run(head):
    base = f'repos/{REPO}/actions'
    endpoint = f'{base}/workflows/verify.yml/runs?event=push&head_sha={head}&per_page=1'
    runs = json.loads(_run('gh', 'api', endpoint))['workflow_runs']
    if (not runs or runs[0]['head_sha'] != head or runs[0]['conclusion'] != 'success'
            or not isinstance(runs[0]['id'], int)):
        raise Blocked('Wait for Verify VeoVeo to pass on this commit.')
    jobs = json.loads(_run('gh', 'api', f"{base}/runs/{runs[0]['id']}/jobs?filter=latest"))['jobs']
    if not any(job['name'] == 'privacy' and job['conclusion'] == 'success' for job in jobs):
        raise Blocked('The GitHub privacy check is missing or did not pass.')


def _publish(stage, names, *, recorder_only=False):
    tag = 'v' + release.VERSION
    ref = 'refs/tags/' + tag

    def git(*args):
        return _run('git', '--no-replace-objects', *args)

    if git('status', '--porcelain=v1', '--untracked-files=all', '--ignore-submodules=none'):
        raise Blocked('Publish from a clean committed checkout.')
    head = git('rev-parse', '--verify', 'HEAD')
    oid = git('rev-parse', '--verify', ref)
    if not re.fullmatch(rb'[0-9a-f]{40}', oid) or git('rev-parse', '--verify', oid.decode() + '^{commit}') != head:
        raise Blocked('Local release tag does not point to HEAD.')
    # Check the exact object, including any annotated tag message and tagger.
    check_history(oid.decode())
    remote = _run('gh', 'api', f'repos/{REPO}/git/ref/tags/{tag}', '--jq', '.object.sha')
    if remote != oid:
        raise Blocked('The remote release tag differs from the checked tag.')
    _verified_run(head.decode())
    # gh splits file#label locally. Keep the checked names for old updaters and direct URLs.
    uploads = [f'{name}#{asset_label(name, release.VERSION)}' for name in names]
    title = 'Recorder update' if recorder_only else 'Release notes and update files'
    _run('gh', 'release', 'create', tag, '-R', REPO, '--verify-tag', '--prerelease',
         '--latest=false', '--title', f'VeoVeo {release.VERSION} · {title}',
         '--notes-file', NOTES, *uploads, cwd=stage)


def verify_published_update():
    """Check a published recorder using the updater's trust and extraction rules."""
    version = release.VERSION
    app, sig, _ = asset_names(version)
    url = f'https://github.com/{REPO}/releases/download/v{version}/'
    key = release_feed.check_key(REPO, PIN, version)
    signature = release_feed._fetch(url + sig, 1024)
    payload = release_feed._fetch(url + app, release_feed.MAX_ARCHIVE)
    with TemporaryDirectory() as tmp:
        stage = Path(tmp)
        release_feed._verify(payload, signature, key, stage)
        # Different build hosts may use different versions of zlib.
        def files(data, directory):
            release_feed.unpack(data, version, directory)
            return {p.relative_to(directory): sha256(p.read_bytes()).digest()
                    for p in directory.rglob('*') if p.is_file()}

        if files(payload, stage / 'published') != files(build_github_release._package(ROOT, version), stage / 'source'):
            raise Blocked('Published recorder differs from the release source.')
    print(f'Verified signed VeoVeo {version} recorder files.')


def review_update(assets, notes, *, publish=False):
    """Only the three updater assets, signed from this exact source tree."""
    names = asset_names(release.VERSION)
    app, sig, pem = names
    if assets.is_symlink() or not assets.is_dir() or sorted(p.name for p in assets.iterdir()) != sorted(names):
        raise Blocked('Expected only the application, signature and public key.')
    check_history('HEAD')
    with TemporaryDirectory() as tmp:
        stage = Path(tmp)
        _snapshot(notes, stage / NOTES)
        page = stage / NOTES
        intro = ('**Existing recorders** · Open **Settings → Updates** in VeoVeo. '
                 'Recording pauses briefly during installation.\n\n'
                 f'**New recorder** · [Choose an installer](https://github.com/{REPO}/releases/tag/'
                 f'v{INSTALLER_VERSION}-downloads). The files below are for the automatic updater.\n\n')
        if page.stat().st_size + len(intro.encode()) > 125000:
            raise Blocked('Release notes are too large.')
        page.write_text(intro + page.read_text(encoding='utf-8'), encoding='utf-8', newline='\n')
        hashes = {name: _snapshot(assets / name, stage / name) for name in names}
        if hashes[pem] != PIN or (stage / sig).stat().st_size != 384:
            raise Blocked('Unexpected signing key or signature size.')
        _run('openssl', 'dgst', '-sha256', '-verify', pem, '-signature', sig, app, cwd=stage)
        if hashes[app] != sha256(build_github_release._package(ROOT, release.VERSION)).hexdigest():
            raise Blocked('Recorder package differs from the source tree.')
        check_assets([stage / name for name in [NOTES, *names]])
        if publish:
            _publish(stage, names, recorder_only=True)


def review(assets, notes, *, publish=False):
    names, app, spk, pem = inventory()
    if assets.is_symlink() or not assets.is_dir() or sorted(p.name for p in assets.iterdir()) != names:
        raise Blocked('Expected exactly the release files for this version and build.')
    check_history('HEAD')
    with TemporaryDirectory() as tmp:
        stage = Path(tmp)
        _snapshot(notes, stage / NOTES)
        # Check exactly the bytes that will serve as the public release page.
        page = stage / NOTES
        if page.stat().st_size > 125000:
            raise Blocked('Release notes are too large.')
        content = format_notes(page.read_bytes().decode('utf-8'), release.VERSION, spk)
        if len(content.encode('utf-8')) > 125000:
            raise Blocked('Release notes are too large.')
        page.write_bytes(content.encode('utf-8'))
        hashes = {name: _snapshot(assets / name, stage / name) for name in names}
        _integrity(stage, hashes, app, spk, pem)
        check_assets([stage / name for name in [NOTES, *names]])
        if publish:
            _publish(stage, names)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Blocked('Invalid command line. Use --help for usage.')


def main(argv=None):
    cli = _Parser(prog='publish_release.py', description=__doc__, allow_abbrev=False)
    cli.add_argument('--assets', type=Path, required=True, help='Folder containing only the final release assets')
    cli.add_argument('--notes', type=Path, required=True, help='Public release notes outside the assets folder')
    cli.add_argument('--publish', action='store_true', help='Create a prerelease for the matching pushed tag')
    cli.add_argument('--recorder-only', action='store_true', help='Review only a signed dashboard update')
    try:
        args = cli.parse_args(argv)
        action = review_update if args.recorder_only else review
        action(args.assets, args.notes, publish=args.publish)
    except Blocked as exc:
        print('VeoVeo stopped:', exc, file=sys.stderr)
    except Exception:
        print('VeoVeo stopped. Privacy review, verification or publication failed.', file=sys.stderr)
    else:
        print('VeoVeo prerelease created.' if args.publish else 'VeoVeo offline checks passed. Nothing published.')
        return 0
    return 1


if __name__ == '__main__':
    sys.exit(main())
