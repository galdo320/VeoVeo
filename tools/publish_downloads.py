"""Create an installer-only preview from an existing verified recorder release."""
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools import publish_release as gate
from tools.downloads import INSTALLER_BUILD, INSTALLER_VERSION, asset_label

REPO = gate.REPO
URL = f'https://github.com/{REPO}'
API = f'repos/{REPO}'
VERSION = INSTALLER_VERSION
TAG = f'v{VERSION}-downloads'
SOURCE = f'v{VERSION}'
TITLE = f'VeoVeo {VERSION} · Downloads'


def installers():
    """The first name is used by the signed distribution. The second is the user download."""
    spk = f'VeoVeo-{VERSION}-{INSTALLER_BUILD}-x86_64.spk'
    return (
        ('Synology', spk, f'VeoVeo-{VERSION}-Synology.spk', 'x86-64 NAS with Container Manager'),
        ('Mac', f'VeoVeo-{VERSION}-macOS-universal.zip', f'VeoVeo-{VERSION}-macOS.zip', 'Intel or Apple silicon'),
        ('Windows', f'VeoVeo-Windows-{VERSION}.zip', f'VeoVeo-{VERSION}-Windows-Docker.zip', 'Docker Desktop'),
    )


def page():
    rows = [
        '**Choose one installer for your recorder.** If you already use the Synology package, '
        'open **Settings → Updates** in VeoVeo.',
        '',
        '| Device | Download | Requirements |',
        '| --- | --- | --- |',
    ]
    for platform, name, filename, hint in installers():
        link = f'{URL}/releases/download/{TAG}/{filename}'
        rows.append(f'| **{platform}** | [{asset_label(name, VERSION)}]({link}) | {hint} |')
    return '\n'.join(rows + [
        '',
        'The Mac preview is signed locally and has not been notarized by Apple. '
        'The two source archives below are for developers.',
        '',
        f'[Installation guide]({URL}/blob/main/docs/INSTALL.md) · '
        f'[Release notes and verification files]({URL}/releases/tag/{SOURCE})',
    ])


def require(condition, reason):
    if not condition:
        raise gate.Blocked(reason)


def prepare(assets, stage):
    require(assets.is_dir() and not assets.is_symlink(), 'Choose the original release directory.')
    notes = stage / 'downloads.md'
    notes.write_text(page(), encoding='utf-8')
    rows = installers()
    hashes = {src: gate._snapshot(assets / src, stage / src) for _, src, _, _ in rows}
    # Use the original names for the platform-specific archive checks.
    gate.check_assets([notes, *(stage / name for name in hashes)])
    spk = rows[0][1]
    pem = gate.asset_names(VERSION)[2]
    require(gate._snapshot(assets / pem, stage / pem) == gate.PIN, 'Unexpected signing key.')
    gate._snapshot(assets / (spk + '.sig'), stage / (spk + '.sig'))
    gate._run('openssl', 'dgst', '-sha256', '-verify', pem, '-signature', spk + '.sig', spk, cwd=stage)
    for _, name, filename, _ in rows:
        (stage / name).rename(stage / filename)
    return hashes


def api(path):
    return json.loads(gate._run('gh', 'api', f'{API}/{path}'))


def check_files(info, hashes, *, aliases):
    expected = {alias if aliases else original: original for _, original, alias, _ in installers()}
    require(set(hashes) == set(expected.values()), 'Incomplete installer set.')
    rows = info['assets']
    seen = {a['name']: a for a in rows}
    require(len(seen) == len(rows), 'Duplicate download names.')
    if aliases:
        require(set(seen) == set(expected), 'Unexpected download in the installer release.')
    for filename, src in expected.items():
        item = seen.get(filename)
        require(item and item['state'] == 'uploaded' and item['digest'] == 'sha256:' + hashes[src],
                'An installer differs from the verified release.')
        if aliases:
            require(item['label'] == asset_label(src, VERSION), 'Unexpected installer label.')


def check_source(hashes):
    info = api(f'releases/tags/{SOURCE}')
    require(info['tag_name'] == SOURCE and info['prerelease'] and not info['draft'],
            'Publish the verified recorder preview first.')
    check_files(info, hashes, aliases=False)
    commit = api(f'commits/{SOURCE}')['sha']
    require(re.fullmatch('[0-9a-f]{40}', commit), 'Invalid release commit.')
    local = gate._run('git', '--no-replace-objects', 'rev-parse', '--verify',
                      'refs/tags/' + SOURCE + '^{commit}').decode()
    require(local == commit, 'The source tag differs from the local release.')
    gate.check_history(commit)
    gate._verified_run(commit)
    return commit


def check_page(info, commit, hashes, *, draft):
    require(info['draft'] is draft and info['prerelease'] and info['tag_name'] == TAG and
            info['target_commitish'] == commit and info['name'] == TITLE and
            info['body'].replace('\r\n', '\n').strip() == page().strip(),
            'Unexpected download page or commit.')
    check_files(info, hashes, aliases=True)


def publish(stage, hashes):
    commit = check_source(hashes)
    stable = api('releases/latest')['id']
    require(not gate._run('git', 'ls-remote', URL + '.git', 'refs/tags/' + TAG),
            'The downloads tag already exists. Existing releases will not be replaced.')
    pages = api('releases?per_page=100')
    require(not any(r['tag_name'] == TAG for r in pages), 'The download release already exists.')
    uploads = [f'{filename}#{asset_label(original, VERSION)}' for _, original, filename, _ in installers()]
    gate._run('gh', 'release', 'create', TAG, '-R', REPO, '--target', commit, '--draft',
              '--prerelease', '--latest=false', '--title', TITLE, '--notes-file', 'downloads.md',
              *uploads, cwd=stage)
    drafts = [r for r in api('releases?per_page=100') if r['tag_name'] == TAG]
    require(len(drafts) == 1, 'Could not identify the installer draft.')
    draft = drafts[0]
    check_page(draft, commit, hashes, draft=True)
    release_id = draft['id']
    require(type(release_id) is int and release_id > 0, 'Invalid draft ID.')
    result = json.loads(gate._run('gh', 'api', f'{API}/releases/{release_id}', '--method', 'PATCH',
                                  '-F', 'draft=false', '-F', 'prerelease=true', '-f', 'make_latest=false'))
    check_page(result, commit, hashes, draft=False)
    require(api(f'commits/{TAG}')['sha'] == commit and api('releases/latest')['id'] == stable,
            'Check the published source and the stable update channel.')
    print(f'{URL}/releases/tag/{TAG}')


def main(argv=None):
    parser = gate._Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--assets', type=Path, required=True)
    parser.add_argument('--publish', action='store_true', help='Create a new installer-only preview on GitHub')
    args = parser.parse_args(argv)
    try:
        with TemporaryDirectory() as temp:
            stage = Path(temp)
            hashes = prepare(args.assets, stage)
            if args.publish:
                publish(stage, hashes)
            else:
                print('Reviewed the three installers. Nothing published.')
    except gate.Blocked as error:
        sys.exit(str(error))
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, RuntimeError):
        sys.exit('Download release verification stopped. Check the source release and any existing draft.')


if __name__ == '__main__':
    main()
