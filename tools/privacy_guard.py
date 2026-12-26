"""Offline, fail-closed checks shared by Git, package builders and publishers.

No network, credentials, executable payloads or unredacted findings. Review
new binary/media fingerprints privately before changing the reviewed list.
"""
import base64
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import socket
import sys
import unicodedata

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class Finding(ValueError):
    """A safe rule name, never the offending text or filename."""


@lru_cache(maxsize=1)
def _reviews():
    return json.loads(Path(__file__).with_name('privacy_reviewed.json').read_bytes())


@lru_cache(maxsize=1)
def _machine_terms():
    # Never persist the workstation identity in this repository or CI.
    if sys.platform != 'darwin':
        return ()
    import pwd
    user = pwd.getpwuid(os.getuid())
    values = (user.pw_gecos.split(',')[0], user.pw_name, socket.gethostname().split('.')[0])
    return tuple(re.compile(rb'(?<![a-z0-9])' + re.escape(unicodedata.normalize('NFKC', v).lower().encode())
                            + rb'(?![a-z0-9])')
                 for v in values if len(v.strip()) >= 4 and v.lower() not in
                 {'root', 'user', 'runner', 'admin', 'guest', 'localhost', 'macbook', 'builder'})


# Match the material itself, including binary data. Never log a match.
_TOKEN = re.compile(
    rb'-----BEGIN (?:[A-Z0-9 -]+ )?PRIVATE KEY(?: BLOCK)?-----|PuTTY-User-Key-File-\d+:'
    rb'|(?:gh[pousr]_|github_pat_|glpat-|(?<![a-zA-Z])sk-(?!ecdsa-sha2-nistp256@)(?:proj-|live-|test-)?|sk_live_|rk_live_|'
    rb'xox[baprs]-|npm_|tskey-(?:auth|api|client|oauth|webhook)-)[a-zA-Z0-9_\-]{16,}'
    rb'|(?:AKIA|ASIA)[A-Z0-9]{16}|AIza[A-Za-z0-9_-]{35}|eyJ[\w-]{8,}\.eyJ[\w-]{8,}\.[\w-]{8,}'
    rb'|https://hooks\.slack\.com/services/[\w/-]{20,}|https://login\.tailscale\.com/a/[\w-]{5,}'
    rb'|(?:GOCSPX-|hf_|SG\.|xapp-|ghs_|pypi-AgEI)[\w.-]{20,}'
    rb'|(?:sessionid|session_token|connect\.sid|__Host-[\w-]+)=[\w.%+-]{12,}'
    rb'|(?:age-secret-key-|AGE-SECRET-KEY-)[a-zA-Z0-9]{30,}'
)
_PASSWORD = re.compile(
    rb'''(?ix)(?<![\w-])(?:[\w-]{0,40}?(?:password|passwd|passphrase|secret|token|api[_-]?key|auth[_-]?key|access[_-]?key|private[_-]?key|recovery[_-]?code))'''
    rb'''["']?\s*[:=]\s*(?:["'](?!\$)[^"'\r\n]{3,300}["']|[a-z0-9+/_=.!@-]{7,300}(?=\s*(?:$|[,;#}])))''', re.M)
_AUTH = re.compile(
    rb'''(?i)\b(?:rtsps?|https?|ftp|sftp|postgres(?:ql)?|mongodb(?:\+srv)?|mysql|redis|amqps?)://[^\s/"'<>@]{1,256}@'''
    rb'''|(?:authorization["']?\s*[:=]\s*["']?(?:basic|bearer)\s+|[?&](?:token|access_token|api_key|authkey|signature|password|x-amz-signature)=)[a-z0-9._~+/%=-]{5,}''')
_PERSONAL = re.compile(
    rb'(?i)(?<!\w)(?:\+1[ .-]?)?\(?[2-9]\d\d\)?[ .-]\d{3}[ .-]\d{4}(?!\w)'
    rb'|(?<!\w)\d{3}-\d{2}-\d{4}(?!\w)|\b(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\b'
    rb'|\bfd7a:115c:a1e0:[0-9a-f:]*[0-9a-f]\b'
    rb'|(?:latitude|longitude|gpslat|gpslon)["\x27]?\s*[:=]\s*["\x27]?-?\d{1,3}\.\d{4,}')
_EMAIL = re.compile(rb'''(?<![a-z0-9_.+%~-])[a-z0-9_.+%~-]{1,64}@(?:[a-z0-9-]{1,63}\.)+[a-z]{2,24}\b''', re.I)
_LAN = re.compile(rb'(?<![\d.])(?:10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])|192\.168|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7]))\.\d{1,3}\.\d{1,3}(?!\d)')
_HOST = re.compile(rb'(?i)(?<![\w-])(?:[a-z0-9_-]{1,63}\.){1,8}(?:local|ts\.net)\b')
_HOME = re.compile(rb'''(?i)(?:/(?:users|home|var/folders)/|[a-z]:[\\/]+users[\\/]+)[^/\\\s"'{}<>]+''')
_FORBIDDEN = re.compile(
    r'(?i)(?:^|/)(?:\.env(?:\..*)?|\.git(?:/.*)?|\.DS_Store|\.netrc|id_(?:rsa|ecdsa|ed25519)|'
    r'[^/]*\.(?:key|pfx|p12|jks|pem|sqlite3?|db|sqlite|sqlite3?-(?:wal|shm)|db-(?:wal|shm)|'
    r'log|dump|bak|har|pcap|heic|h264|m4[av]|mkv|mp[34]|mov|avi|webm|wav|ovpn|ts|m3u8)|'
    r'VeoVeo-(?:Recovery|Setup)\..*|credentials\.json|client_secret[^/]*\.json|cookies\.txt|tailscaled\.state)$|'
    r'(?:^|/)(?:recordings|backups|config|\.ssh|\.aws|__pycache__|\.venv|private)(?:/|$)')
# Known network constants, never whole subnets.
_EXAMPLES = {b'10.0.0.0', b'172.16.0.0', b'192.168.0.0', b'100.64.0.0', b'100.100.100.100'}
_MEDIA = {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp', '.ico', '.icns', '.woff2', '.pdf', '.tiff'}
_SOURCE = {'.css', '.html', '.js', '.py', '.txt', '.go', '.mod', '.sum', '.sh', '.cmd', '.command', '.patch',
           '.md', '.yml', '.yaml', '.json', '.webmanifest', '.svg', '.toml', '.rs', '.ps1', '.swift', '.c'}
_SPECIAL = {'Dockerfile', '.gitignore', '.gitattributes', '.dockerignore', 'pre-commit', 'pre-push', 'LICENSE'}
_MAX_TEXT = 16 << 20


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _approved(rule, value, path):
    # Narrow allowances for previously checked synthetic examples and licenses.
    # Scope each to its original location. No wildcards for tests or vendors.
    if path.startswith('testlab/') or path.endswith('_test.go'):
        scope = 'fixture'
    elif path.endswith('-Notices.txt'):
        scope = 'notices'
    elif path.endswith('!unpacked'):
        scope = 'elf'
    else:
        scope = 'runtime'
    return _hash(value) in _reviews().get(scope + '/' + rule, ())


def _check(path, data, binary=False):
    for match in _TOKEN.finditer(data):
        if path != 'remote/main_test.go' or match[0] != b'https://login.tailscale.com/a/' + b'test-local':
            raise Finding('key or access token')
    low = data.lower()
    if any(p.search(low) for p in _machine_terms()):
        raise Finding('workstation identity')
    for match in _PERSONAL.finditer(data):
        if path == 'testlab/test_camera_mdns.py' and match[0] == b'aa:bb:cc:' + b'dd:ee:ff':
            continue
        if binary and match[0] == b'fd7a:115c:' + b'a1e0::53':  # Tailscale DNS
            continue
        # The older tsnet executable contains a built-in network prefix.
        if (binary and data.startswith(b'::/104', match.end())
                and _approved('network', match[0], path)):
            continue
        raise Finding('personal or device identifier')
    if b'@' in data:
        for m in _EMAIL.finditer(data):
            addr = m[0].lower()
            if addr.endswith((b'@users.noreply.github.com', b'.invalid', b'@example.com', b'@example.org')) or addr == b'noreply@github.com':
                continue
            if not _approved('email', addr, path):
                raise Finding('contact address')
    if any(s in low for s in (b'/users/', b'/home/', b'/var/folders/', b'\\users\\')) and _HOME.search(data):
        raise Finding('local filesystem path')
    if b'.local' in low or b'.ts.net' in low:
        for m in _HOST.finditer(data):
            if m[0].lower() not in (b'threading.local', b'self.local', b'ice.local') and not _approved('host', m[0], path):
                raise Finding('private host name')
    if any(s in data for s in (b'10.', b'172.', b'192.', b'100.')):
        for m in _LAN.finditer(data):
            if m[0] not in _EXAMPLES and not _approved('network', m[0], path):
                raise Finding('private network address')
    if b'://' in data or b'authorization' in low or b'=' in data:
        for m in _AUTH.finditer(data):
            if not _approved('auth', m[0], path):
                raise Finding('authenticated URL or authorization header')
    if any(s in low for s in (b'pass', b'secret', b'token', b'key', b'recovery')):
        for m in _PASSWORD.finditer(data):
            if not _approved('literal', m[0], path):
                raise Finding('literal credential')


def inspect_text(path, data):
    if len(data) > _MAX_TEXT or b'\0' in data:
        raise Finding('unexpected binary or oversized text')
    try:
        text = unicodedata.normalize('NFKC', data.decode('utf-8-sig'))
    except UnicodeError:
        raise Finding('unreadable text') from None
    normalized = text.encode()
    _check(path, normalized)
    if b'\\"' in normalized or b'\\/' in normalized or b'\\\\' in normalized:
        _check(path, normalized.replace(b'\\"', b'"').replace(b'\\/', b'/').replace(b'\\\\', b'\\'))


def _name(path):
    if not path or any(ord(c) < 32 for c in path) or '\\' in path:
        raise Finding('invalid path')
    inspect_text('filename', path.encode())
    for part in path.split('!'):
        if _FORBIDDEN.search(part) and not part.endswith('.pub.pem'):
            raise Finding('private file type')


def _media(data):
    if _hash(data) not in _reviews()['media']:
        raise Finding('unreviewed media')


def inspect_source(path, data):
    _name(path)
    name = PurePosixPath(path)
    ext = name.suffix.lower()
    if ext in _MEDIA:
        _media(data)
    elif ext in {'.html', '.svg', '.css', '.js', '.md'} and b'data:' in data.lower():
        from tools.privacy_archives import scan_archive
        try:
            scan_archive(path, data, _asset)
        except Finding:
            raise
        except Exception:
            raise Finding('unreadable embedded source') from None
    elif ext in _SOURCE or name.name in _SPECIAL:
        inspect_text(path, data)
    else:
        raise Finding('unexpected source file type')


def _channel(data):
    try:
        obj = json.loads(data)
        if set(obj) != {'manifest', 'bundle'}:
            raise ValueError
        for key in obj:
            payload = base64.b64decode(obj[key], validate=True)
            inspect_text(key + '.json', payload)
    except Finding:
        raise
    except (ValueError, TypeError, KeyError):
        raise Finding('invalid encoded channel') from None


def _asset(logical, data):
    _name(logical)
    name = logical.split('!')[-1]
    ext = PurePosixPath(name).suffix.lower()
    if name == '@metadata':
        _check(logical, data)
    elif ext in _MEDIA:
        _media(data)
    elif logical.endswith('.gz!unpacked') and data.startswith(b'\x7fELF'):
        _check(logical, data, binary=True)
    elif ext == '.sig' and len(data) in (256, 384, 512):
        _check(logical, data, binary=True)
    else:
        if ext == '.pem' and not re.fullmatch(rb'-----BEGIN PUBLIC KEY-----\r?\n[A-Za-z0-9+/=\r\n]+-----END PUBLIC KEY-----\s*', data):
            raise Finding('expected a public key')
        inspect_text(logical, data)
        if name == 'channel.json':
            _channel(data)


def check_assets(paths):
    from tools.privacy_archives import scan_path
    paths = list(map(Path, paths))
    if not paths:
        raise Finding('empty asset selection')
    for path in paths:
        try:
            if path.is_symlink() or not path.is_file() or path.stat().st_size == 0:
                raise Finding('missing, linked or empty asset')
            _name(path.name)
            if re.fullmatch(r'VeoVeo-\d+\.\d+\.\d+-macOS-(?:universal|media-sources)\.zip', path.name):
                # The Mac bundle carries its own runtime and exceeds the
                # ordinary ZIP limit. Keep that limit for all other inputs.
                from tools.privacy_mac import inspect_mac
                inspect_mac(path)
            else:
                scan_path(path, _asset)
        except Finding:
            raise
        except Exception:
            raise Finding('incomplete archive inspection') from None


if __name__ == '__main__':
    try:
        if sys.argv[1:2] != ['assets']:
            raise Finding('usage: privacy_guard.py assets FILE ...')
        check_assets(sys.argv[2:])
    except Finding as problem:
        sys.exit('VeoVeo stopped: ' + str(problem))
    print('VeoVeo privacy checks passed.')
