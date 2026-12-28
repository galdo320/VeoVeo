"""A linked viewer may watch, but it has no account or DVR controls."""
from collections import deque
from email.message import Message
import json
import secrets
import time
import unittest
from unittest.mock import patch

from nvr import api, common as C, first_run, screens
from testlab import test_dsm_account as fixture


class ScreenLinks(unittest.TestCase):
    write_enrollment = fixture.DSMAccount.write_enrollment
    start = fixture.DSMAccount.start
    post = fixture.DSMAccount.post
    sign_in = fixture.DSMAccount.sign_in
    host = 'private.local:8099'

    def token(self):
        return fixture.DSMAccount.token(self)

    def setUp(self):
        fixture.DSMAccount.setUp(self)
        self.enterContext(patch.multiple(screens, pending={}, _starts=deque(), _checks=deque()))
        self.start()
        self.sign_in()
        self.owner = self.headers['Cookie']
        self.handler.send_json = lambda obj, code=200, headers=None: (code, obj, headers or {})

    def call(self, data, cookie='', path='/api/link', method='POST', host=None, tls=False, headers=None):
        h = self.handler
        h.path = path
        h.via_tls = tls
        h.command = method
        h.headers = Message()
        h.headers['Cookie'] = cookie
        h.headers['Host'] = host or self.host
        h.headers['Origin'] = ('https://' if tls else 'http://') + h.headers['Host']
        h.headers['Content-Type'] = 'application/json'
        h.headers['Content-Length'] = str(len(json.dumps(data)))
        for name, value in (headers or {}).items():
            if name in h.headers:
                del h.headers[name]
            h.headers[name] = value
        h.body_json = lambda: data
        return getattr(h, 'do_' + method)()

    def begin(self, **kw):
        code, grant, headers = self.call(dict(action='start', kind='tv'), **kw)
        self.assertEqual(code, 200)
        self.assertNotIn('Set-Cookie', headers)
        self.assertRegex(grant['pin'], '^[0-9]{8}$')
        self.assertRegex(grant['device'], '^[a-zA-Z0-9_-]{43}$')
        return grant

    def grant(self, entry, deny=False):
        data = dict(action='check', pin=entry['pin'])
        code, body, headers = self.call(data, self.owner)
        self.assertEqual(code, 200)
        self.assertNotIn('Set-Cookie', headers)
        self.assertEqual(body['kind'], 'tv')
        self.assertNotIn('device', body)
        data.update(action='deny' if deny else 'approve', claim=body['claim'])
        self.assertEqual(self.call(data, self.owner)[0], 200)
        self.assertNotEqual(self.call(data, self.owner)[0], 200)

    def link(self, **kwargs):
        item = self.begin(**kwargs)
        self.grant(item)
        poll = dict(action='poll', device=item['device'])
        status, body, headers = self.call(poll, **kwargs)
        self.assertEqual(status, 200)
        self.assertEqual(body, dict(ok=True, linked=True))
        self.assertEqual(self.call(poll, **kwargs)[0], 410)
        value = headers['Set-Cookie']
        self.assertIn('HttpOnly; SameSite=Strict', value)
        self.assertEqual('; Secure' in value, kwargs.get('tls', False))
        return value.split(';')[0]

    def test_owner_limits_lifetime_from_approval_not_from_poll(self):
        item = self.begin()
        data = dict(action='check', pin=item['pin'])
        claim = self.call(data, self.owner)[1]['claim']
        data.update(action='approve', claim=claim, seconds=12 * 3600)
        approved = C.now_ms()
        with patch.object(C, 'now_ms', return_value=approved):
            self.assertEqual(self.call(data, self.owner)[0], 200)
        poll = dict(action='poll', device=item['device'])
        self.assertEqual(self.call(dict(poll, seconds=86400))[0], 400)
        with patch.object(C, 'now_ms', return_value=approved+6200):
            status, _, headers = self.call(poll)
        self.assertEqual(status, 200)
        self.assertIn('Max-Age=43193', headers['Set-Cookie'])
        cookie = headers['Set-Cookie'].split(';')[0]
        screen, = self.call({'action':'list'}, self.owner)[1]['screens']
        deadline = approved + 43200000
        self.assertEqual(screen['expires_ms'], deadline)
        self.assertEqual(self.call({}, cookie, '/api/state', 'GET')[0], 200)
        with patch.object(time, 'time', return_value=(deadline+500)/1000):
            self.assertEqual(self.call({}, cookie, '/api/state', 'GET')[0], 401)
            self.assertEqual(self.call({'action':'list'}, self.owner)[1]['screens'], [])
            self.assertEqual(self.call({}, self.owner, '/api/me', 'GET')[0], 200)

    def test_duration_is_explicitly_approved_and_bounded(self):
        item = self.begin()
        data = dict(action='check', pin=item['pin'])
        claim = self.call(data, self.owner)[1]['claim']
        data.update(action='approve', claim=claim)
        for value in (None, True, 0, -1, 12.0, '43200', 2592001, [], {}):
            self.assertEqual(self.call(dict(data, seconds=value), self.owner)[0], 400)
        self.assertEqual(self.call(dict(data, action='deny', seconds=900), self.owner)[0], 400)
        self.assertEqual(self.call(dict(data, seconds=900), self.owner)[0], 200)
        self.assertEqual(self.call(dict(data, seconds=3600), self.owner)[0], 410)

    def test_legacy_device_approval_keeps_current_lifetime(self):
        self.link()
        row, = self.call({'action':'list'}, self.owner)[1]['screens']
        self.assertEqual(row['expires_ms'] - row['created_ms'], api.SESSION_TTL * 1000)

    def test_browser_shortcut_only_to_the_selected_local_recorder(self):
        import ipaddress
        target = ipaddress.ip_address('10.12.1.50')
        def visit(host='veoveo.local:8099',path='/',**kw):
            out = {}
            h = self.handler
            h.send_response = lambda status: out.update(status=status)
            h.send_header = lambda k,v: out.update({k:v})
            h.end_headers = lambda: None
            h.static = lambda path: out.update(status=200)
            self.call({},method='GET',path=path,host=host,**kw)
            return out
        with patch.object(api.bonjour,'endpoint',return_value=(target,8099)) as endpoint:
            self.assertEqual(visit()['Location'],'http://%s:8099/' % target)
            self.assertEqual(visit()['Cache-Control'],'no-store')
            self.assertEqual(visit()['status'],302)
            for opts in [dict(host=self.host),dict(host='veoveo.local:8099.example.org'),
                         dict(path='/?other=1'),dict(tls=True),dict(headers={'X-VeoVeo-Remote':'1'})]:
                self.assertNotIn('Location',visit(**opts))
            with patch.object(C,'setting',return_value='0'):
                self.assertNotIn('Location',visit())
            endpoint.return_value = (target,9999)
            self.assertNotIn('Location',visit())

    def test_anonymous_never_signs_in_by_code(self):
        g = self.begin()
        for action in ('check', 'approve', 'deny', 'list', 'revoke'):
            self.assertEqual(self.call(dict(action=action, pin=g['pin']))[0], 403)
        self.assertEqual(self.call(dict(action='poll', device=g['pin']))[0], 400)
        self.assertEqual(self.call(dict(action='approve', pin=g['pin']), self.owner)[0], 400)
        item = dict(action='poll', device=g['device'])
        self.assertTrue(self.call(item)[1]['pending'])
        self.assertEqual(self.call(item)[0], 429)
        self.assertEqual(self.call(dict(action='cancel', device=g['device']))[0], 200)
        self.assertEqual(self.call(item)[0], 410)

    def test_viewer_survives_restart_but_cannot_administer_or_pair(self):
        cookie = self.link()
        api.SESSIONS.clear()
        C.db().execute("INSERT INTO cameras(id,name,enabled,host) VALUES ('a','A',1,'private.invalid')")
        def read(path):
            return self.call({}, cookie, path, 'GET')
        body = read('/api/state')[1]
        self.assertTrue(body['viewer'])
        self.assertEqual(body['cameras'][0]['id'], 'a')
        self.assertFalse({'root', 'roots'} & body['settings'].keys())
        self.assertNotIn('private.invalid', json.dumps(body))
        self.assertNotIn(self.user, json.dumps(body))
        self.assertFalse(read('/api/me')[1]['admin'])
        old = self.handler.session()
        self.assertIs(old, self.handler.session())
        self.assertEqual(self.call(dict(action='list'), cookie)[0], 403)
        for path in ('/api/log', '/api/updates', '/api/ai', '/api/storage', '/api/tailscale'):
            self.assertEqual(read(path)[0], 403, path)
        for path in ('/api/cameras/a/compare', '/api/cameras/a/reconnect', '/api/cameras/a/hold',
                     '/api/ai', '/api/updates', '/api/settings', '/api/cameras/discover', '/api/cameras'):
            self.assertEqual(self.call({}, cookie, path)[0], 403, path)
        for method in ('PATCH', 'DELETE'):
            self.assertEqual(self.call({}, cookie, '/api/cameras/a', method)[0], 403)
        with patch.object(api.realtime, 'request', return_value=(200, {'ok': True})) as rtc:
            self.assertEqual(self.call({}, cookie, '/api/cameras/a/webrtc')[0], 200)
            self.assertIs(rtc.call_args.args[1], old)
        self.assertEqual(self.call({}, cookie, '/api/state', 'GET', host='camera.local')[0], 401)
        devices = self.call(dict(action='list'), self.owner)[1]['screens']
        self.assertEqual(len(devices), 1)
        self.assertEqual(set(devices[0]), {'id', 'kind', 'created_ms', 'expires_ms'})
        with patch.object(api.realtime, 'logout') as stop:
            self.assertEqual(self.call(dict(action='revoke', id=devices[0]['id']), self.owner)[0], 200)
            stop.assert_called_once_with(old)
        self.assertTrue(old['revoked'])
        self.assertEqual(read('/api/state')[0], 401)
        self.assertEqual(self.call({}, self.owner, '/api/me', 'GET')[0], 200)

    def test_origin_body_and_rate_limits(self):
        start = dict(action='start', kind='tv')
        for bad in ({'Origin': 'http://foreign.invalid'}, {'Content-Type': 'text/plain'},
                    {'Transfer-Encoding': 'chunked'}, {'Content-Length': '700'},
                    {'Host': 'camera.local'}, {'Sec-Fetch-Site': 'cross-site'}):
            self.assertEqual(self.call(start, headers=bad)[0], 403, bad)
        for bad in ('example.org', '127.0.0.1@example.invalid', 'localhost:65538', 'local:0'):
            self.assertEqual(self.call(start, host=bad)[0], 403)
        self.assertEqual(self.call(start, self.owner)[0], 409)
        for _ in range(screens.LIMIT):
            self.begin()
        self.assertEqual(self.call(start)[0], 429)
        for _ in range(16):
            self.assertEqual(self.call(dict(action='check', pin='x'), self.owner)[0], 400)
        self.assertEqual(self.call(dict(action='check', pin='x'), self.owner)[0], 429)

    def test_approval_scope_denial_expiry_and_admin_signout(self):
        item = self.begin()
        self.grant(item, deny=True)
        self.assertEqual(self.call(dict(action='poll', device=item['device']))[0], 410)
        item = self.begin()
        with patch.object(screens.time, 'monotonic', return_value=time.monotonic()+screens.LIFETIME+1):
            self.assertEqual(self.call(dict(action='check', pin=item['pin']), self.owner)[0], 410)
        item = self.begin()
        self.grant(item)
        poll = dict(action='poll', device=item['device'])
        self.assertEqual(self.call(poll, host='camera.local')[0], 410)
        self.assertEqual(self.call({}, self.owner, '/api/logout')[0], 200)
        self.assertEqual(self.call(poll)[0], 410)

    def test_rename_persists_revocation_even_if_interrupted_before_notice(self):
        linked = self.link()
        db = C.db()
        authenticated = db.execute('SELECT * FROM users').fetchone()
        self.assertIsNone(first_run.change_account(
            dict(user='new-owner', current=self.password), authenticated))
        # Simulate a restart between the database commit and disconnecting
        # the existing HTTP handlers. No session should reappear.
        api.SESSIONS.clear()
        self.assertEqual(first_run.administrator(), 'new-owner')
        self.assertEqual(db.execute('SELECT COUNT(*) FROM viewer_links').fetchone()[0], 0)
        for cookie in (self.owner, linked):
            self.assertEqual(self.call({}, cookie, '/api/me', 'GET')[0], 401)

    def test_rename_rolls_back_if_screen_invalidation_fails(self):
        linked = self.link()
        db = C.db()
        authenticated = db.execute('SELECT * FROM users').fetchone()
        db.execute("""CREATE TEMP TRIGGER reject_revocation BEFORE DELETE ON viewer_links
                      BEGIN SELECT RAISE(ABORT, 'simulated write error'); END""")
        self.assertEqual(first_run.change_account(
            dict(user='new-owner', current=self.password), authenticated), 'storage')
        api.SESSIONS.clear()
        self.assertEqual(first_run.administrator(), self.user)
        for cookie in (self.owner, linked):
            self.assertEqual(self.call({}, cookie, '/api/me', 'GET')[0], 200)

    def test_tls_and_reset(self):
        kw = dict(tls=True, host='secure.example.org')
        cookie = self.link(**kw)
        self.assertTrue(cookie.startswith('__Host-vvSession='))
        self.assertEqual(self.call({}, cookie, '/api/me', 'GET', **kw)[0], 200)
        self.assertEqual(self.call({}, cookie, '/api/me', 'GET')[0], 401)
        self.begin()
        live_sessions = list(api.SESSIONS.values())
        self.assertGreaterEqual(len(live_sessions), 2)
        api.revoke_access('Test account recovery')
        self.assertTrue(all(s.get('revoked') for s in live_sessions))
        self.assertFalse(api.SESSIONS)
        self.assertFalse(screens.pending)
        self.assertEqual(C.db().execute('SELECT COUNT(*) FROM viewer_links').fetchone()[0], 0)
        self.assertEqual(self.call({}, cookie, '/api/me', 'GET', **kw)[0], 401)

    def test_expiry_and_external_account_change(self):
        linked = self.link()
        C.db().execute('UPDATE viewer_links SET expires_ms=1')
        api.SESSIONS.clear()
        self.assertEqual(self.call({}, linked, '/api/me', 'GET')[0], 401)
        linked = self.link()
        C.db().execute('UPDATE users SET salt=?', (secrets.token_bytes(16),))
        api.SESSIONS.clear()
        self.assertEqual(self.call({}, linked, '/api/me', 'GET')[0], 401)

    def test_screen_logout_releases_only_that_screen(self):
        a, b = self.link(), self.link()
        self.assertNotEqual(a, b)
        self.assertEqual(self.call({}, a, '/api/logout')[0], 200)
        self.assertEqual(self.call({}, a, '/api/me', 'GET')[0], 401)
        self.assertEqual(self.call({}, b, '/api/me', 'GET')[0], 200)
        self.assertTrue(self.call({}, self.owner, '/api/me', 'GET')[1]['admin'])
