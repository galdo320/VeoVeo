"""Offline contracts for the independent component channel and cutover."""
import base64
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from nvr import tailnet, ts_updates as u


def manifest(**changes):
    return dict(component='veoveo-tsnet-linux-amd64', protocol=1, version='1.108.0',
                source='b'*40, notices='a'*64, packed='c'*64, sha256='d'*64) | changes


def envelope(**changes):
    encoded = base64.b64encode(json.dumps(manifest(**changes)).encode()).decode()
    return json.dumps(dict(manifest=encoded, bundle='Zml4dHVyZQ==')).encode()


@unittest.skipUnless(os.name == 'posix', 'POSIX component')
class Updates(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.node = tailnet.Node(self.root)
        self.stop = threading.Event()
        self.mgr = u.Manager(self.node, self.stop)
        self.enterContext(patch.object(tailnet, 'supported', return_value=True))

    def test_no_downgrades_or_unstable_series(self):
        for v in ['1.107.0', '1.108.0-rc', '1.108.0.a', '01.106.8', '1.2.00', '2.0.0', 42]:
            with self.assertRaises(ValueError):
                u.version(v)
        self.assertGreater(u.version('1.106.10'), u.version('1.106.9'))
        with patch.object(tailnet, 'download', return_value=b'feed'), patch.object(
                u, 'authenticate', return_value=manifest(version=u.BASE)), patch.object(u, 'stage') as stage:
            self.mgr.library = '1.108.0'
            self.mgr.check()
            stage.assert_not_called()
            self.assertEqual(self.mgr.library, '1.108.0')
            self.assertGreater(self.mgr.next_check - time.monotonic(), 86395)

    def test_signed_fields_and_verifier_mandatory(self):
        with self.assertRaises(ValueError):
            u.authenticate(self.root, envelope(), fetch=False)
        with patch.object(tailnet, 'verified', return_value=True), patch.object(u, 'execute') as run:
            self.assertEqual(u.authenticate(self.root, envelope(), fetch=False), manifest())
            for change in [dict(protocol=True), dict(protocol=2), dict(version='1.106.6'),
                           dict(component='unknown'), dict(packed='abc'), dict(sha256='../path')]:
                with self.assertRaises(ValueError):
                    u.authenticate(self.root, envelope(**change), fetch=False)
            run.side_effect = subprocess.CalledProcessError(1, 'verifier')
            with self.assertRaises(subprocess.CalledProcessError):
                u.authenticate(self.root, envelope(), fetch=False)
            self.assertEqual(list(self.root.iterdir()), [])

    def test_hash_and_linked_version(self):
        data = b'component'
        packed = gzip.compress(data)
        entry = manifest(sha256=sha256(data).hexdigest(), packed=sha256(packed).hexdigest())
        with patch.object(tailnet, 'download', return_value=packed) as get, patch.object(u, 'execute') as run:
            with self.assertRaises(ValueError):
                u.stage(self.root, manifest())
            run.assert_not_called()
            run.return_value = b'1.104.0'
            with self.assertRaises(ValueError):
                u.stage(self.root, entry)
            get.assert_called_with(u.CHANNEL+'VeoVeo-Tailscale-1.108.0-linux-amd64.gz')
            run.side_effect = [b'1.108.0', b'{"state":"ok"}']
            self.assertEqual(u.stage(self.root, entry).read_bytes(), data)

    def test_paused_is_persistent_and_manual_check_only(self):
        self.mgr.configure('auto_off')
        manager = u.Manager(self.node, self.stop)
        self.assertFalse(manager.auto)
        manager.configure('check')
        with patch.object(tailnet, 'download', return_value=b'feed'), patch.object(
                u, 'authenticate', return_value=manifest()), patch.object(u, 'stage') as stage:
            manager.check()
            stage.assert_not_called()
            self.assertEqual(manager.phase, 'paused')
            self.assertEqual(manager.latest, '1.108.0')
        manager.configure('auto_on')
        self.assertTrue(u.Manager(self.node, self.stop).auto)

    def test_failed_check_and_cancellation_do_not_restart(self):
        proc = self.node.process = Mock()
        with patch.object(tailnet, 'download', side_effect=TimeoutError):
            self.mgr.check()
            self.assertEqual(self.mgr.phase, 'error')
            self.assertGreater(self.mgr.next_check, time.monotonic())
        with patch.object(tailnet, 'download', return_value=b'feed'), patch.object(
                u, 'authenticate', return_value=manifest()), patch.object(
                u, 'stage', side_effect=lambda *args: self.stop.set()):
            self.mgr.check()
            self.assertIsNone(self.mgr.pending)
        self.assertEqual(proc.mock_calls, [])

    def test_busy_or_late_ack_never_commits(self):
        m = self.mgr
        m.pending = ('path', manifest(), b'envelope')
        self.node.process = Mock()
        self.node.process.poll.return_value = None
        self.node.info = dict(state='online', ip='100.75.1.1')
        self.assertFalse(m.signal('drained'))
        m.request_drain()
        self.assertTrue(m.signal('busy'))
        self.assertEqual(m.phase, 'pending')
        self.assertIsNone(m.trial)
        m.request_drain()
        m.drain_by = 0
        self.assertTrue(m.signal('drained'))
        self.assertIsNone(m.trial)
        self.node.process.kill.assert_not_called()
        self.assertFalse((self.root/'active.json').exists())

    def test_missing_drain_reply_backs_off_and_retries_without_killing_viewer(self):
        m = self.mgr
        m.pending = ('path', manifest(), b'envelope')
        proc = self.node.process = Mock()
        proc.poll.return_value = None
        self.node.info = dict(state='online', ip='100.75.1.1')
        m.next_check = time.monotonic() + u.DAY
        m.request_drain()
        m.drain_by = 0
        m.wake.set()
        with patch.object(self.stop, 'is_set', side_effect=[False, False, True]):
            m.monitor()
        self.assertFalse(m.draining)
        self.assertEqual(m.phase, 'error')
        self.assertGreater(m.next_attempt, time.monotonic())
        self.assertTrue(m.signal('busy'))
        self.assertIsNone(m.trial)
        m.next_attempt = 0
        m.wake.set()
        with patch.object(self.stop, 'is_set', side_effect=[False, False, True]):
            m.monitor()
        self.assertEqual(proc.stdin.write.call_count, 2)
        self.assertTrue(m.signal('drained'))
        self.assertIsNotNone(m.trial)
        proc.terminate.assert_not_called()
        proc.kill.assert_not_called()

    def test_timeout_or_wrong_identity_quarantines_candidate(self):
        for info in [dict(state='login'), dict(state='online', ip='100.80.2.2'), dict(state='starting')]:
            m = u.Manager(self.node, self.stop)
            self.node.info = info
            m.trial = ('path', manifest(), b'trial')
            m.expected = '100.75.1.1'
            m.deadline = 0 if info['state'] == 'starting' else time.monotonic()+20
            m.observe(time.monotonic())
            self.assertIsNone(m.trial)
            self.assertEqual(m.phase, 'rollback')
            self.assertFalse((self.root/'active.json').exists())
            self.assertEqual(u.read(self.root/'rejected'), b'd'*64)
        restored = u.Manager(self.node, self.stop)
        restored.load()
        with patch.object(tailnet, 'download', return_value=b'feed'), patch.object(
                u, 'authenticate', return_value=manifest()), patch.object(u, 'stage') as stage:
            restored.check()
            stage.assert_not_called()
            self.assertEqual(restored.phase, 'rollback')

    def test_restart_resolves_unfinished_or_committed_migration(self):
        state = self.root/'state'
        state.mkdir(mode=0o700)
        marker = state/'fixture'
        marker.write_text('original')
        digest = manifest()['sha256']
        for committed in (None, ('path', manifest(), b'trial')):
            u.snapshot(self.root, digest)
            marker.write_text('changed')
            u.recover(self.root, committed)
            self.assertEqual(marker.read_text(), 'changed' if committed else 'original')
            self.assertEqual(list(self.root.iterdir()), [state])

    def test_offline_resume_requires_verified_selection(self):
        raw = b'fixture'
        file = self.root/('client-' + sha256(raw).hexdigest())
        file.write_bytes(raw)
        file.chmod(0o500)
        u.atomic(self.root/'active.json', b'selection')
        with patch.object(u, 'authenticate', return_value=manifest(sha256=sha256(raw).hexdigest())) as verify:
            self.mgr.load()
            verify.assert_called_once_with(self.root, b'selection', fetch=False)
            self.assertEqual(self.mgr.library, '1.108.0')
            file.unlink()
            rebooted = u.Manager(self.node, self.stop)
            rebooted.load()
            self.assertEqual(rebooted.library, u.BASE)
