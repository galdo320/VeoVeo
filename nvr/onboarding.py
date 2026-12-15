"""Authenticated camera setup. Only a selected device receives its own login."""
import hashlib
import ipaddress
import json
import re
import secrets
import subprocess
import threading
import time
from urllib.parse import quote, unquote, urlsplit

from . import common as C
from . import discovery, onvif_media

# Tokens are local to this signed-in browser and intentionally short lived.
TTL = 600
# Compare results only. Neither reference is accepted as a setup ticket.
# Profile URLs may contain private query strings. Keep their comparison key
# in memory, so restarting the worker also requires reviewing stream choices.
_profile_key = secrets.token_bytes(32)
_lock = threading.Lock()
_lookups = threading.BoundedSemaphore(2)
PROFILE_FIELDS = ('width', 'height', 'fps', 'video_codec', 'audio_codec', 'bitrate_bps', 'bitrate_limit_bps')
PROBE_ERRORS = (OSError, RuntimeError, subprocess.TimeoutExpired, ValueError, KeyError)


class SetupError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _remember(session, purpose, value):
    with _lock:
        now = time.monotonic()
        tickets = session.setdefault('camera_setup', {})
        for key in [k for k, (_, expiry, _) in tickets.items() if expiry < now]:
            del tickets[key]
        # Reserve room for both connection methods and in-progress profile choices.
        while len(tickets) >= 192:
            tickets.pop(next(iter(tickets)))
        token = secrets.token_urlsafe(24)
        tickets[token] = (purpose, now + TTL, value)
        return token


def _lookup(session, purpose, ticket):
    with _lock:
        record = session.get('camera_setup', {}).get(str(ticket))
        if not record or record[0] != purpose or time.monotonic() >= record[1]:
            raise SetupError('expired')
        return record[2]


def devices(session):
    try:
        records = discovery.discover()
    except discovery.DiscoveryError as exc:
        raise SetupError('discovery_' + exc.code) from None
    existing = {row['host']: row['id'] for row in C.db().execute('SELECT id,host FROM cameras')}
    # The same camera can advertise several services. Group by the validated
    # sender and let a known G5 Pro use its own RTSP channels by default.
    grouped = {}
    for item in records[:64]:
        if not isinstance(item, dict):
            continue
        source = item.get('source','onvif')
        try:
            if source in ('aqara', 'rtsp'):
                host = _local_ip(item['host'])
                if source == 'rtsp' and (type(item.get('port')) is not int or not 1 <= item['port'] <= 65535):
                    continue
            else:
                endpoint = onvif_media.validate_endpoint(item['endpoint'])
                host = urlsplit(endpoint).hostname
        except (onvif_media.MediaError, SetupError, ValueError, KeyError):
            continue
        if host != item.get('host'):
            continue
        entry = grouped.setdefault(host, {})
        if source in ('aqara','rtsp'):
            entry.setdefault(source, item)
        else:
            entry.setdefault('onvif', item)
            entry.setdefault('endpoint', endpoint)
    results = []
    for host, entry in grouped.items():
        source = next(key for key in ('aqara','onvif','rtsp') if key in entry)
        item = entry[source]
        # Aqara_IPC is a family name, not a confirmed model. Offer the
        # channel preset on that address without assuming it is a G5 Pro.
        channel_hint = bool(re.search(r'\baqara(?:\b|_)', ' '.join(
            str(item.get(key) or '') for key in ('name','model')), re.I))
        row = {'host': host, 'source': source, 'existing_id': existing.get(host),
               'name': str(item.get('name') or '')[:80],
               'model': 'Aqara G5 Pro' if source == 'aqara' else str(item.get('model') or '')[:80]}
        if 'rtsp' in entry:
            row['port'] = entry['rtsp']['port']
        if 'onvif' in entry:
            row['ticket'] = _remember(session, 'device', entry['endpoint'])
        if source == 'aqara' or channel_hint:
            row['source'] = 'aqara'
            if 'ticket' in row:
                row['onvif_ticket'] = row['ticket']
            row['ticket'] = _remember(session, 'aqara', host)
        # The display order and name alone cannot distinguish identical
        # cameras. Include the validated service, even for dual-mode devices.
        identity = (host, row['source'], row['name'], row['model'], row.get('port'),
                    entry.get('endpoint'), entry.get('onvif', {}).get('reference'))
        row['device_ref'] = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
        results.append(row)
    results.sort(key=lambda row: ipaddress.IPv4Address(row['host']))
    return {'ok': True, 'devices': results}


def camera_urls(data):
    """Use separate form fields for both streams, even for special characters."""
    user, password = data.get('username') or '', data.get('password') or ''
    if not isinstance(user, str) or not isinstance(password, str):
        raise ValueError('Invalid camera user name or password.')
    if password and not user:
        raise ValueError('Enter the camera user name with the password.')
    credentials = '%s:%s@' % (quote(user, safe=''), quote(password, safe='')) if user else ''

    def parse(raw):
        if not isinstance(raw, str) or re.search(r'[\s\x00-\x1f\x7f]', raw.strip()):
            raise ValueError
        parts = urlsplit(raw.strip())
        if (parts.scheme not in ('rtsp', 'rtsps') or not parts.hostname or parts.fragment
                or parts.port == 0):
            raise ValueError
        if credentials:
            parts = parts._replace(netloc=credentials + parts.netloc.rsplit('@', 1)[-1])
        return parts.geturl()

    try:
        main = parse(data.get('url_main') or data.get('_main'))
        sub = data.get('url_sub') or data.get('_sub')
        return main, parse(sub) if sub else ''
    except (ValueError, TypeError):
        raise ValueError('Enter a valid RTSP or RTSPS stream URL for each camera stream.') from None


def probe_error(exc):
    if isinstance(exc, subprocess.TimeoutExpired):
        return 'timeout'
    if '401' in str(exc) or 'unauthorized' in str(exc).lower():
        return 'credentials'
    return 'unavailable'


def _local_ip(host):
    try:
        addr = ipaddress.IPv4Address(str(host))
    except ValueError:
        raise SetupError('invalid_url') from None
    if not any(addr in network for network in PRIVATE):
        raise SetupError('invalid_url')
    return str(addr)


def _aqara(host):
    """Only the four explicit channels for the Aqara G5 Pro preset."""
    return [{'name': 'CH%d' % channel, 'url': 'rtsp://%s:8554/ch%d' % (host, channel)}
            for channel in range(1, 5)]


def _manual_profiles(data):
    """Use only the RTSP URLs entered by the owner for a single camera."""
    extra = data.get('extra')
    if not isinstance(extra, list):
        raise SetupError('invalid_url')
    urls = [data.get('url_main')]
    if data.get('url_sub'):
        urls.append(data['url_sub'])
    urls += extra
    if not 1 <= len(urls) <= onvif_media.MAX_PROFILES:
        raise SetupError('invalid_selection')
    records = []
    host = None
    for raw in urls:
        try:
            url = camera_urls({'url_main': raw})[0]
            addr = urlsplit(url)
        except ValueError:
            raise SetupError('invalid_url') from None
        host = host or addr.hostname
        if addr.hostname != host or addr.username is not None:
            raise SetupError('different_camera')
        records.append({'name': 'RTSP ' + str(len(records) + 1), 'url': url})
    return host, records


PRIVATE = tuple(ipaddress.ip_network(n) for n in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16'))


def _login_ref(user, password):
    # A setup can use a separate RTSP login. Never send it to the ONVIF
    # service unless the owner already used the same login there.
    return hashlib.blake2s(json.dumps([user, password]).encode(), key=_profile_key).digest()


def _with_login(raw, user, password):
    return camera_urls({'url_main': raw, 'username': user, 'password': password})[0]


def _profile_list(data, session):
    user, password = data.get('username', ''), data.get('password', '')
    if not isinstance(user, str) or not isinstance(password, str) or (password and not user):
        raise SetupError('credentials')
    source = data.get('source', 'onvif')
    endpoint = None
    if source == 'aqara':
        if 'device' in data:
            host = _lookup(session, 'aqara', data['device'])
            if data.get('host') not in (None, '', host):
                raise SetupError('invalid_url')
        else:
            host = _local_ip(data.get('host'))
        records = _aqara(host)
    elif source == 'onvif':
        endpoint = _lookup(session, 'device', data.get('device'))
        host = urlsplit(endpoint).hostname
        try:
            records = onvif_media.profiles(endpoint, user, password)
        except onvif_media.MediaError as exc:
            raise SetupError(exc.code) from None
    elif source == 'rtsp':
        host, records = _manual_profiles(data)
    else:
        raise SetupError('invalid_url')

    available, missed = _available(host, records, user, password)
    binding = (endpoint, _login_ref(user, password)) if endpoint else None
    ticket = _remember(session, 'profiles', (source, available, binding))
    return {'ok': True, 'ticket': ticket, 'host': host, 'source': source, 'missed': missed,
            'profiles': [dict(info, profile_ref=hashlib.blake2s(raw.encode(), key=_profile_key).hexdigest())
                         for raw, info in available]}


def _available(host, records, user, password, active=None):
    """Read one selected camera. Reuse already-running feeds during refresh."""
    available = []
    missed = 0
    last_error = 'no_profiles'
    deadline = time.monotonic() + 42
    unique = set()
    for item in records[:onvif_media.MAX_PROFILES]:
        raw = item.get('url', '')
        try:
            parts = urlsplit(raw)
            if (raw in unique or parts.hostname != host or parts.username is not None or
                    parts.scheme not in ('rtsp', 'rtsps') or parts.fragment):
                continue
            unique.add(raw)
            url = _with_login(raw, user, password)
        except (ValueError, TypeError):
            continue
        if active and url in active:
            current = active[url]
            available.append((raw, dict(current, name=item.get('name', ''), measured=current.get('measured', True))))
            continue
        info = dict(item)
        # Media profiles usually include their encoder settings. Read the actual
        # channel when those are absent or the user selected the explicit preset.
        measured = not (info.get('width') and info.get('height'))
        if measured:
            remaining = deadline - time.monotonic()
            if remaining < 1:
                missed += 1
                last_error = 'timeout'
                continue
            try:
                info.update(C.stream_info(url, timeout=min(10, remaining)))
                if not info.get('width') or not info.get('height'):
                    raise RuntimeError('missing video dimensions')
            except PROBE_ERRORS as exc:
                last_error = probe_error(exc)
                if last_error == 'credentials':
                    raise SetupError(last_error) from None
                missed += 1
                continue
        public = {key: info[key] for key in PROFILE_FIELDS if key in info}
        public.update(name=str(item.get('name') or '')[:64], measured=measured)
        available.append((raw, public))

    if not available:
        raise SetupError(last_error)
    available.sort(key=lambda item: item[1]['width'] * item[1]['height'], reverse=True)
    return available, missed


def profile_list(data, session):
    if not _lookups.acquire(blocking=False):
        raise SetupError('busy')
    try:
        return _profile_list(data, session)
    finally:
        _lookups.release()


def resolve(data, session):
    """Only resolve profile indices from the same setup, without echoing stream URIs."""
    if 'ticket' not in data:
        main, sub = camera_urls(data)
        return main, sub if sub != main else '', 'rtsp', [], None
    source, catalog, binding = _lookup(session, 'profiles', data['ticket'])
    main = data.get('main')
    sub = data.get('sub')
    if (type(main) is not int or not 0 <= main < len(catalog) or
            (sub is not None and (type(sub) is not int or not 0 <= sub < len(catalog) or sub == main))):
        raise SetupError('invalid_selection')
    user, password = data.get('username') or '', data.get('password') or ''
    profiles = [(_with_login(raw, user, password), info) for raw, info in catalog]
    endpoint = None
    if binding and secrets.compare_digest(binding[1], _login_ref(user, password)):
        endpoint = binding[0]
    return profiles[main][0], profiles[sub][0] if sub is not None else '', source, profiles, endpoint


def _catalog(main, sub, info, sub_info, source, profiles, endpoint=None, previous=None):
    """Preserve one encrypted URL per profile and only safe metadata for the UI."""
    secret = {'main': main, 'sub': sub, 'extra': {}}
    public = {'source': source, 'main': info, 'sub': sub_info, 'profiles': []}
    if endpoint:
        secret['onvif'] = endpoint
        public['can_refresh'] = True
    entries = dict(profiles)
    for url, measured in [(main, info), (sub, sub_info)]:
        if url and measured:
            row = dict(entries.get(url, {}))
            row.update({key: value for key, value in measured.items() if value or not row.get(key)})
            entries[url] = dict(row, measured=True)
    # Pinned live quality is browser-local. Preserve its identifier when
    # a newly discovered channel sorts ahead of an existing channel.
    slots = ['p' + str(i) for i in range(onvif_media.MAX_PROFILES)]
    previous = previous or {}
    pinned = {url: key for key, url in previous.items() if key in slots and url in entries}
    free = [key for key in slots if key not in previous]
    retired = [key for key in slots if key in previous and key not in pinned.values()]
    for index, (url, row) in enumerate(entries.items()):
        if url == main:
            key = 'main'
        elif url == sub:
            key = 'sub'
        else:
            # Missing channels can reappear after setup. Keep the same key for
            # the remaining preset channels even when their sort order changes.
            path = urlsplit(url).path
            if source == 'aqara' and re.fullmatch(r'/ch[1-4]', path):
                key = 'p' + str(int(path[-1]) - 1)
            elif url in pinned:
                key = pinned[url]
            else:
                pool = free or retired
                key = slots[index] if slots[index] in pool else pool[0]
                pool.remove(key)
            secret['extra'][key] = url
        profile = {k: row[k] for k in PROFILE_FIELDS if k in row}
        profile.update(id=key, name=row.get('name', ''), measured=bool(row.get('measured')))
        public['profiles'].append(profile)
    public['profiles'].sort(key=lambda row: row['width'] * row['height'], reverse=True)
    return C.encrypt(json.dumps(secret)), public


def save(data, main, sub, info, sub_info, source, replace=None, profiles=(), endpoint=None):
    """The old row stays intact until both selected streams have been verified."""
    host = urlsplit(main).hostname
    name = str(data.get('name') or '').strip()[:60] or 'Camera'
    secret, metadata = _catalog(main, sub, info, sub_info, source, profiles, endpoint)
    db = C.db()
    with db:
        db.execute('BEGIN IMMEDIATE')
        old = db.execute('SELECT * FROM cameras WHERE id=?', (replace,)).fetchone() if replace else None
        if replace and not old:
            raise SetupError('missing_camera')
        if source != 'rtsp' and db.execute('SELECT 1 FROM cameras WHERE host=? AND id<>?',
                                           (host, replace or '')).fetchone():
            raise SetupError('duplicate')
        values = (name, host, '', secret,
                  C.mask_url(main), C.mask_url(sub), info['video_codec'], info['width'],
                  info['height'], info['audio_codec'])
        if replace:
            cid = replace
            db.execute('UPDATE cameras SET name=?,host=?,username=?,secret=?,url_main=?,url_sub=?,'
                       'video_codec=?,width=?,height=?,audio_codec=? WHERE id=?', (*values, cid))
            before_main, before_sub = C.cam_urls(old)
            if before_main != main or old['video_codec'] != info['video_codec'] or old['audio_codec'] != info['audio_codec']:
                C.set_setting('reconnect_' + cid, C.now_ms())
            elif before_sub != sub:
                C.set_setting('sub_revision_' + cid, C.now_ms())
        else:
            # Never attach retained video to a different camera with the same name.
            existing = {r[0] for r in db.execute(
                'SELECT id FROM cameras UNION SELECT cam FROM segments UNION SELECT cam FROM events '
                'UNION SELECT cam FROM worker_state UNION SELECT cam FROM gaps')}
            existing.add('all')
            cid = C.new_cam_id(name, existing)
            db.execute('INSERT INTO cameras(id,name,host,username,secret,url_main,url_sub,video_codec,'
                       'width,height,audio_codec,added_ms,sort,audio) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                       (cid, *values, C.now_ms(), len(existing), int(bool(data.get('audio', True)))))
        C.set_setting('stream_meta_' + cid, json.dumps(metadata))
    if replace:
        from . import preview
        preview.stop_camera(cid)
    C.log('web', 'Streams updated' if replace else 'Camera added',
          '%s · %dx%d %s' % (name, info['width'], info['height'], info['video_codec']))
    return {'ok': True, 'id': cid}


def public_catalog(cam):
    """Old catalogs do not have a stored ONVIF endpoint. Recheck only known URLs."""
    meta = json.loads(C.setting('stream_meta_' + cam['id'], 'null'))
    if not meta:
        return meta
    try:
        _local_ip(cam['host'])
    except SetupError:
        meta['can_refresh'] = False
        return meta
    source = meta.get('source')
    can_read = (source == 'aqara' or (source == 'onvif' and meta.get('can_refresh')) or
                any(p.get('id', '').startswith('p') for p in meta.get('profiles', [])))
    meta['can_refresh'] = bool(cam['enabled'] and cam['secret'] and meta.get('main') and can_read)
    return meta


def _refresh_sources(host, meta, old, addr, user, password):
    """Use only the selected camera's verified service, preset or saved streams."""
    source = meta['source']
    if source == 'aqara':
        if (addr.scheme != 'rtsp' or addr.port != 8554
                or not re.fullmatch(r'/ch[1-4]', addr.path) or addr.query or addr.fragment):
            raise SetupError('unsupported')
        return _aqara(host)
    if source == 'onvif' and old.get('onvif'):
        try:
            endpoint = onvif_media.validate_endpoint(old['onvif'])
            if urlsplit(endpoint).hostname != host:
                raise SetupError('device_changed')
            return onvif_media.profiles(endpoint, user, password)
        except onvif_media.MediaError as exc:
            raise SetupError(exc.code) from None
    if source not in ('onvif', 'rtsp') or not old.get('extra'):
        raise SetupError('unsupported')
    # RTSP alone has no profile listing. Do not guess ports or channel paths.
    # Only use URLs the owner previously selected for this private camera.
    records = []
    for profile in meta.get('profiles', []):
        key = profile['id']
        url = old.get(key) if key in ('main', 'sub') else old['extra'].get(key)
        if not url:
            raise SetupError('unsupported')
        parts = urlsplit(url)
        raw = parts._replace(netloc=parts.netloc.rsplit('@', 1)[-1]).geturl()
        if parts.hostname != host or _with_login(raw, user, password) != url:
            raise SetupError('device_changed')
        records.append({'url': raw, 'name': profile.get('name', '')})
    return records


def refresh_profiles(cid):
    """Refresh an enrolled camera on demand without touching the recording feeds."""
    if not _lookups.acquire(blocking=False):
        raise SetupError('busy')
    try:
        db = C.db()
        cam = db.execute('SELECT * FROM cameras WHERE id=? AND enabled=1', (cid,)).fetchone()
        if not cam:
            raise SetupError('missing_camera')
        meta = public_catalog(cam)
        if not meta or not meta.get('can_refresh'):
            raise SetupError('unsupported')
        host = _local_ip(cam['host'])
        old = json.loads(C.decrypt(cam['secret']))
        main, sub = old['main'], old.get('sub', '')
        addr = urlsplit(main)
        if addr.hostname != host or addr.scheme not in ('rtsp', 'rtsps'):
            raise SetupError('unsupported')
        user, password = unquote(addr.username or ''), unquote(addr.password or '')
        sources = _refresh_sources(host, meta, old, addr, user, password)
        active = {main: meta['main']}
        if sub:
            if not meta.get('sub'):
                raise SetupError('unsupported')
            active[sub] = meta['sub']
        advertised = {_with_login(row['url'], user, password) for row in sources}
        if not active.keys() <= advertised:
            # Changed device or rotated URLs require re-verifying the active feeds.
            raise SetupError('device_changed')
        previous = old.get('extra', {})
        if previous:
            # Do not take another camera connection for an extra stream
            # already in use by a viewer.
            from . import preview
            watching = preview.status(cid)
            for profile in meta['profiles']:
                key = profile['id']
                if watching.get(key) and key in previous and previous[key] in advertised:
                    active[previous[key]] = profile
        available, missed = _available(host, sources, user, password, active)
        records = [(_with_login(raw, user, password), info) for raw, info in available]
        if missed and (len(records) <= len(active) or not set(previous.values()).issubset(dict(records))):
            # A busy camera must not silently discard a previously usable quality.
            raise SetupError('unavailable')
        encrypted, refreshed = _catalog(main, sub, meta['main'], meta.get('sub'), meta['source'],
                                        records, old.get('onvif'), previous)
        with db:
            db.execute('BEGIN IMMEDIATE')
            # The owner may have edited or removed this camera while FFprobe ran.
            saved = db.execute('UPDATE cameras SET secret=? WHERE id=? AND secret=? AND enabled=1',
                               (encrypted, cid, cam['secret']))
            if not saved.rowcount:
                raise SetupError('expired')
            C.set_setting('stream_meta_' + cid, json.dumps(refreshed))
        C.log(cam['name'], 'Stream profiles refreshed', '%d available' % len(records))
        return {'ok': True, 'count': len(records), 'missed': missed}
    finally:
        _lookups.release()
