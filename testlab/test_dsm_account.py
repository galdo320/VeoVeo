"""Exercise Package Center enrollment and local recovery with disposable data only."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr
from hashlib import pbkdf2_hmac
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import secrets
import sqlite3
import stat
import threading
import unittest
from unittest.mock import patch

from nvr import api, common as C, first_run
from testlab import test_api


class DSMAccount(unittest.TestCase):
    post = test_api.APIContract.post

    def setUp(self):
        test_api.APIContract.setUp(self)
        self.private = Path(C.DATA_DIR) / 'private' / 'setup'
        self.private.mkdir(mode=0o700, parents=True)
        self.file = self.private / 'VeoVeo-Recovery.txt'
        self.enrollment = Path(C.DATA_DIR) / 'enrollment' / 'admin'
        self.enrollment.parent.mkdir(mode=0o700)
        self.enterContext(patch.dict(os.environ, VEO_DSM_ACCOUNT=str(self.enrollment),
                                     VEO_SETUP_DIR=str(self.private), NVR_PASSWORD='ignored-on-DSM'))
        self.enterContext(patch.multiple(api, SESSIONS={}, _session_epoch=0))
        self.enterContext(patch.object(api.time, 'sleep'))
        self.live = self.enterContext(patch.object(api.realtime, 'shutdown'))
        self.preview = self.enterContext(patch.object(api.preview, 'shutdown'))
        self.log = self.enterContext(redirect_stderr(StringIO()))
        self.user = 'Recorder.Owner-1'
        self.password = 'Příliš-' + secrets.token_urlsafe(16)
        self.headers = {'Content-Type': 'application/json', 'Content-Length': '260',
                        'Origin': 'http://local.invalid', 'Host': 'local.invalid'}
        del self.handler.session
        self.handler.headers = self.headers

    def write_enrollment(self, content):
        self.enrollment.write_bytes(content)
        self.enrollment.chmod(0o600)

    def start(self, salt_bytes=16):
        salt = secrets.token_bytes(salt_bytes)
        proof = pbkdf2_hmac('sha256', self.password.encode(), salt, 600000, 32)
        self.write_enrollment(f'{self.user}\n{salt.hex().upper()}\n{proof.hex().upper()}\n'.encode())
        api.bootstrap_user()
        self.assertFalse(self.enrollment.exists())
        self.assertFalse((self.private / first_run.FILENAME).exists())
        self.assertRegex(self.file.read_bytes(), rb'^[A-Za-z0-9_-]{43}\n\Z')
        self.assertEqual(stat.S_IMODE(self.file.stat().st_mode), 0o600)
        self.assertEqual(self.file.stat().st_uid, self.private.stat().st_uid)
        self.assertEqual(first_run.administrator(), self.user)
        self.assertNotIn(self.token(), C.setting(first_run.RECOVERY_KEY))

    def token(self):
        return self.file.read_text('ascii').strip()

    def request(self):
        password = secrets.token_urlsafe(20)
        return dict(user='other_owner', password=password, confirm=password, recovery=self.token())

    def sign_in(self):
        self.assertEqual(self.post('/api/login', dict(user=self.user, password=self.password))[0], 200)
        self.headers['Cookie'] = 'nvrsid=' + next(iter(api.SESSIONS))

    def test_settings_changes_username_password_or_both_and_keeps_recovery(self):
        self.start()
        db = C.db()
        db.execute("INSERT INTO cameras(id,name) VALUES ('a','offline')")
        db.execute("INSERT INTO segments(cam,path,start_ms,dur_ms,size) VALUES ('a','fixture',1,5000,10)")
        C.set_setting(first_run.RECOVERY_SAVED, '1')
        token, verifier = self.token(), C.setting(first_run.RECOVERY_KEY)
        original = db.execute('SELECT * FROM users').fetchone()
        private = [self.password, self.user, token]
        for i, fields in enumerate([dict(user='new-owner', password='', confirm=''),
                                    dict(password=secrets.token_urlsafe(18)),
                                    dict(user='Final.Owner', password=secrets.token_urlsafe(18))], 1):
            self.sign_in()
            self.handler.path = '/api/me'
            self.assertEqual(self.handler.do_GET(), (200, {'user': self.user, 'admin': True}))
            previous = dict(user=self.user, password=self.password)
            self.assertEqual(self.post('/api/login', previous)[0], 200)
            self.assertEqual(len(api.SESSIONS), 2)
            fields.update(current=self.password, confirm=fields['password'])
            self.assertEqual(self.post('/api/account', fields), (200, {'ok': True}))
            self.assertFalse(api.SESSIONS)
            self.assertIsNone(self.handler.session())
            self.assertFalse(db.execute('SELECT * FROM sessions').fetchall())
            self.assertEqual(api._session_epoch, i)
            self.assertEqual(self.live.call_count, i)
            self.assertEqual(self.preview.call_count, i)
            self.assertEqual(self.post('/api/login', previous)[0], 401)
            self.user = fields.get('user', self.user)
            self.password = fields['password'] or self.password
            private.extend([self.user, self.password])
            api.bootstrap_user()
            self.assertEqual(first_run.administrator(), self.user)
            updated = db.execute('SELECT * FROM users').fetchone()
            self.assertEqual(updated['created_ms'], original['created_ms'])
            if not fields['password']:
                self.assertEqual(updated['hash'], original['hash'])
                self.assertEqual(updated['salt'], original['salt'])
            self.assertEqual(self.token(), token)
            self.assertEqual(C.setting(first_run.RECOVERY_KEY), verifier)
            self.assertEqual(C.setting(first_run.RECOVERY_SAVED), '1')
        self.sign_in()
        self.handler.path = '/api/log'
        logs = self.log.getvalue() + json.dumps(self.handler.do_GET())
        for value in private:
            self.assertNotIn(value, logs)
        self.assertEqual(db.execute('SELECT name FROM cameras').fetchone()[0], 'offline')
        self.assertEqual(db.execute('SELECT path FROM segments').fetchone()[0], 'fixture')
        self.assertEqual(self.post('/api/recover', dict(self.request(), recovery=token))[0], 200)

    def test_settings_requires_admin_current_password_and_valid_changes(self):
        self.start()
        account = dict(user='new-admin', current=self.password)
        self.assertEqual(self.post('/api/account', account), (401, {'ok': False, 'code': 'session'}))
        self.sign_in()
        original = C.db().execute('SELECT * FROM users').fetchone()
        C.db().execute("INSERT INTO users(name) VALUES ('taken')")
        with patch.object(C, 'check_password') as verify:
            with patch.object(self.handler, 'session', return_value={'user': 'taken'}):
                self.handler.path = '/api/me'
                self.assertEqual(self.handler.do_GET(), (200, {'user': 'taken', 'admin': False}))
                self.assertEqual(self.post('/api/account', account), (403, {'ok': False, 'code': 'admin'}))
            with api._login_slots, api._login_slots:
                self.assertEqual(self.post('/api/account', account), (429, {'ok': False, 'code': 'busy'}))
            with patch.object(api, '_active_changes', 1):
                self.assertEqual(self.post('/api/account', account), (429, {'ok': False, 'code': 'busy'}))
            verify.assert_not_called()
        self.assertEqual(self.post('/api/account', dict(account, current='wrong')),
                         (400, {'ok': False, 'code': 'current'}))
        with patch.object(C, 'check_password', return_value=True):
            for code, fields in [('user', dict(user='')), ('user', dict(user='taken')),
                                 ('user', dict(user='invalid username')), ('password', dict(password=self.token())),
                                 ('password', dict(password='short')), ('password', dict(password='x' * 257)),
                                 ('password', dict(user=self.user, password=self.user)),
                                 ('confirm', dict(confirm='orphan')), ('confirm', dict(password=self.password)),
                                 ('unchanged', dict(user=self.user))]:
                with self.subTest(code=code):
                    self.assertEqual(self.post('/api/account', dict(account, **fields)),
                                     (400, {'ok': False, 'code': code}))
        self.assertEqual(original, C.db().execute('SELECT * FROM users WHERE name=?', (self.user,)).fetchone())
        self.assertIsNotNone(self.handler.session())
        self.live.assert_not_called()

    def test_settings_atomic_failure_and_revocation(self):
        self.start()
        self.sign_in()
        account = dict(user='new-owner', current=self.password)
        db = C.db()
        db.execute("""CREATE TRIGGER deny_delete BEFORE DELETE ON sessions
                      BEGIN SELECT RAISE(ABORT, 'offline'); END""")
        self.assertEqual(self.post('/api/account', account), (503, {'ok': False, 'code': 'storage'}))
        self.assertEqual(first_run.administrator(), self.user)
        self.assertEqual(db.execute('SELECT name FROM users').fetchone()[0], self.user)
        self.assertIsNotNone(self.handler.session())
        db.execute('DROP TRIGGER deny_delete')
        def revoke(*args):
            db.execute('DELETE FROM sessions')
            return True
        with patch.object(C, 'check_password', side_effect=revoke):
            self.assertEqual(self.post('/api/account', account), (401, {'ok': False, 'code': 'session'}))
        self.assertEqual(first_run.administrator(), self.user)
        self.live.assert_not_called()

    def test_concurrent_account_changes_cannot_reuse_authorization(self):
        self.start()
        self.sign_in()
        barrier = threading.Barrier(2)
        def change(user):
            try:
                return self.handler.login(dict(user=user, current=self.password), action='account')[0]
            finally:
                C.close_db()
        def verify(*args):
            barrier.wait(timeout=3)
            return True
        with patch.object(C, 'check_password', side_effect=verify), ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(list(pool.map(change, ['first', 'second'])), [200, 401])
        self.live.assert_called_once_with()
        self.preview.assert_called_once_with()

    def test_settings_also_supports_desktop_owner(self):
        with patch.dict(os.environ, VEO_DSM_ACCOUNT='', NVR_PASSWORD=self.password):
            api.bootstrap_user()
            self.user = 'admin'
            self.sign_in()
            self.assertEqual(self.post('/api/account', dict(user='new-owner', current=self.password))[0], 200)
            api.bootstrap_user()
            self.user = 'new-owner'
            self.sign_in()
            self.assertFalse(first_run.recovery_available())
            self.assertFalse(self.file.exists())

    def test_owner_download_and_reminder(self):
        self.start()
        self.sign_in()
        def state():
            self.handler.path = '/api/state'
            with patch.object(api, 'full_state', side_effect=dict):
                return self.handler.do_GET()
        self.assertEqual(state(), (200, {'recovery_available': True, 'recovery_saved': False}))
        response = {}
        self.handler.send_response = lambda code: response.update(status=code)
        self.handler.send_header = lambda name, value: response.update({name: value})
        self.handler.end_headers = lambda: None
        original = self.file.read_bytes()
        verifier = C.setting(first_run.RECOVERY_KEY)
        self.handler.wfile = BytesIO()
        with patch.object(self.handler.wfile, 'write', side_effect=BrokenPipeError):
            with self.assertRaises(BrokenPipeError):
                self.post('/api/recovery-file', {'password': self.password})
        self.assertFalse(state()[1]['recovery_saved'])
        for _ in range(2):
            self.handler.wfile = BytesIO()
            self.post('/api/recovery-file', {'password': self.password})
            self.assertEqual(response['status'], 200)
            self.assertEqual(response['Content-Length'], '44')
            self.assertEqual(response['Cache-Control'], 'no-store')
            self.assertEqual(response['Content-Disposition'], 'attachment; filename="VeoVeo-Recovery.txt"')
            self.assertEqual(response['Content-Type'].split(';')[0], 'text/plain')
            self.assertEqual(self.handler.wfile.getvalue(), original)
            self.assertEqual(self.file.read_bytes(), original)
            self.assertEqual(C.setting(first_run.RECOVERY_KEY), verifier)
            self.assertEqual(len(api.SESSIONS), 1)
            self.assertEqual(state(), (200, {'recovery_available': True, 'recovery_saved': True}))
        api.bootstrap_user()
        self.assertTrue(state()[1]['recovery_saved'])
        self.handler.path = '/api/log'
        logs = self.log.getvalue() + json.dumps(self.handler.do_GET())
        for private in (self.user, self.password, self.token()):
            self.assertNotIn(private, logs)
        self.file.unlink()
        api.bootstrap_user()
        self.assertFalse(state()[1]['recovery_saved'])
        self.assertNotEqual(self.file.read_bytes(), original)

    def test_download_requires_authenticated_dsm_owner_and_password(self):
        self.start()
        def download(password=None):
            return self.post('/api/recovery-file', dict(password=password or self.password))
        self.assertEqual(download(), (401, {'ok': False, 'code': 'session'}))
        self.sign_in()
        with patch.object(C, 'check_password') as verify:
            with patch.dict(os.environ, VEO_DSM_ACCOUNT=''):
                self.assertEqual(download()[0], 403)
            with patch.object(self.handler, 'session', return_value={'user': 'other'}):
                self.assertEqual(download()[0], 403)
                self.handler.path = '/api/state'
                with patch.object(api, 'full_state', side_effect=dict):
                    self.assertEqual(self.handler.do_GET(), (200, {}))
            with api._login_slots, api._login_slots:
                self.assertEqual(download(), (429, {'ok': False, 'code': 'busy'}))
            verify.assert_not_called()
        with patch.object(first_run, 'recovery_file') as read:
            self.assertEqual(download('incorrect'), (400, {'ok': False, 'code': 'password'}))
            read.assert_not_called()
        self.assertEqual(C.setting(first_run.RECOVERY_SAVED), '0')

    def test_download_fails_closed_on_revocation_or_replaced_file(self):
        self.start()
        self.sign_in()
        def download():
            return self.post('/api/recovery-file', dict(password=self.password))
        old = self.file.with_name('old')
        self.file.rename(old)
        self.file.symlink_to(old)
        self.assertEqual(download(), (503, {'ok': False, 'code': 'generic'}))
        self.file.unlink()
        self.file.write_bytes(old.read_bytes())
        self.file.chmod(0o600)
        self.assertEqual(download()[0], 503)
        old.replace(self.file)
        def revoke(*args):
            C.db().execute('DELETE FROM sessions')
            return True
        with patch.object(C, 'check_password', side_effect=revoke), patch.object(first_run, 'recovery_file') as read:
            self.assertEqual(download(), (401, {'ok': False, 'code': 'session'}))
            read.assert_not_called()
        self.assertEqual(C.setting(first_run.RECOVERY_SAVED), '0')

    def test_enroll_login_and_updates(self):
        self.start(8)
        self.handler.path = '/api/state'
        self.assertEqual(self.handler.do_GET(), (401, {'error': 'sign in required', 'recovery_available': True}))
        self.assertEqual(self.post('/api/setup', {})[0], 409)
        self.assertEqual(self.post('/api/login', {'user': 'admin', 'password': self.password})[0], 401)
        login = {'user': self.user, 'password': self.password}
        self.assertEqual(self.post('/api/login', login), (200, {'ok': True, 'user': self.user}))
        self.headers['Cookie'] = 'nvrsid=' + next(iter(api.SESSIONS))
        self.handler.path = '/api/updates'
        with patch.object(api.update_client, 'rpc', return_value={'current': api.VERSION}):
            self.assertEqual(self.handler.do_GET()[0], 200)
            self.assertEqual(self.post('/api/updates', {'action': 'check'})[0], 200)
        self.handler.session = lambda: {'user': 'admin'}
        self.assertEqual(self.handler.do_GET()[0], 403)
        self.assertEqual(self.post('/api/updates', {'action': 'check'})[0], 403)

    def test_restart_preserves_owner_and_regenerates_a_missing_file(self):
        self.start()
        original = self.token()
        self.write_enrollment(b'not a replacement')
        api.bootstrap_user()
        self.assertEqual(self.enrollment.read_bytes(), b'not a replacement')
        self.assertEqual(self.token(), original)
        self.file.unlink()
        api.bootstrap_user()
        self.assertNotEqual(self.token(), original)
        self.assertEqual(self.post('/api/recover', dict(self.request(), recovery=original))[1]['code'], 'recovery')
        self.assertEqual(self.post('/api/login', dict(user=self.user, password=self.password))[0], 200)

    def test_previous_package_preserves_legacy_account(self):
        with patch.dict(os.environ, VEO_DSM_ACCOUNT='', NVR_PASSWORD=self.password):
            api.bootstrap_user()
            self.assertFalse(first_run.recovery_available())
            self.assertFalse(self.file.exists())
        api.bootstrap_user()
        self.assertTrue(first_run.recovery_available())
        self.assertEqual(first_run.administrator(), 'admin')
        self.assertEqual(self.post('/api/login', dict(password=self.password))[0], 200)

    def test_missing_invalid_or_linked_enrollment_never_opens_web_setup(self):
        with self.assertRaises((RuntimeError, OSError)):
            api.bootstrap_user()
        fixture = b'owner\n' + b'0' * 16 + b'\n' + b'1' * 64 + b'\n'
        for bad in (b'', fixture[:-1], fixture + b'\n', fixture.replace(b'owner', b'@no'),
                    fixture.replace(b'owner', b'ab'), fixture.replace(b'owner', b'x' * 33),
                    fixture.replace(b'owner', b'\xff'), fixture.replace(b'0', b'Z'),
                    fixture.replace(b'0' * 16, b'0' * 24), fixture.replace(b'1' * 64, b'1' * 63)):
            self.write_enrollment(bad)
            with self.assertRaises(RuntimeError):
                api.bootstrap_user()
        self.write_enrollment(fixture)
        self.enrollment.chmod(0o644)
        with self.assertRaises(RuntimeError):
            api.bootstrap_user()
        self.enrollment.chmod(0o600)
        foreign = self.enrollment.with_name('fixture')
        os.link(self.enrollment, foreign)
        with self.assertRaises(RuntimeError):
            api.bootstrap_user()
        self.enrollment.unlink()
        self.enrollment.symlink_to(foreign)
        with self.assertRaises((RuntimeError, OSError)):
            api.bootstrap_user()
        self.assertEqual(foreign.read_bytes(), fixture)
        self.assertFalse(first_run.pending())
        self.assertFalse(first_run.recovery_available())
        self.assertFalse(self.file.exists())
        self.assertEqual(C.db().execute('SELECT COUNT(*) FROM users').fetchone()[0], 0)

    def test_recovery_rejects_foreign_files_and_io_error(self):
        self.start()
        data = self.request()
        old = self.file.with_name('old')
        self.file.rename(old)
        self.file.symlink_to(old)
        self.assertNotEqual(self.post('/api/recover', data)[0], 200)
        self.file.unlink()
        os.link(old, self.file)
        self.assertNotEqual(self.post('/api/recover', data)[0], 200)
        self.file.unlink()
        self.file.write_bytes(old.read_bytes())
        self.file.chmod(0o600)
        self.assertNotEqual(self.post('/api/recover', data)[0], 200)
        old.replace(self.file)
        self.file.chmod(0o644)
        self.assertNotEqual(self.post('/api/recover', data)[0], 200)
        self.file.chmod(0o600)
        with patch.object(os, 'replace', side_effect=OSError('read only')):
            self.assertEqual(self.post('/api/recover', data)[1]['code'], 'generic')
        self.assertEqual(first_run.administrator(), self.user)
        self.assertEqual(self.token(), data['recovery'])
        self.assertEqual(list(self.private.iterdir()), [self.file])
        self.live.assert_not_called()

    def test_validation_and_origin_checks(self):
        self.start()
        data = self.request()
        for fields, status in [({'Origin': ''}, 403), ({'Host': ''}, 403), ({'Origin': 'http://different.invalid'}, 403),
                               ({'Sec-Fetch-Site': 'cross-site'}, 403),
                               ({'Content-Type': 'text/plain'}, 403), ({'Content-Length': '9000'}, 413)]:
            with patch.dict(self.headers, fields):
                self.assertEqual(self.post('/api/recover', data)[0], status)
                self.assertEqual(self.post('/api/recovery-file', dict(password=self.password))[0], status)
                self.assertEqual(self.post('/api/account', dict(current=self.password))[0], status)
        for field, value in [('user', 'a'), ('user', 'bad space'), ('user', 'a' * 33), ('user', 9),
                             ('password', 'too short'), ('password', 'x' * 257), ('password', data['recovery']),
                             ('password', '123456789012\n'), ('confirm', ''), ('recovery', 'x' * 43)]:
            with self.subTest(field=field):
                result = self.post('/api/recover', dict(data, **{field: value}))
                self.assertEqual(result, (400, {'ok': False, 'code': field}))
        self.assertEqual(self.token(), data['recovery'])
        self.assertEqual(first_run.administrator(), self.user)

    def test_recover_revokes_sessions_and_preserves_data(self):
        self.start()
        db = C.db()
        db.execute("INSERT INTO cameras(id,name) VALUES ('a','offline')")
        db.execute("INSERT INTO segments(cam,path,start_ms,dur_ms,size) VALUES ('a','fixture',1,5000,10)")
        C.set_setting('retention_days', 123)
        login = dict(user=self.user, password=self.password)
        self.assertEqual(self.post('/api/login', login)[0], 200)
        self.headers['Cookie'] = 'nvrsid=' + next(iter(api.SESSIONS))
        self.assertIsNotNone(self.handler.session())
        data = self.request()
        C.set_setting(first_run.RECOVERY_SAVED, '1')
        self.assertEqual(self.post('/api/recover', data), (200, {'ok': True}))
        self.assertEqual(C.setting(first_run.RECOVERY_SAVED), '0')
        self.assertFalse(api.SESSIONS)
        self.assertIsNone(self.handler.session())
        self.assertFalse(db.execute('SELECT * FROM sessions').fetchall())
        self.live.assert_called_once_with()
        self.preview.assert_called_once_with()
        self.assertEqual(C.setting('retention_days'), '123')
        self.assertEqual(db.execute('SELECT name FROM cameras').fetchone()[0], 'offline')
        self.assertEqual(db.execute('SELECT path FROM segments').fetchone()[0], 'fixture')
        self.assertNotEqual(self.token(), data['recovery'])
        self.assertEqual(self.post('/api/recover', data)[1]['code'], 'recovery')
        self.assertEqual(self.post('/api/login', login)[0], 401)
        self.assertEqual(self.post('/api/login', data)[0], 200)
        self.assertEqual(first_run.administrator(), data['user'])
        self.headers['Cookie'] = 'nvrsid=' + next(iter(api.SESSIONS))
        self.handler.path = '/api/updates'
        with patch.object(api.update_client, 'rpc', return_value={'current': api.VERSION}):
            self.assertEqual(self.handler.do_GET()[0], 200)
        self.handler.path = '/api/log'
        logs = self.log.getvalue() + json.dumps(self.handler.do_GET())
        for private in (data['password'], self.password, data['recovery'], self.token()):
            self.assertNotIn(private, logs)

    def test_login_in_progress_cannot_outlive_recovery(self):
        self.start()
        checked = threading.Event()
        finish = threading.Event()
        def pause(*args):
            checked.set()
            self.assertTrue(finish.wait(3))
            return True
        def login():
            try:
                return self.handler.login(dict(user=self.user, password=self.password))
            finally:
                C.close_db()
        with patch.object(C, 'check_password', side_effect=pause), ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(login)
            self.assertTrue(checked.wait(3))
            self.assertEqual(self.post('/api/recover', self.request())[0], 200)
            finish.set()
            self.assertEqual(result.result(timeout=3)[0], 401)
        self.assertFalse(api.SESSIONS)

    def test_login_work_is_bounded(self):
        self.start()
        with api._login_slots, api._login_slots, patch.object(C, 'check_password') as verify:
            self.assertEqual(self.post('/api/login', dict(user=self.user, password=self.password))[0], 429)
            verify.assert_not_called()

    def test_recovery_cannot_overlap_an_account_change(self):
        self.start()
        data = self.request()
        self.assertEqual(self.post('/api/login', dict(user=self.user, password=self.password))[0], 200)
        self.headers['Cookie'] = 'nvrsid=' + next(iter(api.SESSIONS))
        def during_update(_data):
            self.assertEqual(self.handler.recover_account(data)[0], 409)
            return {'ok': True}
        with patch.object(api.update_client, 'action', side_effect=during_update):
            self.assertEqual(self.post('/api/updates', {'action': 'check'})[0], 200)
        self.assertEqual(self.token(), data['recovery'])
        self.assertEqual(first_run.administrator(), self.user)

    def test_recovery_stops_an_existing_file_stream(self):
        self.start()
        self.handler._stream_epoch = api._session_epoch
        self.assertEqual(self.post('/api/recover', self.request())[0], 200)
        clip = self.root / 'fixture.ts'
        clip.write_bytes(b'fixture')
        self.handler.wfile = BytesIO()
        self.handler.command = 'GET'
        self.handler.send_response = self.handler.send_header = self.handler.end_headers = lambda *args: None
        self.handler.send_file(clip, 'video/mp2t')
        self.assertTrue(self.handler.close_connection)
        self.assertFalse(self.handler.wfile.getvalue())

    def test_failed_commit_leaves_original_owner_and_regenerates_on_restart(self):
        self.start()
        data = self.request()
        db = C.db()
        def reject_commit(operation, name, *_):
            if operation == sqlite3.SQLITE_TRANSACTION and name == 'COMMIT':
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK
        db.set_authorizer(reject_commit)
        try:
            self.assertEqual(self.post('/api/recover', data), (400, {'ok': False, 'code': 'generic'}))
        finally:
            db.set_authorizer(None)
        self.assertEqual(first_run.administrator(), self.user)
        self.assertFalse(self.file.exists())
        api.bootstrap_user()
        self.assertNotEqual(data['recovery'], self.token())
        self.assertEqual(self.post('/api/login', dict(user=self.user, password=self.password))[0], 200)
        self.live.assert_not_called()

    def test_concurrent_recovery_consumes_token_once(self):
        self.start()
        data = self.request()
        barrier = threading.Barrier(2)
        def recover():
            try:
                barrier.wait(timeout=3)
                return self.handler.recover_account(data)[0]
            finally:
                C.close_db()
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual([f.result(timeout=5) for f in [pool.submit(recover), pool.submit(recover)]],
                                  [200, 400])
        self.live.assert_called_once_with()
        self.preview.assert_called_once_with()
