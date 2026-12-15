"""Loopback only. Run with python3 -B -m unittest -v testlab.test_lan_proxy."""
from ipaddress import IPv4Address, ip_network
import os
import socket
import unittest
from unittest.mock import patch

from deploy import lan_proxy as proxy


LOCAL = '127.0.0.1'


class ConfigTests(unittest.TestCase):
    def test_explicit_private_subnet(self):
        for ip, cidr, network in [('10.9.8.7', '10.9.8.7/24', '10.9.8.0/24'),
                                  ('172.31.1.9', '172.16.0.0/12', '172.16.0.0/12'),
                                  ('192.168.5.7', '192.168.5.7/28', '192.168.5.0/28')]:
            with self.subTest(cidr=cidr), patch.dict(os.environ, VEO_LAN_IP=ip, VEO_LAN_CIDR=cidr):
                self.assertEqual(proxy.lan_networks(), (ip_network(network),))

    def test_invalid_or_missing_fails_before_binding(self):
        invalid = [(None, None), ('10.0.0.2', None), (None, '10.0.0.0/24'),
                   ('10.0.1.1', '10.0.0.0/24'), ('10.0.0.0', '10.0.0.0/24'),
                   ('10.0.0.255', '10.0.0.0/24'), ('0.0.0.0', 'loopback'),
                   ('127.0.0.2', 'loopback'), (None, 'loopback'), (LOCAL, '127.0.0.1/8'),
                   ('169.254.4.1', '169.254.4.1/16'), ('192.0.2.1', '192.0.2.1/24'),
                   ('172.32.1.1', '172.32.1.1/24'), ('192.168.5.7', '192.168.1.1/15'),
                   ('fd00::1', 'fd00::1/64')]
        invalid.extend(('10.0.0.2', c) for c in ('', 'invalid', '10.0.0.1', 'loopback', '10.0.0.1/33',
                                                 '10.0.0.1/7', '0.0.0.0/0', '10.0.0.0/24,10.2.2.1/24'))
        for host, cidr in invalid:
            with self.subTest(host=host, cidr=cidr), patch.dict(os.environ, clear=True), \
                    patch.object(proxy.socket, 'socket') as open_socket:
                if host is not None:
                    os.environ['VEO_LAN_IP'] = host
                if cidr is not None:
                    os.environ['VEO_LAN_CIDR'] = cidr
                with self.assertRaises(ValueError):
                    proxy.Relay()
                open_socket.assert_not_called()

    def test_desktop_mapping_scope(self):
        with patch.dict(os.environ, VEO_LAN_IP=LOCAL, VEO_LAN_CIDR='loopback'):
            nets = proxy.lan_networks()
        for address in (LOCAL, '192.168.65.1', '172.17.0.1', '10.99.0.3'):
            self.assertTrue(any(proxy.unicast(IPv4Address(address), n) for n in nets))
        for address in ('0.0.0.0', '169.254.2.1', '192.0.2.1', '203.0.113.8', '224.0.0.1'):
            self.assertFalse(any(proxy.unicast(IPv4Address(address), n) for n in nets))


class LoopbackTests(unittest.TestCase):
    def endpoint(self):
        sock = self.enterContext(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
        sock.bind((LOCAL, 0))
        sock.settimeout(.5)
        return sock

    def setUp(self):
        self.media = self.endpoint()
        self.enterContext(patch.multiple(proxy, LISTEN=(LOCAL, 0), MEDIA_PORT=self.media.getsockname()[1]))
        self.enterContext(patch.dict(os.environ, VEO_LAN_IP=LOCAL, VEO_LAN_CIDR='loopback'))
        self.relay = proxy.Relay()
        self.addCleanup(self.relay.close)
        self.front = self.relay.front.getsockname()
        self.a, self.b = self.endpoint(), self.endpoint()

    def send(self, client, payload):
        client.sendto(payload, self.front)
        self.relay.step(.3)
        data, source = self.media.recvfrom(65535)
        self.assertEqual(data, payload)
        self.assertEqual(source[0], LOCAL)
        return source

    def test_two_ports_independent_and_replies_unmodified(self):
        a = self.send(self.a, b'\0\xff' * 700)
        b = self.send(self.b, b'second')
        self.assertNotEqual(a, b)
        self.assertEqual(a, self.send(self.a, b'same peer'))
        for client, address, reply in [(self.b, b, b'\xff\0\x11'), (self.a, a, b'\x01' * 1450)]:
            self.media.sendto(reply, address)
            self.relay.step(.3)
            self.assertEqual(client.recvfrom(65535), (reply, self.front))

    def test_off_subnet_never_forwarded(self):
        with patch.dict(os.environ, VEO_LAN_IP='192.168.5.2', VEO_LAN_CIDR='192.168.5.0/24'):
            self.relay.networks = proxy.lan_networks()
        self.a.sendto(b'ignore', self.front)
        self.relay.step(.3)
        self.assertFalse(self.relay.peers)
        self.media.setblocking(False)
        with self.assertRaises(BlockingIOError):
            self.media.recv(1)

    def test_limit_and_expiry_without_client_activity(self):
        with patch.object(proxy, 'MAX_PEERS', 1), patch.object(proxy.time, 'monotonic') as clock:
            clock.return_value = 100
            upstream = self.send(self.a, b'first')
            self.b.sendto(b'full', self.front)
            self.relay.step(.3)
            self.assertEqual(list(self.relay.peers), [self.a.getsockname()])
            conn, _ = self.relay.peers[self.a.getsockname()]
            clock.return_value += proxy.IDLE_SECONDS - 1
            self.media.sendto(b'media', upstream)
            self.relay.step(.3)
            self.assertEqual(self.a.recv(20), b'media')
            clock.return_value += 2
            self.relay.step(0)
            self.assertFalse(self.relay.peers)
            self.assertEqual(conn.fileno(), -1)
            self.send(self.b, b'new peer')


if __name__ == '__main__':
    unittest.main()
