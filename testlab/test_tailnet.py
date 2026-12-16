"""Isolated checks for private viewing. No connection to a real tailnet."""
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from nvr import api, tailnet


class Access(unittest.TestCase):
    def setUp(self):
        self.h = object.__new__(api.Handler)
        self.h.session = lambda: {'user': 'owner'}
        self.h.headers = {'Host': 'recorder:8099', 'Content-Length': '21',
                          'Origin': 'http://recorder:8099', 'Content-Type': 'application/json'}
        self.h.command = 'POST'
        self.h.path = '/api/tailscale'
        self.h.body_json = lambda: {'action': 'enable'}
        self.h.send_json = lambda obj, status=200, **kw: (status, obj)
        owner = patch.object(api.first_run, 'administrator', return_value='owner')
        owner.start()
        self.addCleanup(owner.stop)

    def test_local_permission(self):
        with patch.object(tailnet.node, 'action', return_value={'ok': True}) as action:
            for key, val in [('Origin', 'http://other'), ('Content-Type', 'text/plain'),
                             ('X-VeoVeo-Remote', '1'), ('Sec-Fetch-Site', 'cross-site')]:
                with patch.dict(self.h.headers, {key: val}):
                    self.assertEqual(self.h.do_POST()[0], 403)
            with patch.dict(self.h.headers, {'Content-Length': '999'}):
                self.assertEqual(self.h.do_POST()[0], 413)
            action.assert_not_called()
            self.assertEqual(self.h.do_POST()[0], 200)
            action.assert_called_once_with('enable')
            self.h.session = lambda: None
            self.assertEqual(self.h.do_POST()[0], 401)
            self.h.session = lambda: {'user': 'other'}
            self.assertEqual(self.h.do_POST()[0], 403)
            self.h.command = 'GET'
            self.assertEqual(self.h.api_get(self.h.path, {})[0], 403)

    def test_remote_is_read_only_and_redacts_sign_in(self):
        self.h.command = 'GET'
        with patch.object(tailnet.node, 'status', return_value={'state': 'login', 'url': 'private'}):
            self.assertEqual(self.h.api_get(self.h.path, {})[1]['url'], 'private')
            self.h.headers['X-VeoVeo-Remote'] = '1'
            self.assertEqual(self.h.api_get(self.h.path, {})[1],
                             {'ok': True, 'enabled': True, 'state': 'remote'})

    def test_event_validation(self):
        for address in ('100.63.255.255', '100.128.1.1', '100.100.100.100', '127.0.0.1', 'invalid'):
            with self.assertRaises(ValueError):
                tailnet.event(json.dumps({'state': 'online', 'ip': address}))
        for url in ('https://other.invalid/a/test', 'https://login.tailscale.com/a/test?q=1'):
            with self.assertRaises(ValueError):
                tailnet.event(json.dumps({'state': 'login', 'url': url}))
        msg = {'state': 'login', 'url': 'https://login.tailscale.com/a/test'}
        self.assertEqual(tailnet.event(json.dumps(msg)), msg)
        self.assertEqual(tailnet.event(json.dumps(dict(msg, state='approval'))), {'state': 'approval'})
        with self.assertRaises(ValueError):
            tailnet.Redirect().redirect_request(None, None, 302, '', {}, 'https://other.invalid/test')

    def test_dsm_only(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(tailnet.supported())
            self.assertEqual(tailnet.node.status()['state'], 'unsupported')
            with self.assertRaises(ValueError):
                tailnet.node.action('enable')


@unittest.skipUnless(os.name == 'posix', 'Synology uses POSIX permissions')
class Lifecycle(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.node = tailnet.Node(Path(self.tmp.name) / 'private')
        # The fixture consumes its parent pipe until EOF, like the real client.
        script = b"""#!/bin/sh
echo '{"state":"online","ip":"100.80.1.2"}'
read line
exit 0
"""
        self.data = gzip.compress(script)
        mock = patch.multiple(tailnet, supported=lambda: True, PACKED_SHA256=sha256(self.data).hexdigest(),
                              SHA256=sha256(script).hexdigest())
        mock.start()
        self.addCleanup(mock.stop)
        self.addCleanup(self.node.shutdown)

    def wait(self, state):
        for _ in range(200):
            if self.node.status()['state'] == state:
                return
            time.sleep(.02)
        self.fail(self.node.status()['state'])

    def test_enable_restart_disable(self):
        with patch.object(tailnet, 'download', return_value=self.data) as get:
            self.node.resume()
            self.assertFalse(self.node.status()['enabled'])
            self.assertFalse(self.node.root.exists())
            self.node.action('enable')
            self.wait('online')
            self.assertEqual(self.node.status()['ip'], '100.80.1.2')
            self.node.action('enable')
            self.node.shutdown()
            self.node.resume()
            self.wait('online')
            get.assert_called_once()
            proc = self.node.process
            self.node.action('disable')
            self.assertEqual(proc.returncode, 0)
            self.node.resume()
            self.assertFalse(self.node.status()['enabled'])
            self.assertEqual(self.node.status()['ip'], '')

    def test_verify_both_pins(self):
        with patch.object(tailnet, 'download', return_value=b'bad'):
            self.node.action('enable')
            self.wait('error')
            self.assertEqual(self.node.status()['error'], 'verify')
        with patch.object(tailnet, 'SHA256', '0'*64), patch.object(tailnet, 'download', return_value=self.data):
            self.node.action('retry')
            self.wait('error')
            self.assertFalse((self.node.root / 'client').exists())
            self.assertIsNone(self.node.process)

    def test_cancel_during_download(self):
        started, done = threading.Event(), threading.Event()
        def delayed():
            started.set()
            done.wait(3)
            return self.data
        with patch.object(tailnet, 'download', delayed):
            self.node.action('enable')
            self.assertTrue(started.wait(2))
            self.node.action('disable')
            done.set()
            self.assertFalse(self.node.flag.exists())
            self.assertEqual(self.node.status()['state'], 'off')

    def test_reject_symlink(self):
        self.node.root.symlink_to(self.tmp.name, target_is_directory=True)
        self.assertEqual(self.node.action('enable')['state'], 'error')
        self.assertFalse(self.node.flag.exists())
