"""Synology owner recovery and WebAuthn boundaries, isolated from the real recorder."""
import json
import os
from pathlib import Path
import secrets
import select
import subprocess
import sys
import socket
import stat
import struct
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from nvr import api, common as C, dsm_recovery as console, first_run, passkeys, tailnet
from testlab import test_dsm_account as fixture


class Access(unittest.TestCase):
    write_enrollment = fixture.DSMAccount.write_enrollment
    start = fixture.DSMAccount.start
    post = fixture.DSMAccount.post
    sign_in = fixture.DSMAccount.sign_in

    def token(self):
        return fixture.DSMAccount.token(self)

    def setUp(self):
        fixture.DSMAccount.setUp(self)
        self.enterContext(patch.object(tailnet, 'supported', return_value=True))
        self.enterContext(patch.object(passkeys, 'pending', passkeys.OrderedDict()))
        self.start()
        self.sign_in()
        password = secrets.token_urlsafe(24)
        self.values = dict(password=password, confirm=password)
        self.site = 'recorder.' + 'tail-scale.ts.net'

    def test_private_reset_preserves_owner_cameras_and_recordings(self):
        db = C.db()
        db.execute("INSERT INTO cameras(id,name) VALUES ('a','offline')")
        db.execute("INSERT INTO segments(cam,path,start_ms,dur_ms,size) VALUES ('a','fixture',1,5000,10)")
        C.set_setting(first_run.RECOVERY_SAVED, '1')
        previous = self.token()
        C.set_setting(first_run.PASSKEYS, '{"keys":[{}]}')
        passkeys.pending['pending'] = {}
        result = api.console_reset(self.values)
        self.assertEqual(result, {'ok': True, 'user': self.user})
        self.assertFalse(api.SESSIONS or self.handler.session() or passkeys.pending)
        self.assertFalse(db.execute('SELECT 1 FROM sessions').fetchone())
        self.assertFalse(C.setting(first_run.PASSKEYS))
        self.assertEqual(C.setting(first_run.RECOVERY_SAVED), '0')
        self.assertNotEqual(self.token(), previous)
        self.assertEqual(first_run.recover(dict(self.values, recovery=previous, user=self.user), api.WEB_DIR), 'recovery')
        self.assertEqual(self.post('/api/login', dict(user=self.user, password=self.password))[0], 401)
        self.password = self.values['password']
        self.sign_in()
        self.assertEqual(db.execute('SELECT name FROM cameras').fetchone()[0], 'offline')
        self.assertEqual(db.execute('SELECT path FROM segments').fetchone()[0], 'fixture')
        self.assertNotIn(self.password, self.log.getvalue())
        self.assertNotIn(self.password, str([tuple(row) for row in db.execute('SELECT * FROM log')]))

    def test_busy_unsupported_and_invalid_do_not_change_account(self):
        before = self.token()
        with patch.object(api, '_active_changes', 1):
            self.assertFalse(api.console_reset(self.values)['ok'])
        with patch.object(tailnet, 'supported', return_value=False):
            self.assertFalse(api.console_reset(self.values)['ok'])
        self.assertFalse(api.console_reset(dict(self.values, confirm=''))['ok'])
        self.assertEqual(self.post('/api/recover', self.values)[0], 400)
        self.assertEqual(self.token(), before)
        self.assertTrue(self.handler.session())
        self.live.assert_not_called()

    def test_private_socket(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir='/tmp')))
        path = folder / 'console.sock'
        folder.chmod(0o755)
        with self.assertRaises(PermissionError):
            console.start(path, console.Console)
        folder.chmod(0o700)
        path.write_bytes(b'other')
        with self.assertRaises(PermissionError):
            console.start(path, console.Console)
        path.unlink()
        if not hasattr(socket, 'SO_PEERCRED'):
            self.enterContext(patch.object(console, 'peer_allowed', return_value=True))
        server = console.start(path, console.Console)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(5)
            client.connect(str(path))
            client.sendall(json.dumps(self.values).encode() + b'\n')
            self.assertEqual(json.loads(client.recv(512)), dict(ok=True, user=self.user))
        self.assertFalse(self.handler.session())
        self.password = self.values['password']
        self.sign_in()

    def test_peer_identity_and_tty(self):
        peer = Mock()
        with patch.object(socket, 'SO_PEERCRED', 17, create=True):
            for uid in (0, os.geteuid(), os.geteuid()+1):
                peer.getsockopt.return_value = struct.pack('3i', 123, uid, 5)
                self.assertEqual(console.peer_allowed(peer), uid in (0, os.geteuid()))
                self.assertEqual(console.peer_allowed(peer, server_uid=5), uid == 5)
        with patch.object(console.sys.stdin, 'isatty', return_value=False):
            with self.assertRaises(PermissionError):
                console.prompt(console.CONSOLE)

    def test_consent_tied_to_displayed_name(self):
        node = tailnet.Node(self.private)
        node.stop = threading.Event()
        node.info = {'state': 'online', 'dns': self.site}
        flag = self.private / 'https-host'
        for wrong in (None, 'other.invalid'):
            with self.assertRaises(ValueError):
                node.action('https_on', approved_dns=wrong)
        self.assertFalse(flag.exists())
        node.action('https_on', approved_dns=self.site)
        self.assertEqual(flag.read_text(), self.site)
        self.assertEqual(stat.S_IMODE(flag.stat().st_mode), 0o600)
        node.action('https_off')
        self.assertFalse(flag.exists())

    def test_private_https_origin_expiry_and_single_use(self):
        route = '/api/passkeys'
        data = {'action': 'login'}
        h = self.handler
        self.enterContext(patch.object(tailnet.node, 'secure_host', return_value=self.site))
        helper = self.enterContext(patch.object(passkeys, 'helper', return_value={'options': {}, 'session': {}}))
        self.headers.update({'Host': self.site, 'Origin': 'https://' + self.site, 'X-Forwarded-Proto': 'https'})
        self.assertEqual(self.post(route, data)[0], 403)
        h.via_tls = True
        for wrong in [{'Origin': 'http://' + self.site}, {'Host': 'wrong.invalid'}, {'Content-Length': '65536'},
                      {'Sec-Fetch-Site': 'cross-site'}, {'Content-Type': 'text/plain'}]:
            with patch.dict(self.headers, wrong):
                self.assertEqual(self.post(route, data)[0], 403)
        self.assertEqual(self.post(route, {'action': 'register'})[0], 403)
        helper.assert_not_called()
        self.headers['Cookie'] = h.cookie_name() + '=' + next(iter(api.SESSIONS))
        self.assertEqual(self.post(route, {'action': 'register', 'name': 'Test', 'current': ''})[1]['code'], 'current')
        self.assertEqual(self.post(route, data)[0], 200)
        nonce = next(iter(passkeys.pending))
        self.headers['Cookie'] = passkeys.FLOW + '=' + nonce
        passkeys.pending[nonce]['until'] = 0
        end = dict(action='login-finish', credential={})
        self.assertEqual(self.post(route, end)[1]['code'], 'expired')
        self.assertFalse(passkeys.pending)
        self.assertEqual(self.post(route, end)[1]['code'], 'expired')
        helper.assert_called_once()

    def test_pending_registration_invalidated_by_reset(self):
        self.enterContext(patch.object(tailnet.node, 'secure_host', return_value=self.site))
        self.handler.via_tls = True
        self.headers.update({'Host': self.site, 'Origin': 'https://' + self.site,
                             'Cookie': self.handler.cookie_name() + '=' + next(iter(api.SESSIONS))})
        with patch.object(passkeys, 'helper', return_value={'options': {}, 'session': {}}):
            data = dict(action='register', current=self.password, name='Device')
            self.assertEqual(self.post('/api/passkeys', data)[0], 200)
            self.headers['Cookie'] += '; ' + passkeys.FLOW + '=' + next(iter(passkeys.pending))
            self.assertTrue(api.console_reset(self.values)['ok'])
            self.assertEqual(self.post('/api/passkeys', dict(action='register-finish', credential={}))[0], 403)
            self.assertFalse(passkeys.record()['keys'])
    def test_interactive_prompt(self):
        import pty
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir='/tmp')))
        path = folder / 'console.sock'
        code = ("import runpy,sys,pathlib; "
                "prompt=runpy.run_path(sys.argv[1])['prompt']; ")
        if not hasattr(socket, 'SO_PEERCRED'):
            # macOS lacks the Linux-only UID check. CI exercises both real ends.
            self.enterContext(patch.object(console, 'peer_allowed', return_value=True))
            code += "prompt.__globals__['peer_allowed']=lambda *a,**k: True; "
        server = console.start(path, console.Console)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        code += "sys.exit(0 if prompt(pathlib.Path(sys.argv[2])) else 1)"
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        with subprocess.Popen([sys.executable, '-IB', '-c', code, console.__file__, str(path)],
                              stdin=slave, stdout=slave, stderr=slave, start_new_session=True) as proc:
            output = bytearray()

            def expect(marker):
                while marker not in output:
                    if not select.select([master], [], [], 5)[0] or len(output) > 8192:
                        self.fail('Interactive recovery did not progress')
                    output.extend(os.read(master, 4096))
            try:
                expect(b'para continuar: ')
                os.write(master, b'RESET\n')
                value = self.values['password'].encode()
                for text in (b'12', b'Confirmar: '):
                    expect(text)
                    os.write(master, value + b'\n')
                expect(b'nuevo archivo')
                self.assertEqual(proc.wait(5), 0)
                self.assertFalse(value in output)
                self.assertIn(self.user.encode(), output)
            finally:
                if proc.poll() is None:
                    proc.terminate()
        self.assertFalse(self.handler.session())
