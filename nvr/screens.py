"""Link a view-only screen to this recorder, without sharing the owner's login.

Pending requests live only in the web process. The eight digits identify a
request to an already signed-in owner, never a session. A different, private
device secret is required to collect the single-use grant. The handler
serializes grants, sign-outs and account changes with the same account lock.
"""
from collections import deque
from dataclasses import dataclass
import hashlib
import ipaddress
import re
import secrets
import time
from urllib.parse import urlsplit

from . import bonjour, common as C, first_run

LIFETIME = 180
POLL_SECONDS = 2
LIMIT = 12
# Only the approving administrator can choose one of these lifetimes.
ACCESS_SECONDS = (900, 3600, 43200, 86400, 604800, 2592000)
PREFIX = 'vv1_'
KINDS = ('tv', 'browser', 'mac', 'phone', 'tablet')
# A downgrade must never mistake a viewer for an administrator. Viewer
# tokens have their own table, never an entry in the normal sessions table.
READ = frozenset(('/api/state', '/api/me', '/api/ready', '/api/next', '/api/timeline',
                  '/api/events', '/api/filmstrip', '/api/playback', '/api/playback.mp4',
                  '/api/clip.mp4'))
MEDIA = re.compile(r'/api/events/[0-9]{1,18}/window|/api/thumb/[0-9]{1,18}(?:\.jpg)?|'
                   r'/api/snapshot/[a-z0-9_-]{1,32}(?:\.jpg)?')
CONTROL = re.compile(r'/api/cameras/[a-z0-9_-]{1,32}/(?:webrtc|preview)')
LOCAL = tuple(map(ipaddress.ip_network, ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16',
                                         '127.0.0.0/8', '100.64.0.0/10', '::1/128', 'fc00::/7')))


@dataclass
class Request:
    pin: str
    kind: str
    origin: str
    expires: float
    claim: str
    poll_after: float = 0
    owner_hash: str = ''
    access_until_ms: int = 0


pending = {}
_starts = deque()
_checks = deque()


def digest(value):
    return hashlib.sha256(value.encode('ascii')).hexdigest()


def _limit(bucket, maximum, now):
    while bucket and bucket[0] <= now - 60:
        bucket.popleft()
    if len(bucket) >= maximum:
        return False
    bucket.append(now)
    return True


def allowed(method, path):
    if method in ('GET', 'HEAD'):
        return path in READ or path.startswith('/live/') or bool(MEDIA.fullmatch(path))
    return method == 'POST' and (path == '/api/logout' or bool(CONTROL.fullmatch(path)))


def public_state(state):
    """No recorder paths, camera addresses, management or recovery details."""
    cams = [{k: c[k] for k in ('id', 'name', 'status', 'recording', 'recording_enabled',
             'audio', 'live', 'playlists', 'enabled', 'video_codec', 'audio_codec',
             'width', 'height', 'last_recording_ms') if k in c} for c in state['cameras'] if c['enabled']]
    for cam in cams:
        cam.update(motion={'zones': [], 'enabled': False}, streams=[], diagnostics={})
    settings = {k: state['settings'][k] for k in ('timezone', 'utc_offset_seconds', 'time_format',
                'segment_seconds', 'home_name') if k in state['settings']}
    return dict(viewer=True, cameras=cams, settings=settings, version=state['version'],
                now=state['now'], webrtc=state['webrtc'], alerts=[], storage={},
                health={k: state['health'][k] for k in ('ok', 'workers_ok', 'workers_total', 'connections_ok')})


def _local(host):
    if host == 'localhost' or re.fullmatch(r'(?:[a-z0-9-]{1,63}\.)+local', host):
        return True
    try:
        return any(ipaddress.ip_address(host) in network for network in LOCAL)
    except ValueError:
        return False


def origin(handler):
    h = handler.headers
    host = h.get('Host', '')
    source = h.get('Origin', '')
    if (not host or len(host) > 255 or not host.isascii() or not host.isprintable()
            or any(c in host for c in '@?#/\\ %') or h.get_all('Host') != [host]
            or h.get_all('Origin') != [source] or h.get('Sec-Fetch-Site', 'same-origin') not in ('none', 'same-origin')
            or h.get('Content-Type', '').partition(';')[0].strip().lower() != 'application/json'
            or h.get('Transfer-Encoding') or len(h.get_all('Content-Length', [])) != 1):
        return ''
    try:
        url = urlsplit(source)
        if not url.hostname or url.port == 0 or host.endswith(':'):
            return ''
    except ValueError:
        return ''
    if handler.via_tls:
        return source if source == 'https://' + host else ''
    return source if source == 'http://' + host and _local(url.hostname) else ''


def _family():
    # A password reset also invalidates a stored screen across downgrades.
    row = C.db().execute('SELECT salt FROM users WHERE name=?', (first_run.administrator(),)).fetchone()
    return hashlib.sha256(row['salt']).hexdigest() if row else None


def lookup(token, cached, host, secure):
    if not re.fullmatch(PREFIX + r'[A-Za-z0-9_-]{43}', token):
        return None
    source = ('https://' if secure else 'http://') + host
    if cached and cached.get('viewer') and cached['expires'] > time.time() and not cached.get('revoked'):
        return cached if cached['origin'] == source else None
    row = C.db().execute('SELECT * FROM viewer_links WHERE token=? AND origin=? AND expires_ms>?',
                         (digest(token), source, C.now_ms())).fetchone()
    if row and row['family'] == _family():
        return {'user': '', 'viewer': True, 'id': row['id'], 'expires': row['expires_ms'] / 1000,
                'origin': source}
    return None


def revoke(item_id):
    from . import api
    C.db().execute('DELETE FROM viewer_links WHERE id=?', (item_id,))
    for token, session in list(api.SESSIONS.items()):
        if session.get('viewer') and session['id'] == item_id:
            session['revoked'] = True
            api.SESSIONS.pop(token, None)
            api.realtime.logout(session)


def exchange(h, source, data):
    from . import api
    now = time.monotonic()
    for key in [k for k, item in pending.items() if now >= item.expires]:
        del pending[key]
    db = C.db()
    action = data.get('action')
    fail = lambda code=400: (code, {'ok': False}, {})
    good = lambda **values: (200, dict(ok=True, **values), {})
    if action in ('start', 'poll', 'cancel'):
        if h.session():
            return fail(409)
        if action == 'start':
            if set(data) != {'action', 'kind'} or data['kind'] not in KINDS:
                return fail()
            if len(pending) >= LIMIT or not _limit(_starts, 16, now):
                return fail(429)
            if not _family():
                return fail(409)
            secret = secrets.token_urlsafe(32)
            pin = f'{secrets.randbelow(100000000):08d}'
            if any(req.pin == pin for req in pending.values()):
                return fail(429)
            pending[digest(secret)] = Request(pin, data['kind'], source, now + LIFETIME, secrets.token_urlsafe(18))
            return good(pin=pin, device=secret, expires=LIFETIME, interval=POLL_SECONDS)
        secret = data.get('device')
        if (set(data) != {'action', 'device'} or not isinstance(secret, str)
                or not re.fullmatch(r'[A-Za-z0-9_-]{43}', secret)):
            return fail()
        key = digest(secret)
        item = pending.get(key)
        if not item or item.origin != source:
            return fail(410)
        if action == 'cancel':
            del pending[key]
            return good()
        if now < item.poll_after:
            return fail(429)
        item.poll_after = now + POLL_SECONDS - .25
        if not item.owner_hash:
            return good(pending=True)
        del pending[key]
        if not db.execute('SELECT 1 FROM sessions WHERE token=? AND user=? AND expires_ms>?',
                          (item.owner_hash, first_run.administrator(), C.now_ms())).fetchone():
            return fail(410)
        family = _family()
        if not family:
            return fail(410)
        db.execute('DELETE FROM viewer_links WHERE expires_ms<=? OR family<>?', (C.now_ms(), family))
        if db.execute('SELECT COUNT(*) FROM viewer_links').fetchone()[0] >= LIMIT:
            return fail(409)
        token, ident = PREFIX + secrets.token_urlsafe(32), secrets.token_urlsafe(12)
        issued = C.now_ms()
        # Older admin pages omit the duration. A chosen time starts at
        # approval and a delayed poll cannot extend that authorization.
        expires = issued + api.SESSION_TTL * 1000
        if item.access_until_ms:
            expires = min(expires, item.access_until_ms)
        seconds = (expires - issued) // 1000
        if seconds < 1:
            return fail(410)
        db.execute('INSERT INTO viewer_links (id,token,origin,kind,created_ms,expires_ms,family) '
                   'VALUES (?,?,?,?,?,?,?)', (ident, digest(token), source, item.kind, issued,
                                               expires, family))
        cookie = f'{h.cookie_name()}={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age={seconds}'
        return 200, {'ok': True, 'linked': True}, {'Set-Cookie': cookie + ('; Secure' if h.via_tls else '')}

    owner = h._session(verify=True)
    if not owner or owner.get('viewer') or owner['user'] != first_run.administrator():
        return fail(403)
    if action == 'list' and set(data) == {'action'}:
        rows = db.execute('SELECT id,kind,created_ms,expires_ms FROM viewer_links '
                          'WHERE family=? AND expires_ms>? ORDER BY created_ms DESC LIMIT ?',
                          (_family(), C.now_ms(), LIMIT))
        result = {'screens': [dict(r) for r in rows]}
        if bonjour.endpoint():
            result['discoverable'] = C.setting(bonjour.SETTING, '1') == '1'
        return good(**result)
    if action == 'visibility' and set(data) == {'action', 'enabled'}:
        if not bonjour.endpoint() or type(data['enabled']) is not bool:
            return fail()
        C.set_setting(bonjour.SETTING, int(data['enabled']))
        bonjour.WAKE.set()
        return good()
    if action == 'revoke' and set(data) == {'action', 'id'}:
        if not isinstance(data['id'], str) or not re.fullmatch(r'[A-Za-z0-9_-]{16}', data['id']):
            return fail()
        revoke(data['id'])
        return good()
    if action not in ('check', 'approve', 'deny') or not _limit(_checks, 16, now):
        return fail(429)
    pin = data.get('pin')
    if not isinstance(pin, str) or not re.fullmatch('[0-9]{8}', pin):
        return fail()
    item = next((i for i in pending.values() if secrets.compare_digest(i.pin, pin)), None)
    if not item or item.owner_hash:
        return fail(410)
    if action == 'check' and set(data) == {'action', 'pin'}:
        return good(kind=item.kind, claim=item.claim, secure=item.origin.startswith('https://'))
    claim = data.get('claim')
    fields = {'action', 'pin', 'claim'}
    if action == 'approve' and 'seconds' in data:
        if type(data['seconds']) is not int or data['seconds'] not in ACCESS_SECONDS:
            return fail()
        fields.add('seconds')
    if (action not in ('approve', 'deny') or set(data) != fields
            or not isinstance(claim, str) or not claim.isascii() or not secrets.compare_digest(item.claim, claim)):
        return fail()
    if action == 'deny':
        item.expires = now
    else:
        if 'seconds' in data:
            item.access_until_ms = C.now_ms() + data['seconds'] * 1000
        item.owner_hash = digest(h.session_cookie().group(1))
        item.expires = min(item.expires, now + 30)
    return good()


def serve(handler):
    from . import api
    source = origin(handler)
    length = handler.headers.get('Content-Length', '')
    if not source or not re.fullmatch(r'[0-9]{1,4}', length) or not 0 < int(length) <= 512:
        handler.close_connection = True
        return handler.send_json({'ok': False}, 403)
    data = handler.body_json()
    with api._account_lock:
        result, body, headers = exchange(handler, source, data)
    return handler.send_json(body, result, headers=headers)
