"""New-recorder account contract. No network or existing installation."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr
from io import StringIO
import json
import os
from pathlib import Path
import secrets
import threading
import unittest
from unittest.mock import patch

from nvr import api, common as C, first_run
from testlab import test_api


class FirstRun(unittest.TestCase):
    post = test_api.APIContract.post

    def setUp(self):
        test_api.APIContract.setUp(self)
        directory = Path(C.DATA_DIR) / 'setup'
        self.file = directory / first_run.FILENAME
        env = patch.dict(os.environ, NVR_PASSWORD='', VEO_SETUP_DIR=str(directory))
        env.start()
        self.addCleanup(env.stop)
        self.handler.session = lambda: None
        self.handler.headers = {'Content-Type': 'application/json', 'Content-Length': '180',
                                'Host': 'local.invalid', 'Origin': 'http://local.invalid'}
        self.password = secrets.token_urlsafe(18)
        self.log = StringIO()
        logs = redirect_stderr(self.log)
        logs.__enter__()
        self.addCleanup(logs.__exit__, None, None, None)

    def provision(self):
        api.bootstrap_user()
        self.code = self.file.read_text().strip()
        return dict(code=self.code, password=self.password, confirm=self.password)

    def test_restart_and_claim(self):
        data = self.provision()
        self.assertRegex(self.code, r'^[A-Za-z0-9_-]{32}$')
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(self.code, C.setting(first_run.KEY))
        C.close_db()
        self.addCleanup(C.close_db)
        api.bootstrap_user()
        self.assertEqual(self.file.read_text().strip(), self.code)
        self.handler.path = '/api/state'
        status, response = self.handler.do_GET()
        self.assertEqual((status, response.get('setup_required')), (401, True))
        self.assertNotIn(self.code, json.dumps(response))
        for bad, error in [
            (dict(data, code=secrets.token_urlsafe(24)), 'code'),
            (dict(data, code=None), 'code'),
            (dict(data, password='A'*11, confirm='A'*11), 'password'),
            (dict(data, password=' '*14, confirm=' '*14), 'password'),
            (dict(data, password=self.code, confirm=self.code), 'password'),
            (dict(data, confirm='other'), 'confirm')
        ]:
            status, response = self.post('/api/setup', bad)
            self.assertEqual((status, response['code']), (400, error))
            self.assertTrue(first_run.pending() and self.file.exists())
        with patch.object(api, 'SESSIONS', {}):
            self.handler.send_json = lambda result, headers: (result, headers)
            result, headers = self.post('/api/setup', data)
            self.assertEqual(result, {'ok': True, 'user': 'admin'})
            self.assertIn('HttpOnly; SameSite=Strict', headers['Set-Cookie'])
            self.assertEqual(len(api.SESSIONS), 1)
        self.assertFalse(self.file.exists())
        self.assertIsNone(C.setting(first_run.KEY))
        self.assertFalse(first_run.pending())
        self.assertEqual(first_run.claim(data), 'closed')
        api.bootstrap_user()
        self.assertFalse(self.file.exists())
        logs = self.log.getvalue()+str([tuple(row) for row in C.db().execute('SELECT * FROM log')])
        for private in (self.code, self.password):
            self.assertNotIn(private, logs)

    def test_closed_and_same_origin_only(self):
        data = self.provision()
        for extra, code in [({'Sec-Fetch-Site':'cross-site'}, 403),
                            ({'Origin':'http://different.invalid'}, 403),
                            ({'Content-Type':'text/plain'}, 403),
                            ({'Content-Length':'9000'}, 413)]:
            with patch.dict(self.handler.headers, extra):
                self.assertEqual(self.post('/api/setup', data)[0], code)
        self.assertTrue(first_run.pending())
        self.assertIsNone(first_run.claim(data))
        self.assertEqual(self.post('/api/setup', data)[0], 409)

    def test_updater_readiness_while_waiting_for_first_account(self):
        with patch.object(api, 'ThreadingHTTPServer') as server, \
                patch.object(api.update_client, 'ready') as ready, \
                patch.object(api.monitor, 'start'), patch.object(api.realtime, 'shutdown'), \
                patch.object(api.preview, 'shutdown'):
            api.main()
            ready.assert_called_once_with()
            server.return_value.serve_forever.assert_called_once_with()
        self.assertTrue(self.file.is_file() and first_run.pending())
        self.assertEqual(C.db().execute('SELECT count(*) FROM users').fetchone()[0], 0)

    def test_concurrent_claim(self):
        self.provision()
        barrier = threading.Barrier(2)
        def worker(password):
            try:
                barrier.wait(timeout=5)
                return first_run.claim(dict(code=self.code, password=password, confirm=password))
            finally:
                C.close_db()
        with ThreadPoolExecutor(max_workers=2) as pool:
            secrets_for_test = [secrets.token_urlsafe(20) for _ in range(2)]
            results = list(pool.map(worker, secrets_for_test))
        self.assertCountEqual(results, [None, 'closed'])
        rows = C.db().execute('SELECT * FROM users').fetchall()
        self.assertEqual(len(rows), 1)
        self.assertTrue(C.check_password(secrets_for_test[results.index(None)], rows[0]['hash'], rows[0]['salt']))
        self.assertFalse(self.file.exists())

    def test_foreign_file_and_symlink_untouched(self):
        data = self.provision()
        other = self.file.with_name('other.txt')
        self.file.rename(other)
        self.file.symlink_to(other)
        self.assertEqual(first_run.claim(data), 'file')
        with self.assertRaises(RuntimeError):
            api.bootstrap_user()
        self.assertTrue(self.file.is_symlink())
        self.file.unlink()
        self.file.write_text('belongs to another application')
        self.assertEqual(first_run.claim(data), 'file')
        with self.assertRaises(RuntimeError):
            api.bootstrap_user()
        self.assertEqual(self.file.read_text(), 'belongs to another application')
        self.assertEqual(other.read_text().strip(), self.code)

    def test_missing_file_rotates_and_env_can_complete(self):
        data = self.provision()
        self.file.unlink()
        api.bootstrap_user()
        self.assertEqual(first_run.claim(data), 'code')
        with patch.dict(os.environ, NVR_PASSWORD=self.password):
            api.bootstrap_user()
        self.assertFalse(first_run.pending())
        self.assertFalse(self.file.exists())

    def test_reject_public_directory(self):
        with patch.object(api, 'WEB_DIR', C.DATA_DIR), self.assertRaises(RuntimeError):
            api.bootstrap_user()
        self.assertFalse(self.file.exists())


if __name__ == '__main__':
    unittest.main()
