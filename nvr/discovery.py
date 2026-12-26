"""ONVIF and DNS-SD camera discovery for VeoVeo.

Only the separate Linux helper joins the NAS network namespace. It has no HTTP
listener and accepts no targets or credentials. The authenticated web service
asks it for camera advertisements over a private Unix socket on shared tmpfs.
"""
import contextlib
from concurrent.futures import ThreadPoolExecutor
import fcntl
import ipaddress
import json
import os
import select
import socket
import stat
import struct
import sys
import threading
import time
import uuid
import xml.etree.ElementTree as ET
from urllib.parse import unquote, urlsplit

from . import bonjour, camera_mdns, native


_GROUP = ('239.255.255.250', 3702)
_SOAP = 'http://www.w3.org/2003/05/soap-envelope'
_ADDRESS = 'http://schemas.xmlsoap.org/ws/2004/08/addressing'
_DISCOVERY = 'http://schemas.xmlsoap.org/ws/2005/04/discovery'
_NS = {'s': _SOAP, 'd': _DISCOVERY}
_LANS = tuple(ipaddress.IPv4Network(s) for s in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16'))
_MAX_PACKET = 32768
_MAX_CAMERAS = 32
_MAX_REPLY = 65536
_WINDOW = 3.5


class DiscoveryError(Exception):
    def __init__(self, code='unavailable'):
        self.code = code
        super().__init__(code)


def _private(address):
    return any(address in network for network in _LANS)


def _interfaces():
    """Active multicast LAN links for an explicit camera scan or listener lease."""
    if native.BUNDLED:
        import veoveo_native
        links = (ipaddress.IPv4Interface(value) for value in veoveo_native.lan_addresses())
        return [link for link in links if _private(link.ip)][:16]
    if not sys.platform.startswith('linux'):
        return []
    links = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as ctl:
        for _, name in socket.if_nameindex():
            if name.startswith(('docker', 'br-', 'veth', 'virbr', 'tailscale', 'tun', 'tap', 'wg')):
                continue
            request = struct.pack('16s24x', os.fsencode(name))
            try:
                # Linux SIOCGIFFLAGS, SIOCGIFADDR, SIOCGIFNETMASK on struct ifreq.
                flags = struct.unpack_from('H', fcntl.ioctl(ctl, 0x8913, request), 16)[0]
                if flags & (0x8 | 0x10) or flags & 0x1001 != 0x1001:  # loopback, P2P, down or no multicast
                    continue
                address = socket.inet_ntoa(fcntl.ioctl(ctl, 0x8915, request)[20:24])
                mask = socket.inet_ntoa(fcntl.ioctl(ctl, 0x891b, request)[20:24])
                link = ipaddress.IPv4Interface(address + '/' + mask)
                if _private(link.ip):
                    links[link.ip] = link
            except (OSError, ValueError):
                continue  # No IPv4 on this interface or the link just went down.
    return list(links.values())[:16]


def _probe(message_id):
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<s:Envelope xmlns:s="{_SOAP}" xmlns:a="{_ADDRESS}" xmlns:d="{_DISCOVERY}"
            xmlns:dn="http://www.onvif.org/ver10/network/wsdl">
<s:Header>
<a:Action s:mustUnderstand="1">{_DISCOVERY}/Probe</a:Action>
<a:MessageID>{message_id}</a:MessageID>
<a:ReplyTo><a:Address>{_ADDRESS}/role/anonymous</a:Address></a:ReplyTo>
<a:To s:mustUnderstand="1">urn:schemas-xmlsoap-org:ws:2005:04:discovery</a:To>
</s:Header>
<s:Body><d:Probe><d:Types>dn:NetworkVideoTransmitter</d:Types></d:Probe></s:Body>
</s:Envelope>'''.encode('ascii')


def _endpoint(advertised, sender):
    """Select a same-camera service URI. Never follow a different advertised host."""
    for item in advertised.split()[:16]:
        if len(item) > 512 or not item.isascii() or not item.isprintable() or any(
                c in item for c in ('@', '?', '#', '\\')):
            continue
        try:
            url = urlsplit(item)
            if (url.scheme in ('http', 'https') and url.hostname == sender
                    and url.port != 0 and url.path.startswith('/') and not url.netloc.endswith(':')):
                return url.geturl()
        except ValueError:
            continue
    return ''


def _label(scopes, key):
    prefix = 'onvif://www.onvif.org/' + key + '/'
    for token in scopes:
        if token.lower().startswith(prefix):
            raw = unquote(token[len(prefix):][:512])
            return ' '.join(''.join(c if c.isprintable() else ' ' for c in raw).split())[:72]
    return ''


def _uuid(value):
    return value.strip().lower().removeprefix('urn:').removeprefix('uuid:')


def _camera(packet, sender, message_id):
    """Read a single bounded SOAP response to this camera-only Probe."""
    if (len(packet) > _MAX_PACKET or b'\0' in packet or b'<!DOCTYPE' in packet or b'<!ENTITY' in packet):
        return None
    try:
        if not _private(ipaddress.IPv4Address(sender)):
            return None
        envelope = ET.fromstring(packet.decode('utf-8'))
    except (ET.ParseError, ValueError, LookupError):
        return None
    if envelope.tag != '{' + _SOAP + '}Envelope':
        return None
    related = envelope.findtext('s:Header/{*}RelatesTo', '', _NS)
    if _uuid(related) != _uuid(message_id):
        return None
    for match in envelope.findall('s:Body/d:ProbeMatches/d:ProbeMatch', _NS)[:8]:
        types = {t.split(':')[-1].lower() for t in match.findtext('d:Types', '', _NS).split()}
        scopes = match.findtext('d:Scopes', '', _NS).split()[:128]
        video = any(s.lower() in ('onvif://www.onvif.org/type/video_encoder',
                                  'onvif://www.onvif.org/type/networkvideotransmitter') for s in scopes)
        if 'networkvideotransmitter' not in types and not video:
            continue
        endpoint = _endpoint(match.findtext('d:XAddrs', '', _NS), sender)
        if endpoint:
            camera = {'endpoint': endpoint, 'host': sender,
                      'name': _label(scopes, 'name'), 'model': _label(scopes, 'hardware')}
            reference = match.findtext('{*}EndpointReference/{*}Address', '').strip()
            if reference and len(reference) <= 256:
                camera['reference'] = reference
            return camera
    return None


def _collect_onvif(links):
    """Send one WS-Discovery message, with one UDP retransmission, on local links."""
    message_id = 'urn:uuid:' + str(uuid.uuid4())
    request = _probe(message_id)
    cameras = {}
    sockets = {}
    with contextlib.ExitStack() as stack:
        for link in links:
            try:
                sock = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
                sock.setblocking(False)
                sock.bind((str(link.ip), 0))
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, link.ip.packed)
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 0)
                sock.sendto(request, _GROUP)
                sockets[sock] = link
            except OSError:
                continue
        if not sockets:
            raise DiscoveryError()
        now = time.monotonic()
        end, repeat = now + _WINDOW, now + 0.4
        received = 0
        while sockets and len(cameras) < _MAX_CAMERAS and received < 256:
            now = time.monotonic()
            if now >= end:
                break
            if now >= repeat:
                for sock in sockets:
                    with contextlib.suppress(OSError):
                        sock.sendto(request, _GROUP)
                repeat = end
            ready, _, _ = select.select(list(sockets), [], [], repeat - now)
            for sock in ready:
                try:
                    packet, (sender, _) = sock.recvfrom(_MAX_PACKET + 1)
                except BlockingIOError:
                    continue
                except OSError:
                    del sockets[sock]
                    continue
                received += 1
                if sender in cameras:
                    continue
                peer = ipaddress.IPv4Address(sender)
                link = sockets[sock]
                if peer not in link.network or peer in (link.ip, link.network.network_address,
                                                        link.network.broadcast_address):
                    continue
                camera = _camera(packet, sender, message_id)
                if camera:
                    cameras[sender] = camera
                    if len(cameras) >= _MAX_CAMERAS:
                        break
        if not sockets and not cameras:
            raise DiscoveryError()
    return [cameras[k] for k in sorted(cameras, key=ipaddress.IPv4Address)]


def _collect():
    """Run both local advertisement protocols in the same time window."""
    links = _interfaces()
    if not links:
        raise DiscoveryError()
    records = []
    successes = 0
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(fn, links) for fn in (camera_mdns.collect, _collect_onvif)]
        for job in jobs:
            try:
                records.extend(job.result()[:_MAX_CAMERAS])
                successes += 1
            except (DiscoveryError, OSError):
                continue
    if not successes:
        raise DiscoveryError()
    return records


def _socket_path():
    return os.path.join(os.environ.get('NVR_DISCOVERY_DIR', '/discovery'), 'discovery.sock')


def discover():
    """Web worker entry point. An empty result means the helper ran successfully."""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as channel:
            channel.settimeout(6)
            channel.connect(_socket_path())
            channel.sendall(b'D')
            with channel.makefile('rb') as stream:
                data = stream.read(_MAX_REPLY + 1)
        if len(data) > _MAX_REPLY:
            raise DiscoveryError()
        result = json.loads(data)
        if not isinstance(result, list) or len(result) > 2 * _MAX_CAMERAS:
            raise DiscoveryError()
        return result
    except TimeoutError as exc:
        raise DiscoveryError('timeout') from exc
    except (OSError, ValueError) as exc:
        raise DiscoveryError() from exc


class _Responder:
    """Serialize requests and reuse results briefly when multiple clients open the dialog."""
    def __init__(self):
        self.publisher = bonjour.Publisher()
        self.valid_until = 0
        self.reply = b''

    def handle(self, client):
        client.settimeout(1)
        kind = client.recv(1)
        if kind == b'A':
            # A stream socket may split even a six-byte lease. Bound the
            # whole read so that camera discovery can't be held up.
            deadline = time.monotonic() + 1
            data = b''
            while len(data) < 6:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return
                client.settimeout(remaining)
                chunk = client.recv(6 - len(data))
                if not chunk:
                    return
                data += chunk
            self.publisher.renew(data)
            client.sendall(b'1')
            return
        if kind != b'D':
            return
        if self.valid_until <= time.monotonic():
            try:
                results = _collect()
                self.reply = json.dumps(results, ensure_ascii=False).encode('utf-8')
                self.valid_until = time.monotonic() + 3
            except (DiscoveryError, OSError):
                self.reply = b'null'
        client.sendall(self.reply)


def main():
    path = _socket_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.lexists(path):
        if not stat.S_ISSOCK(os.lstat(path).st_mode):
            raise RuntimeError('Unexpected discovery socket path')
        os.unlink(path)
    responder = _Responder()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        os.umask(0o177)
        listener.bind(path)
        listener.listen(4)
        from . import update_client
        update_client.ready()
        threading.Thread(target=responder.publisher.run, name='lan-announcer', daemon=True).start()
        print('VeoVeo DNS-SD + ONVIF camera helper ready', flush=True)
        while True:
            client, _ = listener.accept()
            with client, contextlib.suppress(OSError):
                responder.handle(client)


if __name__ == '__main__':
    main()
