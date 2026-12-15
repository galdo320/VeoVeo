"""Offline camera advertisements, Linux interface fixtures and IPC doubles."""
import io
import ipaddress
import json
import socket
import struct
import unittest
from unittest.mock import MagicMock, Mock, patch
from xml.etree import ElementTree as ET

from nvr import discovery as D

MESSAGE = 'urn:uuid:76c91711-9d4d-47a0-9452-e29135d2b75f'
HOST = '10.12.1.60'
URI = 'http://10.12.1.60:5000/onvif/device_service'
DEVICE = {'host': HOST, 'name': 'Portón', 'model': 'G5 Pro', 'endpoint': URI}


def fixture(address=URI, related=MESSAGE, kind='dn:NetworkVideoTransmitter'):
    return f'''<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"
       xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery"
       xmlns:w="http://schemas.xmlsoap.org/ws/2004/08/addressing">
       <s:Header><w:RelatesTo>{related}</w:RelatesTo></s:Header>
       <s:Body><d:ProbeMatches><d:ProbeMatch>
         <d:Types>{kind}</d:Types>
         <d:Scopes>onvif://www.onvif.org/name/Port%C3%B3n onvif://www.onvif.org/hardware/G5%20Pro</d:Scopes>
         <d:XAddrs>{address}</d:XAddrs>
       </d:ProbeMatch></d:ProbeMatches></s:Body></s:Envelope>'''.encode()


class CameraDiscovery(unittest.TestCase):
    def test_camera_message(self):
        probe = ET.fromstring(D._probe(MESSAGE))
        self.assertEqual(probe.findtext('s:Body/d:Probe/d:Types', '', D._NS), 'dn:NetworkVideoTransmitter')
        self.assertEqual(probe.findtext('s:Header/{*}MessageID', '', D._NS), MESSAGE)
        self.assertEqual(D._camera(fixture(), HOST, MESSAGE), DEVICE)
        ref = b'<w:EndpointReference><w:Address>urn:uuid:camera</w:Address></w:EndpointReference>'
        packet = fixture().replace(b'<d:ProbeMatch>', b'<d:ProbeMatch>' + ref)
        self.assertEqual(D._camera(packet, HOST, MESSAGE), dict(DEVICE, reference='urn:uuid:camera'))
        alternate = 'http://192.168.1.80/onvif/device_service '
        self.assertEqual(D._camera(fixture(alternate + URI), HOST, MESSAGE), DEVICE)
        scoped = fixture(kind='tds:Device').replace(b'<d:Scopes>', b'<d:Scopes>onvif://www.onvif.org/type/video_encoder ')
        self.assertEqual(D._camera(scoped, HOST, MESSAGE), DEVICE)

    def test_ignore_unrelated_or_untrusted_replies(self):
        for packet in [fixture(kind='x:Printer'), fixture(related='other-request'),
                       fixture().replace(b'ProbeMatches', b'Hello'), b'<not-xml', b'\xff',
                       b'<!DOCTYPE example>' + fixture(), b' ' * 32768 + fixture(),
                       fixture().decode().encode('utf-16')]:
            with self.subTest(packet=packet[:32]):
                self.assertIsNone(D._camera(packet, HOST, MESSAGE))
        for address in ['http://10.12.1.50/onvif', URI+'?token=bad', URI+'#bad', 'http://10.12.1.60:0/d',
                        'https://user:pass@10.12.1.60/service', 'http://10.12.1.60:99999/d',
                        'http://camera.local/device', 'rtsp://10.12.1.60/ch1', 'http://[bad']:
            with self.subTest(address=address):
                self.assertIsNone(D._camera(fixture(address), HOST, MESSAGE))
        for other in ['127.0.0.1', '100.64.0.20', '192.0.2.55', '169.254.2.3']:
            self.assertIsNone(D._camera(fixture(URI.replace(HOST, other)), other, MESSAGE))

    def test_interface_selection(self):
        names = enumerate(['eth0', 'ovs_eth2', 'bridge', 'docker0', 'veth123', 'br-xyz',
                           'tailscale0', 'tun0', 'lo', 'unplugged', 'down', 'no-multicast'])
        interfaces = {'eth0':'10.12.1.10', 'ovs_eth2':'192.168.1.3', 'bridge':'192.0.2.2'}

        def ioctl(_socket, cmd, req):
            name = req[:16].rstrip(b'\0').decode()
            if name == 'unplugged':
                raise OSError('No address')
            if cmd == 0x8913:
                flags = {'lo':0x1009, 'down':0x1000, 'no-multicast':1}.get(name,0x1001)
                return bytes(16) + struct.pack('H',flags)
            ip = interfaces[name] if cmd == 0x8915 else '255.255.255.0'
            return bytes(20) + socket.inet_aton(ip)

        with patch.object(D.sys, 'platform', 'linux'), patch.object(D.socket, 'socket'), \
                patch.object(D.socket, 'if_nameindex', return_value=list(names)), \
                patch.object(D.fcntl, 'ioctl', side_effect=ioctl):
            self.assertEqual([str(link) for link in D._interfaces()], ['10.12.1.10/24', '192.168.1.3/24'])

    def test_one_local_camera_dedup_and_off_link_rejection(self):
        links = [ipaddress.IPv4Interface(x) for x in ('192.168.1.5/24','10.12.1.10/24')]
        broken, active = MagicMock(), MagicMock()
        broken.__enter__.return_value = broken
        active.__enter__.return_value = active
        broken.bind.side_effect = OSError('missing interface')
        offlink = '10.12.2.30'
        packets = [
            (fixture(URI.replace(HOST,offlink)), (offlink,3702)),
            (fixture(), (HOST,3702)),
            (fixture(), (HOST,3702)),
        ]
        active.recvfrom.side_effect = lambda size: packets.pop(0)
        clock = [0.0]

        def select(sockets, _w, _x, timeout):
            self.assertEqual(sockets, [active])
            if packets:
                return sockets, [], []
            clock[0] += timeout
            return [], [], []

        with patch.object(D,'_interfaces',return_value=links), \
                patch.object(D.socket,'socket',side_effect=[broken,active]), \
                patch.object(D.uuid,'uuid4',return_value=MESSAGE[9:]), \
                patch.object(D.time,'monotonic',side_effect=lambda:clock[0]), \
                patch.object(D.select,'select',side_effect=select):
            self.assertEqual(D._collect_onvif(links),[DEVICE])
        active.bind.assert_called_once_with(('10.12.1.10',0))
        active.setsockopt.assert_any_call(socket.IPPROTO_IP,socket.IP_MULTICAST_TTL,1)
        self.assertEqual(active.sendto.call_count,2)
        for args in active.sendto.call_args_list:
            self.assertEqual(args.args,(D._probe(MESSAGE),('239.255.255.250',3702)))
        self.assertEqual(clock[0],D._WINDOW)

    def test_independent_discovery_protocols(self):
        links = [ipaddress.IPv4Interface('10.12.1.2/24')]
        rtsp = dict(source='rtsp', host='10.12.1.3', name='Backyard', port=554)
        with patch.object(D, '_interfaces', return_value=links), \
                patch.object(D, '_collect_onvif', return_value=[DEVICE]) as onvif, \
                patch.object(D.camera_mdns, 'collect', return_value=[rtsp]) as dns:
            self.assertEqual(D._collect(), [rtsp, DEVICE])
            dns.assert_called_once_with(links)
            onvif.side_effect = D.DiscoveryError()
            self.assertEqual(D._collect(), [rtsp])
            dns.side_effect = OSError()
            with self.assertRaises(D.DiscoveryError):
                D._collect()
            onvif.side_effect = None
            self.assertEqual(D._collect(), [DEVICE])

    def test_requests_only_and_cache(self):
        helper = D._Responder()
        client = Mock()
        client.recv.side_effect = [b'?', b'D', b'D', b'D']
        with patch.object(D, '_collect', return_value=[DEVICE]) as collect:
            helper.handle(client)
            collect.assert_not_called()
            helper.handle(client)
            helper.handle(client)
            collect.assert_called_once_with()
            self.assertEqual(json.loads(client.sendall.call_args.args[0]),[DEVICE])
            helper.valid_until = 0
            collect.side_effect = D.DiscoveryError()
            helper.handle(client)
            client.sendall.assert_called_with(b'null')

    def test_web_contract(self):
        with patch.object(D.socket, 'socket') as api:
            channel = api.return_value.__enter__.return_value
            for result in ([DEVICE], []):
                channel.makefile.return_value = io.BytesIO(json.dumps(result).encode())
                self.assertEqual(D.discover(), result)
            channel.connect.assert_called_with(D._socket_path())
            channel.sendall.assert_called_with(b'D')
            api.assert_called_with(socket.AF_UNIX, socket.SOCK_STREAM)
            for problem,code in ((TimeoutError(), 'timeout'), (FileNotFoundError(), 'unavailable')):
                channel.connect.side_effect = problem
                with self.assertRaises(D.DiscoveryError) as caught:
                    D.discover()
                self.assertEqual(caught.exception.code, code)
