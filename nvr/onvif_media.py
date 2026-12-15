"""Read-only ONVIF Media / Media2 client for one selected LAN camera.

No redirects, proxies, address guessing or camera configuration writes.
URLs can contain opaque stream parameters and must stay on the server.
"""
from base64 import b64encode
from datetime import datetime, timezone
import hashlib
import http.client
from ipaddress import IPv4Address, IPv4Network
import re
import secrets
import time
from urllib.parse import urlsplit
from urllib.request import parse_http_list, parse_keqv_list
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

DEVICE = 'http://www.onvif.org/ver10/device/wsdl'
MEDIA = 'http://www.onvif.org/ver10/media/wsdl'
MEDIA2 = 'http://www.onvif.org/ver20/media/wsdl'
SCHEMA = 'http://www.onvif.org/ver10/schema'
WSS = 'http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-'
LAN = tuple(IPv4Network(n) for n in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16'))
MAX_PROFILES = 16
MAX_BYTES = 768 * 1024
TOTAL_SECONDS = 20


class MediaError(Exception):
    """Only stable codes cross the API boundary, never raw camera responses."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _address(value, stream=False):
    try:
        if (not isinstance(value, str) or len(value) > 2048 or not value.isascii()
                or re.search(r'[\s\x00-\x1f\x7f\\#]|%(?:00|0d|0a)', value, re.I)):
            raise ValueError
        parts = urlsplit(value)
        allowed = ('rtsp', 'rtsps') if stream else ('http', 'https')
        if (parts.scheme not in allowed or not parts.hostname or parts.port == 0
                or parts.netloc.endswith(':') or parts.path.startswith('//')
                or (not stream and (parts.username is not None or '?' in value))):
            raise ValueError
        host = IPv4Address(parts.hostname)
        if not any(host in net for net in LAN):
            raise ValueError
        # Strip any RTSP userinfo returned by the device. VeoVeo uses only
        # the username and password provided for the selected camera.
        authority = str(host) + (f':{parts.port}' if parts.port else '')
        return parts._replace(netloc=authority)
    except (ValueError, TypeError):
        raise MediaError('invalid_url') from None


def validate_endpoint(endpoint):
    addr = _address(endpoint)
    return addr._replace(path=addr.path or '/onvif/device_service').geturl()


def _camera_url(device, value, stream=False):
    if not stream and value.startswith('/') and not value.startswith('//'):
        value = device._replace(path=value).geturl()
    addr = _address(value, stream)
    if addr.hostname != device.hostname or (not stream and device.scheme == 'https' and addr.scheme != 'https'):
        raise MediaError('invalid_url')
    return addr.geturl()


def _username_token(user, password):
    # OASIS UsernameToken Profile 1.0, PasswordDigest over raw nonce bytes.
    nonce = secrets.token_bytes(20)
    created = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    digest = hashlib.sha1(nonce + created.encode() + password.encode()).digest()
    return (
        f'<wsse:Security xmlns:wsse="{WSS}wssecurity-secext-1.0.xsd" '
        f'xmlns:wsu="{WSS}wssecurity-utility-1.0.xsd" s:mustUnderstand="1">'
        f'<wsse:UsernameToken><wsse:Username>{escape(user)}</wsse:Username>'
        f'<wsse:Password Type="{WSS}username-token-profile-1.0#PasswordDigest">'
        f'{b64encode(digest).decode()}</wsse:Password>'
        f'<wsse:Nonce EncodingType="{WSS}soap-message-security-1.0#Base64Binary">'
        f'{b64encode(nonce).decode()}</wsse:Nonce><wsu:Created>{created}</wsu:Created>'
        '</wsse:UsernameToken></wsse:Security>'
    )


class _Digest:
    """One HTTP Digest challenge scoped to this camera and HTTP origin."""

    def __init__(self, challenge):
        try:
            self.params = {k.lower(): v for k, v in
                           parse_keqv_list(parse_http_list(challenge[7:])).items()}
        except (TypeError, ValueError):
            raise MediaError('unsupported') from None
        self.nc = 0
        self.cnonce = secrets.token_hex(16)

    def header(self, path, user, password):
        p = self.params
        realm, nonce = p.get('realm'), p.get('nonce')
        algorithm = p.get('algorithm', 'MD5').upper()
        kind = {'MD5': 'md5', 'SHA-256': 'sha256'}.get(algorithm.removesuffix('-SESS'))
        qop = p.get('qop', '').lower()
        if (realm is None or not nonce or not kind or ':' in user
                or (qop and 'auth' not in [v.strip() for v in qop.split(',')])):
            raise MediaError('unsupported')

        def digest(value):
            return hashlib.new(kind, value.encode(), usedforsecurity=False).hexdigest()

        def quoted(value):
            if re.search(r'[\x00-\x1f\x7f]', value):
                raise MediaError('unsupported')
            return '"' + value.replace('\\', '\\\\').replace('"', '\\"') + '"'

        self.nc += 1
        nc = f'{self.nc:08x}'
        ha1 = digest(f'{user}:{realm}:{password}')
        if algorithm.endswith('-SESS'):
            ha1 = digest(f'{ha1}:{nonce}:{self.cnonce}')
        ha2 = digest(f'POST:{path}')
        middle = f'{nc}:{self.cnonce}:auth:' if qop else ''
        response = digest(f'{ha1}:{nonce}:{middle}{ha2}')
        fields = dict(username=user, realm=realm, nonce=nonce, uri=path, response=response)
        if 'opaque' in p:
            fields['opaque'] = p['opaque']
        if qop or algorithm.endswith('-SESS'):
            fields['cnonce'] = self.cnonce
        result = 'Digest ' + ', '.join(k + '=' + quoted(v) for k, v in fields.items())
        result += ', algorithm=' + algorithm
        if qop:
            result += ', qop=auth, nc=' + nc
        return result.encode()


def _post(url, headers, body, deadline):
    """Use a direct connection to the validated literal address only."""
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise MediaError('timeout')
    cls = http.client.HTTPSConnection if url.scheme == 'https' else http.client.HTTPConnection
    conn = cls(url.hostname, url.port, timeout=min(4, seconds))
    try:
        conn.request('POST', url.path or '/', body, headers)
        with conn.getresponse() as reply:
            if 300 <= reply.status < 400:
                raise MediaError('invalid_url')
            challenge = next((s for s in reply.headers.get_all('WWW-Authenticate', [])
                              if s.lower().startswith('digest ')), '')
            if reply.status in (401, 403):
                return reply.status, challenge, b''
            data = bytearray()
            while True:
                if time.monotonic() >= deadline:
                    raise MediaError('timeout')
                block = reply.read1(65536)
                if not block:
                    break
                if len(data) + len(block) > MAX_BYTES:
                    raise MediaError('unsupported')
                data.extend(block)
            return reply.status, challenge, bytes(data)
    except TimeoutError:
        raise MediaError('timeout') from None
    except (OSError, http.client.HTTPException, ValueError):
        raise MediaError('unavailable') from None
    finally:
        conn.close()


class _Tree(ET.TreeBuilder):
    depth = 0
    count = 0

    def start(self, tag, attrs):
        self.depth += 1
        self.count += 1
        if self.depth > 48 or self.count > 16000:
            raise MediaError('unsupported')
        return super().start(tag, attrs)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)

    def doctype(self, *args):
        raise MediaError('unsupported')


def _parse(status, body, operation):
    if status in (401, 403):
        raise MediaError('credentials')
    if status in (404, 405, 415, 501):
        raise MediaError('unsupported')
    try:
        root = ET.fromstring(body, parser=ET.XMLParser(target=_Tree()))
    except (ET.ParseError, LookupError, ValueError):
        raise MediaError('unavailable') from None
    fault = root.find('{*}Body/{*}Fault')
    if fault is not None:
        text = ' '.join(fault.itertext()).lower()
        if any(k in text for k in ('notauthorized', 'not authorized', 'failedauthentication',
                                   'invalidsecurity', 'authentication failed', 'unauthorized')):
            raise MediaError('credentials')
        raise MediaError('unsupported')
    result = root.find('{*}Body/{*}' + operation + 'Response')
    if status != 200 or result is None:
        raise MediaError('unavailable')
    return result


class _Camera:
    def __init__(self, endpoint, user, password):
        self.device = urlsplit(validate_endpoint(endpoint))
        if (not all(isinstance(s, str) and len(s) <= 1024 and
                    not re.search(r'[\x00-\x1f\x7f\ud800-\udfff]', s) for s in (user, password))
                or (password and not user)):
            raise MediaError('credentials')
        self.user = user
        self.password = password
        self.deadline = time.monotonic() + TOTAL_SECONDS
        self.auth = {}

    def call(self, url, namespace, method, params=''):
        addr = urlsplit(url)
        origin = addr.scheme, addr.netloc
        action = f'{namespace}/{method}'
        # Negotiate at most once per origin. A rejected authenticated request
        # is final, not a reason to send credentials to another endpoint.
        while True:
            auth = self.auth.get(origin)
            headers = {'Content-Type': f'application/soap+xml; charset=utf-8; action="{action}"',
                       'SOAPAction': f'"{action}"', 'Connection': 'close'}
            security = ''
            if isinstance(auth, _Digest):
                headers['Authorization'] = auth.header(addr.path or '/', self.user, self.password)
            elif auth == 'ws':
                security = _username_token(self.user, self.password)
            body = (
                '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
                f'xmlns:m="{namespace}" xmlns:tt="{SCHEMA}">'
                f'<s:Header>{security}</s:Header><s:Body>'
                f'<m:{method}>{params}</m:{method}></s:Body></s:Envelope>'
            )
            status, challenge, data = _post(addr, headers, body.encode(), self.deadline)
            try:
                return _parse(status, data, method)
            except MediaError as error:
                if error.code != 'credentials' or auth or not self.user:
                    raise
                self.auth[origin] = _Digest(challenge) if challenge else 'ws'

    def media(self, svc, ns):
        params = '<m:Type>All</m:Type>' if ns == MEDIA2 else ''
        response = self.call(svc, ns, 'GetProfiles', params)
        setup = ('<m:Protocol>RTSP</m:Protocol>' if ns == MEDIA2 else
                 '<m:StreamSetup><tt:Stream>RTP-Unicast</tt:Stream><tt:Transport>'
                 '<tt:Protocol>RTSP</tt:Protocol></tt:Transport></m:StreamSetup>')
        results, tokens = {}, set()
        for profile in response.findall('{*}Profiles'):
            token = profile.get('token', '')
            if not token or token in tokens or len(token) > 128:
                continue
            if len(tokens) >= MAX_PROFILES:
                break
            tokens.add(token)
            video = profile.find('{*}Configurations/{*}VideoEncoder' if ns == MEDIA2 else
                                 '{*}VideoEncoderConfiguration')
            # Some firmwares return profiles with only a name and token.
            # Preserve these for FFprobe in onboarding, excluding known
            # audio-only profiles.
            audio = profile.find('{*}Configurations/{*}AudioEncoder' if ns == MEDIA2 else
                                 '{*}AudioEncoderConfiguration')
            if video is None and audio is not None:
                continue
            args = setup + '<m:ProfileToken>' + escape(token) + '</m:ProfileToken>'
            try:
                reply = self.call(svc, ns, 'GetStreamUri', args)
            except MediaError as error:
                if error.code == 'unsupported':  # e.g., a snapshot-only profile
                    continue
                raise
            uri = reply.findtext('.//{*}Uri', '').strip()
            if not uri.lower().startswith(('rtsp://', 'rtsps://')):
                continue
            url = _camera_url(self.device, uri, stream=True)
            if url in results:
                continue
            name = ''.join(c for c in profile.findtext('{*}Name', '') if c.isprintable()).strip()
            if not name or '://' in name or '@' in name or '?' in name:
                name = 'Profile ' + str(len(results) + 1)
            rate = _number(video, '{*}RateControl/{*}FrameRateLimit', 1000)
            interval = _number(video, '{*}RateControl/{*}EncodingInterval', 1000)
            limit = _number(video, '{*}RateControl/{*}BitrateLimit', 1000000)
            average = _number(video, '{*}RateControl/{*}AverageBitRate', 1000000)
            results[url] = {
                'name': name[:64], 'url': url,
                'width': int(_number(video, '{*}Resolution/{*}Width', 32768)),
                'height': int(_number(video, '{*}Resolution/{*}Height', 32768)),
                'video_codec': _codec(video),
                'fps': round(rate / max(1, interval), 3),
                # ONVIF reports kbps. A configured ceiling is not an observed average.
                **({'bitrate_limit_bps': int(limit * 1000)} if limit else {}),
                **({'bitrate_bps': int(average * 1000)} if average else {}),
                'audio_codec': _codec(audio),
            }
        if not results:
            raise MediaError('no_profiles')
        return sorted(results.values(), key=lambda r: r['width'] * r['height'], reverse=True)


def _number(node, path, upper):
    if node is None:
        return 0
    try:
        n = float(node.findtext(path, '0'))
        return n if 0 < n <= upper else 0
    except ValueError:
        return 0


def _codec(encoder):
    if encoder is None:
        return ''
    value = encoder.findtext('{*}Encoding', '').lower().replace('.', '')
    if not re.fullmatch('[a-z0-9_-]{1,24}', value):
        return ''
    return {'h265': 'hevc', 'jpeg': 'mjpeg'}.get(value, value)


def profiles(endpoint: str, username: str, password: str) -> list[dict]:
    """Return unique RTSP profiles, largest first. Never return device userinfo."""
    camera = _Camera(endpoint, username, password)
    device = camera.device
    tried = set()
    reason = 'unsupported'
    try:
        caps = camera.call(device.geturl(), DEVICE, 'GetCapabilities', '<m:Category>Media</m:Category>')
        svc = caps.findtext('.//{*}Media/{*}XAddr', '').strip()
        if svc:
            url = _camera_url(device, svc)
            tried.add((MEDIA, url))
            return camera.media(url, MEDIA)
    except MediaError as e:
        if e.code not in ('unsupported', 'no_profiles'):
            raise
        reason = e.code
    # Media2 endpoints are advertised by GetServices, not GetCapabilities.
    try:
        services = camera.call(device.geturl(), DEVICE, 'GetServices',
                               '<m:IncludeCapability>false</m:IncludeCapability>')
    except MediaError as e:
        if e.code == 'unsupported' and reason == 'no_profiles':
            raise MediaError(reason) from None
        raise
    advertised = {}
    for service in services.findall('{*}Service'):
        ns = service.findtext('{*}Namespace', '').strip()
        if ns in (MEDIA2, MEDIA):
            advertised.setdefault(ns, service.findtext('{*}XAddr', '').strip())
    for ns in (MEDIA2, MEDIA):
        if not advertised.get(ns):
            continue
        url = _camera_url(device, advertised[ns])
        if (ns, url) not in tried:
            return camera.media(url, ns)
    raise MediaError(reason)
