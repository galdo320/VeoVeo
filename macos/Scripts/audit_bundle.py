"""Offline gate for local macOS builds. No user data in the reports."""
import argparse
import hashlib
import json
from pathlib import Path
import plistlib
import re
import subprocess as sp
import sys
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from tools import privacy_guard as guard, release

REVIEWS = HERE / 'reviewed.json'
EXECUTABLES = {'VeoVeo', 'VeoVeoCore', 'llama-mtmd-cli', 'mediamtx', 'ffmpeg', 'ffprobe'}
REMOTES = {'ffmpeg', 'ffprobe', 'llama-mtmd-cli', 'mediamtx'}
MACH_ARCHS = {'x86_64', 'arm64'}


def require(condition, reason):
    if not condition:
        raise guard.Finding(reason)


def command(*cmd):
    return sp.check_output(cmd, stderr=sp.DEVNULL, text=True)


def binaries(items, lib):
    # otool accepts several images at once. Check both slices, not just the
    # architecture hosting this build, and reject extra search directories.
    names = {f.name for f in lib.iterdir()}
    loads = command('/usr/bin/otool', '-arch', 'all', '-l', *items)
    headers = re.findall(r'^.* \(architecture (.+?)\):$', loads, re.M)
    require(len(headers) == len(items)*2 and set(headers) == MACH_ARCHS, 'architecture mismatch')
    require(all(headers.count(a) == len(items) for a in MACH_ARCHS), 'missing CPU slice')
    versions = re.findall(r'^\s+cmd LC_(?:BUILD_VERSION|VERSION_MIN_MACOSX)\s+cmdsize \d+'
                          r'(?:\s+platform \S+)?\s+(?:minos|version) (\d+)\.(\d+)', loads, re.M)
    require(len(versions) == len(items)*2, 'missing deployment target')
    require(all((int(a), int(b)) <= (12, 0) for a,b in versions), 'requires newer macOS')
    for value in re.findall(r'^\s+name (.*?) \(offset ', loads, re.M):
        if value.startswith(('/System/Library/', '/usr/lib/')):
            continue
        head, sep, basename = value.partition('/')
        require(sep and head in ('@loader_path', '@rpath') and basename in names, 'external binary link')
    for search in re.findall(r'^\s+path (.*?) \(offset ', loads, re.M):
        require(search.rstrip('/') in {'@executable_path/../Frameworks', '@loader_path', '/usr/lib/swift'},
                'unexpected search path')


def local_source(relative):
    if relative.startswith('Resources/Service/'):
        key = relative.removeprefix('Resources/Service/')
        if key.startswith(('web/', 'nvr/')):
            return ROOT/key
        return ROOT/'macos/Service'/key
    fixed = {
        'Resources/VeoVeo.icns': 'macos/Resources/VeoVeo.icns',
        'Resources/Wordmark.svg': 'web/veoveo.svg',
        'Resources/Photopatio.jpg': 'web/demo/patio.jpg',
    }
    if relative in fixed:
        return ROOT/fixed[relative]
    return None


def third_party_group(key):
    if key.startswith('Resources/Python/') and key.endswith('.py'):
        return 'interpreter-files'
    if key.startswith('Resources/Notices/') and key.endswith('.txt'):
        return 'notices'
    if key == 'Resources/cacert.pem':
        return 'certificates'
    if key.startswith('Frameworks/') and key.endswith(('.so', '.dylib')):
        return 'libraries'
    if key.startswith('MacOS/') and key.split('/', 1)[1] in REMOTES:
        return key.split('/', 1)[1]
    if re.fullmatch(r'Resources/Trial/[0-3]\.mp4', key):
        return 'synthetic-charts'
    return None


def fingerprints(manifests):
    return {group:hashlib.sha256(json.dumps(content,sort_keys=True).encode()).hexdigest()
            for group,content in manifests.items()}


def review_payload(key, data, manifests, terms):
    group = third_party_group(key)
    if group in ('synthetic-charts','certificates'):
        guard.inspect_text('filename',key.encode())
    else:
        guard._name(key)
    low = data.lower()
    require(not any(x in low for x in (b'/'+b'users/', b'/var/'+b'folders/', b'/private/'+b'tmp/',
                                           b'/opt/'+b'homebrew/', b'./docu'+b'ments/',
                                           b'/.'+b'codex/')),
            'workstation path')
    if key == 'Frameworks/cv2.so':
        require(b'/library/frameworks/python.framework/' not in low, 'unfiltered build metadata')
    require(not any(m.search(low) for m in terms), 'workstation identity')
    if group:
        # Exact private review of pinned vendor bytes (including licenses,
        # compiler symbols and sample addresses) and synthetic charts.
        manifests.setdefault(group,{})[key] = hashlib.sha256(data).hexdigest()
        return
    src = local_source(key)
    if src:
        require(src.is_file() and not src.is_symlink() and src.read_bytes()==data, 'changed service file')
        guard.inspect_source(src.relative_to(ROOT).as_posix(), data)
    elif key == 'Resources/VeoVeo-Demo.html':
        guard.inspect_source('VeoVeo-Demo.html', data)
    elif key in {'MacOS/VeoVeo','MacOS/VeoVeoCore'}:
        # Swift's NUL-terminated literals are independent. Do not join
        # a protocol placeholder to the next symbol as an address.
        guard._check(key, data.replace(b'\0', b'\n'), binary=True)
        for blob in re.findall(rb'(?:[\x20-\x7e]\0){6,}',data):
            guard._check(key, blob[::2], binary=True)
    elif key in {'Info.plist','_CodeSignature/CodeResources'}:
        guard.inspect_text(key, data)
    else:
        raise guard.Finding('unexpected application file')


def audit(app, review=False):
    require(app.name == 'VeoVeo.app' and not app.is_symlink(), 'unexpected application')
    require({p.name for p in app.iterdir()} == {'Contents'}, 'unexpected outer item')
    content = app/'Contents'
    info = plistlib.loads((content/'Info.plist').read_bytes())
    require(info['CFBundleShortVersionString'] == release.VERSION and
            info['CFBundleVersion'] == release.mac_build() and
            info['CFBundleIdentifier'] == 'com.veoveo.recorder.mac' and
            info['LSMinimumSystemVersion'] == '12.0', 'version or identity mismatch')
    require({p.name for p in (content/'MacOS').iterdir()} == EXECUTABLES, 'unexpected tool')
    command('/usr/bin/codesign','--verify','--deep','--strict','--all-architectures',app)
    libs = [*(content/'MacOS').iterdir(), *(content/'Frameworks').iterdir()]
    binaries(libs, content/'Frameworks')
    manifests = {}
    terms = guard._machine_terms()
    checked = 0
    for f in sorted(app.rglob('*')):
        require(not f.is_symlink(), 'symbolic link')
        if f.is_dir():
            continue
        require(f.is_file() and f.stat().st_nlink == 1, 'unexpected file or hard link')
        key = f.relative_to(content).as_posix()
        data = f.read_bytes()
        checked += 1
        review_payload(key, data, manifests, terms)
    current = fingerprints(manifests)
    if review:
        print(json.dumps(current,indent=2,sort_keys=True))
    require(REVIEWS.is_file() and current == json.loads(REVIEWS.read_text()), 'unreviewed vendor file or chart')
    print(f'OK {release.VERSION} · {checked} files · {len(libs)} universal binaries · macOS 12 target')


def distribution_mode(source):
    # A private build folder can use umask 077. Emit only conventional
    # read/execute bits for public files, leaving the build tree untouched.
    mode = source.stat().st_mode
    require(mode in (0o100600, 0o100640, 0o100644, 0o100700, 0o100750, 0o100755),
            'unexpected permissions on an archive source')
    return 0o100755 if mode & 0o100 else 0o100644


def verify_zip(path, app):
    with zipfile.ZipFile(path) as z:
        expected = {str(p.relative_to(app.parent)):p for p in app.rglob('*') if p.is_file()}
        require(len(z.namelist())==len(expected) and set(z.namelist())==expected.keys(), 'archive structure')
        for item in z.infolist():
            f = expected[item.filename]
            require(item.external_attr>>16 == distribution_mode(f), 'archive permissions')
            require(not item.extra and not item.comment and not z.comment, 'archive metadata')
            require(z.read(item)==f.read_bytes(), 'different archive member')
    print('OK archive contents and permissions')


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('app', type=Path)
    parser.add_argument('--archive', type=Path)
    parser.add_argument('--review', action='store_true', help='Report fingerprints only. Never approves changed files.')
    options = parser.parse_args()
    try:
        audit(options.app,options.review)
        if options.archive:
            verify_zip(options.archive,options.app)
    except (guard.Finding, sp.CalledProcessError) as exc:
        sys.exit('Blocked · ' + (str(exc) if isinstance(exc,guard.Finding) else 'validation failed'))
