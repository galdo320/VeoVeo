"""Discovery tests use in-memory DNS packets and Unix socket doubles only."""
import ipaddress
import os
import struct
import unittest
from unittest.mock import Mock, patch

from nvr import bonjour as B, camera_mdns, discovery as D


class RecorderFinder(unittest.TestCase):
    link = ipaddress.ip_interface('10.12.1.50/24')
    peer = ('10.12.1.60', 5353)

    def test_endpoint_from_selected_interface_or_dsm_not_default_route(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(B.endpoint())
            for wrong in ['127.0.0.1', '0.0.0.0', '239.0.0.1', '198.51.100.22', 'not-an-address']:
                os.environ.update(VEO_ANNOUNCE_IP=wrong, VEO_ANNOUNCE_PORT='8099')
                self.assertIsNone(B.endpoint())
            os.environ.update(VEO_ANNOUNCE_IP=str(self.link.ip), VEO_ANNOUNCE_PORT='8087')
            self.assertEqual(B.endpoint(), (self.link.ip, 8087))
            os.environ['VEO_DSM_ACCOUNT'] = 'enabled'
            with patch.object(B.Path, 'read_text', return_value='VV_DSM_HOST=10.12.1.50\nOTHER=test\n'):
                self.assertEqual(B.endpoint(), (self.link.ip, 8099))
            with patch.object(B.Path, 'read_text', side_effect=FileNotFoundError()):
                self.assertIsNone(B.endpoint())

    def test_only_lease_after_account_setup_and_while_enabled(self):
        conn = Mock()
        conn.__enter__ = Mock(return_value=conn)
        conn.__exit__ = Mock(return_value=False)
        db = Mock()
        for flag, user, enabled in [('0', (1,), False), ('1', None, False), ('1', (1,), True)]:
            with self.subTest(flag=flag, user=user), patch.object(B, 'endpoint', return_value=(self.link.ip,8099)), \
                    patch.object(B.C, 'db', return_value=db), patch.object(B.C, 'setting', return_value=flag), \
                    patch.object(B.socket, 'socket', return_value=conn), patch.object(B, 'WAKE'):
                db.execute.return_value.fetchone.return_value = user
                stop = Mock()
                stop.is_set.side_effect = [False, True]
                B.announce(stop)
                expected = self.link.ip.packed + struct.pack('!H',8099) if enabled else B.OFF
                conn.sendall.assert_called_once_with(b'A' + expected)
                conn.reset_mock()

    def test_complete_service_no_private_metadata_or_other_dns_records(self):
        instance, target = B.names(self.link, 8099)
        for ttl in (60, 0):
            msg = B.packet(self.link, 8099, ttl)
            self.assertEqual(struct.unpack_from('!6H', msg), (0,0x8400,0,4,0,0))
            offset = 12
            for owner, kind, content in [
                (B.SERVICE,12,B._labels(instance)),
                (instance,33,struct.pack('!HHH',0,0,8099)+B._labels(target)),
                (instance,16,b'\x06view=1'), (target,1,self.link.ip.packed)]:
                found, offset = camera_mdns._name(msg, offset)
                self.assertEqual(tuple(found), owner)
                self.assertEqual(struct.unpack_from('!HHIH', msg, offset),
                                 (kind, 1 if kind == 12 else 0x8001, ttl, len(content)))
                offset += 10
                self.assertEqual(msg[offset:offset+len(content)], content)
                offset += len(content)
            self.assertEqual(offset, len(msg))
        self.assertNotEqual(B.names(self.link,8099),B.names(self.link,8100))

    def test_on_link_questions_only_and_no_reflection(self):
        def ask(name=B.SERVICE, kind=12, source=self.peer, flags=0):
            wire=struct.pack('!6H',0,flags,1,0,0,0)+B._labels(name)+struct.pack('!HH',kind,0x8001)
            return B.question(wire,source,self.link,8099)
        instance,target=B.names(self.link,8099)
        self.assertTrue(ask())
        self.assertTrue(ask(instance,33))
        self.assertTrue(ask(target,1))
        self.assertFalse(ask(target,12))
        self.assertFalse(ask((b'_http',b'_tcp',b'local')))
        self.assertFalse(ask(source=('10.12.2.30',5353)))
        self.assertFalse(ask(source=('10.12.1.60',9900)))
        self.assertFalse(ask(flags=0x8400))
        self.assertFalse(B.question(b'\0'*5+b'\x01'+b'\0'*6+b'\xc0\x0c\0\x01\0\x01', self.peer,self.link,8099))

    def test_private_channel_split_messages_and_lease_expiry(self):
        helper = D._Responder()
        wire = self.link.ip.packed + struct.pack('!H',8099)
        client = Mock()
        with patch.object(B.time,'monotonic',return_value=100) as now:
            client.recv.side_effect=[b'A', wire[:3], b'']
            helper.handle(client)
            client.sendall.assert_not_called()
            self.assertEqual(helper.publisher._current(),B.OFF)
            client.recv.side_effect=[b'A',wire[:1],wire[1:4],wire[4:]]
            helper.handle(client)
            client.sendall.assert_called_once_with(b'1')
            self.assertEqual(helper.publisher._current(),wire)
            now.return_value=146
            self.assertEqual(helper.publisher._current(),B.OFF)
            helper.publisher.renew(wire)
            helper.publisher.renew(B.OFF)
            self.assertEqual(helper.publisher._current(),B.OFF)

    def test_browser_shortcut_probes_and_relinquishes_only_the_alias(self):
        other = ipaddress.ip_interface(self.peer[0] + '/24')
        probe = B._probe(self.link)
        self.assertTrue(B.question(probe,(str(self.link.ip),5353),other,8099,shortcut=True))
        self.assertFalse(B.question(probe,(str(self.link.ip),5353),other,8099))
        self.assertFalse(B.question(probe,(str(self.link.ip),5353),other,8098,shortcut=True))
        addr = (str(self.link.ip),5353)
        self.assertFalse(B._conflict(probe,addr,self.link))
        self.assertTrue(B._conflict(probe,addr,other))
        channel = Mock()
        channel.recvfrom.side_effect = TimeoutError()
        with patch.object(B.secrets,'randbelow',return_value=250):
            self.assertTrue(B._available(channel,self.link,lambda:True))
            self.assertEqual(channel.sendto.call_count,3)
            channel.sendto.assert_called_with(probe,B.GROUP)
            channel.reset_mock()
            channel.recvfrom.side_effect = [TimeoutError(), (B._probe(other),self.peer)]
            self.assertFalse(B._available(channel,self.link,lambda:True))
            channel.sendto.assert_called_once_with(probe,B.GROUP)
        channel.settimeout.assert_called_with(.5)
        public = B.packet(self.link,8099,shortcut=True)
        self.assertEqual(struct.unpack_from('!H', public, 6)[0],5)
        self.assertTrue(B._conflict(public,addr,other))
        self.assertFalse(B._conflict(public,addr,self.link))
        self.assertFalse(B._conflict(B.packet(self.link,8099,0,shortcut=True),addr,other))
        self.assertFalse(B._conflict(B.packet(self.link,9090,shortcut=True),addr,other))
        self.assertFalse(B._conflict(public[:-1],addr,other))
        self.assertFalse(B._conflict(public,('198.51.100.9',5353),other))

    def test_legacy_and_compressed_aliases_and_service_lease(self):
        owner = B._labels((b'VeoVeo',b'local'))
        for kind, value in [(1,b'\x01'*4),(28,b'\x11'*16),(5,B._labels(B.SERVICE))]:
            tail = owner + struct.pack('!HH',255,1) + b'\xc0\x0c' + struct.pack('!HHIH',kind,1,60,len(value)) + value
            answer = struct.pack('!6H',0,0x8400,1,1,0,0)+tail
            self.assertTrue(B._conflict(answer,self.peer,self.link))
            self.assertFalse(B._conflict(struct.pack('!6H',0,0,1,1,0,0)+tail,self.peer,self.link))
        pub = B.Publisher()
        wire = self.link.ip.packed + struct.pack('!H',8099)
        pub.renew(wire)
        channel = Mock()
        channel.__enter__ = Mock(return_value=channel)
        channel.__exit__ = Mock(return_value=False)
        def packets(limit):
            if channel.sendto.call_count == 1:
                return answer,self.peer
            pub.renew(B.OFF)
            raise TimeoutError
        channel.recvfrom.side_effect=packets
        with patch.object(D,'_interfaces',return_value=[self.link]),patch.object(B,'_open',return_value=channel), \
                patch.object(B,'_available',return_value=True):
            pub._run(wire)
        sent = [call.args[0] for call in channel.sendto.call_args_list]
        self.assertEqual(sent[0],B.packet(self.link,8099,shortcut=True))
        self.assertEqual(sent[1][12:],B._address(self.link,0,probing=True))
        self.assertEqual(sent[2],B.packet(self.link,8099,0))
