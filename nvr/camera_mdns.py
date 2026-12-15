"""Local DNS-SD discovery of advertised RTSP and Aqara G5 Pro devices.

RFC 6762 §6.7 one-shot questions leave DSM's own mDNS listener in place.
Only the source IPv4 of a matching, self-advertised camera is returned.
Credentials and RTSP playback are handled separately after user selection.
"""
import contextlib
import ipaddress
import re
import secrets
import select
import socket
import struct
import time


_GROUP = ('224.0.0.251', 5353)
_WINDOW = 3.0
_SERVICES = tuple((service, b'_tcp', b'local') for service in (b'_aqara', b'_hap', b'_rtsp'))
_A, _PTR, _TXT, _SRV = 1, 12, 16, 33
_MODEL = 'Aqara G5 Pro'
_CODE = re.compile(r'(?<![a-z0-9])(?:lumi[.]camera[.](?:agl00[34]|acn010)|ch-c0[37][ed])(?![a-z0-9])', re.I)
_PRODUCT = re.compile(r'(?:aqara(?:[\s._-]*camera)?(?:[\s._-]*hub)?|camera[\s._-]*hub)'
                      r'[\s._-]*g5[\s._-]*pro(?![a-z0-9])', re.I)


def _query(identifier, labels, kind):
    name = b''.join(bytes([len(label)]) + label for label in labels) + b'\0'
    return struct.pack('!6H', identifier, 0, 1, 0, 0, 0) + name + struct.pack('!HH', kind, 1)


def _name(data, pos):
    """Read a bounded, possibly compressed DNS name without flattening labels."""
    labels, end, length, jumps = [], None, 1, 0
    while pos < len(data):
        size = data[pos]
        if size == 0:
            return tuple(labels), end or pos + 1
        if size >= 192:
            if pos + 1 >= len(data) or jumps >= 16:
                break
            target = ((size & 63) << 8) | data[pos + 1]
            if not 12 <= target < pos:
                break
            end = end or pos + 2
            pos = target
            jumps += 1
            continue
        length += size + 1
        if size > 63 or length > 255 or pos + 1 + size > len(data):
            break
        labels.append(data[pos + 1:pos + 1 + size])
        pos += size + 1
    raise ValueError('Invalid DNS name')


def _models(data):
    # Ignore hardware IDs, pairing data and all other unrelated TXT fields.
    values, pos = [], 0
    while pos < len(data):
        end = pos + 1 + data[pos]
        if end > len(data):
            raise ValueError('Invalid TXT field')
        key, _, value = data[pos + 1:end].partition(b'=')
        if key.lower() in (b'md', b'model', b'modelid'):
            values.append(value.decode('ascii', 'replace'))
        pos = end
    return values


def _records(data, identifier):
    if not 12 <= len(data) <= 9000:
        return []
    txid, flags, qd, an, ns, ar = struct.unpack_from('!6H', data)
    if (txid not in (identifier, 0) or flags & 0xf80f != 0x8000 or
            qd > 8 or an + ns + ar > 128):
        return []
    pos, records = 12, []
    for _ in range(qd):
        _, pos = _name(data, pos)
        pos += 4
    for _ in range(an + ns + ar):
        owner, pos = _name(data, pos)
        kind, network, ttl, size = struct.unpack_from('!HHIH', data, pos)
        pos += 10
        end = pos + size
        if end > len(data):
            raise ValueError('Truncated record')
        if (ttl or kind == _PTR) and network & 0x7fff == 1:
            owner = tuple(label.lower() for label in owner)
            if kind in (_PTR, _SRV):
                if kind == _SRV and (size < 7 or data[pos + 4:pos + 6] == b'\0\0'):
                    raise ValueError('Invalid SRV')
                value, stop = _name(data, pos + (6 if kind == _SRV else 0))
                if stop != end:
                    raise ValueError('Invalid record size')
                if kind == _SRV:
                    value = (value, struct.unpack_from('!H', data, pos + 4)[0])
                records.append((owner, kind if ttl else -_PTR, value))
            elif kind == _TXT:
                records.append((owner, kind, _models(data[pos:end])))
            elif kind == _A and size == 4:
                records.append((owner, kind, socket.inet_ntoa(data[pos:end])))
        pos = end
    return records


def _g5(service, labels):
    return (any(_CODE.search(s) or _PRODUCT.search(s) for s in labels)
            or (service == b'_aqara' and
                any(re.search(r'\bg5[ ._-]*pro\b', s, re.I) for s in labels)))


def _label(name, default):
    # Generated accessory instance names often contain serial numbers.
    if (_CODE.search(name) or _PRODUCT.search(name) or not name.isprintable() or
            re.search(r'[:/@=?#]|[0-9a-f]{8}|(?:[0-9a-f]{2}-){5}[0-9a-f]{2}|^(lumi|aqara)[._-]', name, re.I)):
        return default
    return ' '.join(name.split())[:64] or default


class _Answers:
    """Associate additional records only within one responder on one link."""
    def __init__(self):
        self.instances = {}
        self.addresses = set()
        self.asked = set()

    def accept(self, sender, records, cameras):
        for service, kind, value in records:
            if abs(kind) == _PTR and service in _SERVICES and len(value) == 4:
                key = tuple(s.lower() for s in value)
                if key[1:] != service:
                    continue
                if kind == -_PTR:  # DNS-SD goodbye, TTL zero
                    if self.instances.pop((sender, key), None):
                        cameras.pop(sender, None)
                elif len(self.instances) < 128:
                    self.instances.setdefault((sender, key), {'instance': value})
        for owner, kind, value in records:
            entry = self.instances.get((sender, owner))
            if entry is not None and kind in (_TXT, _SRV):
                entry[kind] = value
            if kind == _A and value == sender and len(self.addresses) < 256:
                self.addresses.add((sender, owner))
        for (peer, key), entry in self.instances.items():
            if peer != sender:
                continue
            instance = entry['instance']
            name = instance[0].decode('utf-8', 'replace')
            is_g5 = _g5(key[1], [name, *entry.get(_TXT, [])])
            if not is_g5 and key[1] != b'_rtsp':
                if _TXT not in entry and (key[1] == b'_aqara' or b'aqara' in key[0]):
                    yield instance, _TXT
                continue
            if _SRV not in entry:
                yield instance, _SRV
                continue
            host, port = entry[_SRV]
            target = tuple(s.lower() for s in host)
            if len(target) < 2 or target[-1] != b'local':
                continue
            if (sender, target) not in self.addresses:
                yield host, _A
                continue
            previous = cameras.get(sender)
            if is_g5:
                if not previous or previous['source'] != 'aqara' or previous['name'] == _MODEL:
                    cameras[sender] = dict(host=sender, name=_label(name, _MODEL), model=_MODEL, source='aqara')
            elif not previous:
                cameras[sender] = dict(host=sender, name=_label(name, 'RTSP'), model='RTSP',
                                       source='rtsp', port=port)


def collect(interfaces):
    """Browse the three local service types. Never connect to individual hosts."""
    deadline = time.monotonic() + _WINDOW
    repeat = deadline - _WINDOW + 1
    identifier = secrets.randbits(16) or 1
    initial = [_query(identifier, name, _PTR) for name in _SERVICES]
    sockets, cameras = {}, {}
    received = followups = 0
    with contextlib.ExitStack() as stack:
        for link in interfaces:
            try:
                sock = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
                sock.setblocking(False)
                sock.bind((str(link.ip), 0))
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, link.ip.packed)
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 0)
                for question in initial:
                    sock.sendto(question, _GROUP)
                sockets[sock] = link, _Answers()
            except OSError:
                continue
        while sockets and len(cameras) < 32 and received < 384:
            now = time.monotonic()
            if now >= deadline:
                break
            if now >= repeat:
                for sock in sockets:
                    with contextlib.suppress(OSError):
                        for question in initial:
                            sock.sendto(question, _GROUP)
                repeat = deadline
            ready, _, _ = select.select(list(sockets), [], [], repeat - now)
            for sock in ready:
                try:
                    packet, (sender, port) = sock.recvfrom(9001)
                except BlockingIOError:
                    continue
                except OSError:
                    del sockets[sock]
                    continue
                received += 1
                link, answers = sockets[sock]
                peer = ipaddress.IPv4Address(sender)
                if (port != 5353 or peer not in link.network or
                        peer in (link.ip, link.network.network_address, link.network.broadcast_address)):
                    continue
                try:
                    records = _records(packet, identifier)
                except (ValueError, struct.error):
                    continue
                # Some responders split the additional records. Ask only for
                # missing local metadata for the advertised service instance.
                for name, kind in answers.accept(sender, records, cameras):
                    if (name, kind) not in answers.asked and followups < 64:
                        followups += 1
                        answers.asked.add((name, kind))
                        with contextlib.suppress(OSError):
                            sock.sendto(_query(identifier, name, kind), _GROUP)
                if len(cameras) >= 32:
                    break
        if not sockets and not cameras:
            raise OSError('No usable multicast interface')
    return [cameras[k] for k in sorted(cameras, key=ipaddress.IPv4Address)]
