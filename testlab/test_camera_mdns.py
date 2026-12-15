"""DNS-SD fixtures only. The test suite never joins a LAN or talks to a camera."""
import ipaddress
import socket
import struct
import unittest
from unittest.mock import MagicMock, patch

from nvr import camera_mdns as dns


LINK = ipaddress.IPv4Interface('10.23.14.103/24')
TXID = 0x2334
MDNS = ('224.0.0.251', 5353)
HOST = '10.23.14.95'


def field(text):
    raw = text.encode()
    return bytes((len(raw),)) + raw


def record(owner, kind, value, ttl=120):
    return owner + struct.pack('!HHIH', kind, 0x8001, ttl, len(value)) + value


def reply(ip=HOST, service='_aqara', name='Portón', model='lumi.camera.agl003', port=8443,
          ttl=120, txid=TXID, include=(12,16,33,1), end='local'):
    # Include a question with both owner and service name compression in RRs.
    family = field(service) + field('_tcp') + field('local') + b'\0'
    question = family + struct.pack('!HH', 12, 1)
    instance = field(name) + b'\xc0\x0c'
    host = field('camera') + field(end) + b'\0'
    metadata = (field('md=' + model) + field('id=aa:bb:cc:dd:ee:ff') +
                field('path=/should-never-be-sent') + field('cl=aiot'))
    rr = {
        12: record(b'\xc0\x0c', 12, instance, ttl),
        16: record(instance, 16, metadata),
        33: record(instance, 33, struct.pack('!HHH', 0, 0, port) + host),
        1: record(host, 1, socket.inet_aton(ip)),
    }
    return (struct.pack('!6H', txid, 0x8400, 1, 1, 0, len(include)-1) +
            question + b''.join(rr[k] for k in include))


def packet(data, sender=HOST, port=5353):
    return data, (sender, port)


class CameraBrowse(unittest.TestCase):
    def browse(self, *packets):
        active = MagicMock()
        active.__enter__.return_value = active
        active.recvfrom.side_effect = packets
        clock = [0.0]

        def wait(sockets, _w, _x, timeout):
            self.assertEqual(sockets, [active])
            if active.recvfrom.call_count < len(packets):
                return sockets, [], []
            clock[0] += timeout
            return [], [], []

        with patch.object(dns.socket, 'socket', return_value=active), \
                patch.object(dns.select, 'select', side_effect=wait), \
                patch.object(dns.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch.object(dns.secrets, 'randbits', return_value=TXID):
            results = dns.collect([LINK])
        active.bind.assert_called_once_with(('10.23.14.103', 0))
        active.setsockopt.assert_any_call(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        self.assertLessEqual(clock[0], 3.5)
        self.questions = []
        for call in active.sendto.call_args_list:
            data, group = call.args
            self.assertEqual(group, MDNS)
            fields, pos = dns._name(data, 12)
            self.questions.append((fields, struct.unpack_from('!H', data, pos)[0]))
        return results

    def test_four_aqara_with_duplicate_announcements(self):
        values = [('10.23.14.99', '_aqara', 'Patio', 'lumi.camera.agl003'),
                  ('10.23.14.95', '_aqara', 'Portón', 'lumi.camera.agl004'),
                  ('10.23.14.97', '_aqara', 'Sala', 'lumi.camera.acn010'),
                  ('10.23.14.98', '_hap', 'Pérgola', 'CH-C07E')]
        packets = [packet(reply(ip, service, name, model), ip) for ip, service, name, model in values]
        results = self.browse(*packets, *packets)
        self.assertEqual(results, [dict(host=ip, name=name, model='Aqara G5 Pro', source='aqara')
                                   for ip, _, name, _ in sorted(values)])
        self.assertEqual(self.questions, [(name, 12) for name in dns._SERVICES] * 2)

    def test_rtsp_preserves_port_only(self):
        rtsp = packet(reply(service='_rtsp', name='Driveway', model='Front camera', port=1554))
        self.assertEqual(self.browse(rtsp), [
            dict(host=HOST, model='RTSP', name='Driveway', source='rtsp', port=1554)])
        for pair in ((rtsp, packet(reply())), (packet(reply()), rtsp)):
            self.assertEqual(self.browse(*pair), [
                dict(host=HOST, model='Aqara G5 Pro', name='Portón', source='aqara')])

    def test_split_records_and_address_binding(self):
        pieces = [packet(reply(include=(kind,))) for kind in (12,16,33,1)]
        self.assertEqual(self.browse(*pieces)[0]['host'], HOST)
        self.assertEqual([kind for _, kind in self.questions if kind != 12], [16,33,1])
        self.assertEqual(self.browse(*pieces[:3], packet(reply('10.23.14.12', include=(1,)), '10.23.14.12')), [])
        self.assertEqual(self.browse(packet(reply('10.23.14.12'))), [])

    def test_excludes_unrelated_devices(self):
        self.assertEqual(self.browse(
            packet(reply(service='_hap', model='Temperature Sensor')),
            packet(reply(service='_hap', model='UniFi G5 Pro')),
            packet(reply(service='_aqara', model='lumi.camera.agl005')),
            packet(reply(service='_http')),
            packet(reply(service='_rtsp', port=0)),
            packet(reply(service='_rtsp', end='example')),
            packet(reply(txid=1234)), packet(reply(ttl=0)), packet(reply(), port=3000),
            *[packet(reply(ip), ip) for ip in ('10.23.15.2','10.23.14.103','10.23.14.255','10.23.14.0')]), [])

    def test_named_product_and_private_ids(self):
        for key in ('CH-C03D', 'CH-C03E', 'CH-C07D', 'Aqara-Camera-Hub-G5-Pro',
                    'Aqara Camera Hub G5 Pro', 'Aqara G5 Pro', 'Aqara-Hub-G5-Pro'):
            result = self.browse(packet(reply(service='_hap', name='aa:bb:cc:dd:ee:ff', model=key)))
            self.assertEqual(result[0]['name'], 'Aqara G5 Pro')
        result = self.browse(packet(reply(service='_rtsp', name='rtsp://private.local/secret', model='')))
        self.assertEqual(result[0]['name'], 'RTSP')

    def test_malformed_packets_and_truncated_records(self):
        packet_bytes = reply()
        cyclic = struct.pack('!6H', TXID, 0x8400, 1, 0, 0, 0) + b'\xc0\x0c'
        self.assertEqual(self.browse(packet(cyclic), packet(b'\x00'*9001),
                                     *[packet(packet_bytes[:i]) for i in range(len(packet_bytes))]), [])

    def test_unavailable_interfaces_and_quiet_network(self):
        self.assertEqual(self.browse(), [])
        with patch.object(dns.socket, 'socket', side_effect=OSError('disabled')):
            with self.assertRaises(OSError):
                dns.collect([LINK])
