"""A short-lived DNS-SD announcement for the recorder's existing LAN listener.

The web worker knows the selected address but cannot send multicast on the
host network. The isolated discovery worker knows the interfaces but has no
access to settings or to accounts. A fixed six-byte lease joins those facts.
No network request can supply a target, URL, credential or service name.
"""
import contextlib
import hashlib
import ipaddress
import os
from pathlib import Path
import secrets
import socket
import sqlite3
import struct
import threading
import time

from . import camera_mdns, common as C

SERVICE = (b'_veoveo', b'_tcp', b'local')
SHORTCUT = (b'veoveo', b'local')
WEB_PORT = 8099
GROUP = ('224.0.0.251', 5353)
OFF = b'\0' * 6
SETTING = 'advertise_recorder'
TTL = 60
LEASE = 45
WAKE = threading.Event()


def endpoint():
    """Read the selected interface only. Never infer the default route."""
    try:
        if os.getenv('VEO_DSM_ACCOUNT'):
            pairs = dict(line.split('=', 1) for line in Path('/veoveo/settings').read_text('ascii').splitlines())
            host, port = pairs['VV_DSM_HOST'], 8099
        else:
            host, port = os.environ['VEO_ANNOUNCE_IP'], int(os.environ['VEO_ANNOUNCE_PORT'])
        from .discovery import _private
        address = ipaddress.IPv4Address(host)
        if _private(address) and 1024 <= port <= 65535:
            return address, port
    except (OSError, ValueError, KeyError):
        pass
    return None


def announce(stop):
    """Web worker. An unclaimed recorder stays silent, including during setup."""
    from . import discovery
    while not stop.is_set():
        WAKE.clear()
        selected = endpoint()
        if selected:
            try:
                enabled = C.setting(SETTING, '1') == '1' and C.db().execute('SELECT 1 FROM users LIMIT 1').fetchone()
                body = selected[0].packed + struct.pack('!H', selected[1]) if enabled else OFF
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as channel:
                    channel.settimeout(1)
                    channel.connect(discovery._socket_path())
                    channel.sendall(b'A' + body)
                    channel.recv(1)
            except (OSError, sqlite3.Error):
                pass  # Offline, updating or stopping. The previous lease will expire.
        WAKE.wait(12)


def _labels(value):
    return b''.join(bytes((len(label),)) + label for label in value) + b'\0'


def names(link, port):
    # No installation ID, DSM name, make, account, version or camera data.
    tag = hashlib.sha256(link.ip.packed + struct.pack('!H', port)).hexdigest()[:6].upper().encode()
    return (b'VeoVeo ' + tag,) + SERVICE, (b'veoveo-' + tag.lower(), b'local')


def shortcut_url(host):
    """A convenience for browsers without service browsing. Do not store a
    login on the shared name. Keep the selected recorder's numeric origin."""
    if host.lower() != '.'.join(x.decode('ascii') for x in SHORTCUT) + ':' + str(WEB_PORT):
        return
    selected = endpoint()
    if selected and selected[1] == WEB_PORT and C.setting(SETTING, '1') == '1':
        if C.db().execute('SELECT 1 FROM users LIMIT 1').fetchone():
            return 'http://%s:%d/' % selected


def _address(link, ttl, *, probing=False):
    return (_labels(SHORTCUT) + struct.pack('!HHIH', 1, 1 if probing else 0x8001, ttl, 4)
            + link.ip.packed)


def packet(link, port, ttl=TTL, *, shortcut=False):
    instance, target = names(link, port)

    def record(key, kind, value):
        cls = 1 if kind == 12 else 0x8001
        return _labels(key) + struct.pack('!HHIH', kind, cls, ttl, len(value)) + value

    alias = _address(link, ttl) if shortcut and port == WEB_PORT else b''
    return (struct.pack('!6H', 0, 0x8400, 0, 4 + bool(alias), 0, 0) +
            record(SERVICE, 12, _labels(instance)) +
            record(instance, 33, struct.pack('!HHH', 0, 0, port) + _labels(target)) +
            record(instance, 16, b'\x06view=1') +
            record(target, 1, link.ip.packed) + alias)


def _probe(link):
    # Request multicast responses. A unicast reply could go to DSM instead.
    return (struct.pack('!6H', 0, 0, 1, 0, 1, 0) + _labels(SHORTCUT) +
            struct.pack('!HH', 255, 1) + _address(link, TTL, probing=True))


def _conflict(data, source, link):
    """Yield the optional short name to positive answers or competing probes.
    A querier can include old known answers. Those are not ownership claims."""
    if len(data) > 9000 or source[1] != GROUP[1]:
        return False
    try:
        peer = ipaddress.IPv4Address(source[0])
        if peer not in link.network:
            return False
        _, flags, qd, an, ns, ar = struct.unpack_from('!6H', data)
        if flags & 0x7800 or qd > 64 or an + ns + ar > 512:
            return False
        pos = 12
        for _ in range(qd):
            _, pos = camera_mdns._name(data, pos)
            pos += 4
        for i in range(an + ns + ar):
            key, pos = camera_mdns._name(data, pos)
            kind, cls, ttl, length = struct.unpack_from('!HHIH', data, pos)
            pos += 10
            end = pos + length
            if end > len(data):
                return False
            if ((flags & 0x8000 or an <= i < an + ns)
                    and cls & 0x7fff == 1 and ttl and kind in (1, 5, 28)
                    and tuple(x.lower() for x in key) == SHORTCUT
                    and not (kind == 1 and data[pos:end] == link.ip.packed)):
                return True
            pos = end
    except (ValueError, struct.error):
        pass
    return False


def _available(channel, link, current):
    # RFC 6762 §8.1. If the short name is already in use, the independent
    # per-recorder DNS-SD service and manual connection continue to work.
    try:
        for step, wait in enumerate((secrets.randbelow(251) / 1000, .25, .25, .25)):
            until = time.monotonic() + wait
            while True:
                remaining = until - time.monotonic()
                if remaining <= 0:
                    break
                channel.settimeout(remaining)
                try:
                    data, peer = channel.recvfrom(9001)
                except TimeoutError:
                    break
                if _conflict(data, peer, link):
                    return False
            if not current():
                return False
            if step == 3:
                break
            channel.sendto(_probe(link), GROUP)
        return True
    finally:
        channel.settimeout(.5)


def question(data, source, link, port, *, shortcut=False):
    """Only respond on this multicast link, never to the sender's address."""
    if not 16 <= len(data) <= 2048 or source[1] != GROUP[1]:
        return False
    try:
        peer = ipaddress.IPv4Address(source[0])
        if peer not in link.network or peer in (link.ip, link.network.network_address, link.network.broadcast_address):
            return False
        _, flags, count = struct.unpack_from('!HHH', data)
        if flags & 0xf800 or not 0 < count <= 16:
            return False
        instance, host = names(link, port)
        types = {SERVICE: (12, 255), tuple(v.lower() for v in instance): (16, 33, 255), host: (1, 255)}
        if shortcut and port == WEB_PORT:
            types[SHORTCUT] = (1, 255)
        pos = 12
        for _ in range(count):
            key, pos = camera_mdns._name(data, pos)
            kind, cls = struct.unpack_from('!HH', data, pos)
            pos += 4
            if cls & 0x7fff == 1 and kind in types.get(tuple(v.lower() for v in key), ()):
                return True
    except (ValueError, struct.error):
        pass
    return False


def _open(link):
    # Linux multicast-only binding. Leave DSM's own unicast DNS and mDNS
    # sockets alone. If sharing is unavailable, manual setup still works.
    with contextlib.ExitStack() as stack:
        s = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP))
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(GROUP)
        s.setsockopt(socket.IPPROTO_IP, getattr(socket, 'IP_MULTICAST_ALL', 49), 0)
        s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, socket.inet_aton(GROUP[0]) + link.ip.packed)
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, link.ip.packed)
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        s.settimeout(.5)
        stack.pop_all()
        return s


class Publisher:
    def __init__(self):
        self.lease = (OFF, 0)
        self.wake = threading.Event()

    def renew(self, data):
        if len(data) != 6:
            return
        self.lease = (data, time.monotonic() + LEASE)
        self.wake.set()

    def _current(self):
        data, until = self.lease
        return data if until > time.monotonic() else OFF

    def _run(self, data):
        from .discovery import _interfaces
        address, port = struct.unpack('!4sH', data)
        link = next((v for v in _interfaces() if v.ip.packed == address), None)
        if not link or port < 1024:
            return
        with _open(link) as channel:
            shortcut = port == WEB_PORT and _available(channel, link, lambda: self._current() == data)
            msg = packet(link, port, shortcut=shortcut)
            last, next_at = -1, 0
            check = time.monotonic() + 10
            while self._current() == data:
                now = time.monotonic()
                if now >= check:
                    if link not in _interfaces():
                        break
                    check = now + 10
                if now >= next_at:
                    channel.sendto(msg, GROUP)
                    next_at, last = now + (1 if last < 0 else 30), now
                try:
                    request, source = channel.recvfrom(9001)
                except TimeoutError:
                    continue
                if shortcut and _conflict(request, source, link):
                    shortcut = False
                    msg = packet(link, port)
                    # No cache-flush bit on the goodbye for a contested name.
                    channel.sendto(struct.pack('!6H', 0, 0x8400, 0, 1, 0, 0) +
                                   _address(link, 0, probing=True), GROUP)
                now = time.monotonic()
                if now - last > .25 and question(request, source, link, port, shortcut=shortcut):
                    next_at = min(next_at, now + .02)
                    time.sleep(.025)
            with contextlib.suppress(OSError):
                if last >= 0:
                    channel.sendto(packet(link, port, 0, shortcut=shortcut), GROUP)

    def run(self):
        while True:
            self.wake.clear()
            data = self._current()
            if data != OFF:
                with contextlib.suppress(OSError, ValueError):
                    self._run(data)
            self.wake.wait(5)
