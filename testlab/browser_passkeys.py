"""Offline Chromium WebAuthn test with an isolated account and a virtual authenticator.

Build remote/ for the test host and set VEO_TEST_ACCESS_HELPER to that executable.
Playwright provides the browser origin, all requests go to a local Unix socket.
"""
import hashlib
import http.client
import os
from pathlib import Path
import shutil
import socket
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

from nvr import api, common as C, dsm_recovery, first_run, passkeys, tailnet
from testlab import test_dsm_account as fixture

SITE = 'recorder.' + 'tail-scale.ts.net'
ORIGIN = 'https://' + SITE


class Browser(unittest.TestCase):
    write_enrollment = fixture.DSMAccount.write_enrollment
    start = fixture.DSMAccount.start

    def token(self):
        return fixture.DSMAccount.token(self)

    def setUp(self):
        sleep = api.time.sleep
        fixture.DSMAccount.setUp(self)
        self.enterContext(patch.object(api.time, "sleep", sleep))
        self.start()
        C.set_setting(first_run.RECOVERY_SAVED, '1')
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir='/tmp')))
        executable = folder / 'helper'
        shutil.copyfile(os.environ['VEO_TEST_ACCESS_HELPER'], executable)
        executable.chmod(0o500)
        digest = hashlib.sha256(executable.read_bytes()).hexdigest()
        self.enterContext(patch.object(tailnet, 'supported', return_value=True))
        self.enterContext(patch.object(tailnet.node, 'secure_host', return_value=SITE))
        self.enterContext(patch.object(tailnet.node, 'helper', return_value=(executable, digest)))
        self.sock = folder / 'test.sock'
        server = dsm_recovery.start(self.sock, api.SecureHandler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def local(self, route):
        req = route.request
        if not req.url.startswith(ORIGIN + '/'):
            return route.abort()
        url = urlsplit(req.url)
        headers = {k: v for k, v in req.all_headers().items() if not k.startswith(':')}
        headers.update({'host': SITE, 'connection': 'close', 'x-veoveo-remote': '1'})
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(10)
            client.connect(str(self.sock))
            conn = http.client.HTTPConnection(SITE)
            conn.sock = client
            conn.request(req.method, url.path + ('?' + url.query if url.query else ''),
                         body=req.post_data_buffer, headers=headers)
            with conn.getresponse() as resp:
                body = resp.read()
                if url.path == '/api/passkeys':
                    self.steps.append((req.post_data_json['action'], resp.status))
                route.fulfill(status=resp.status, headers=dict(resp.getheaders()), body=body)
            conn.close()

    def test_browser(self):
        self.steps = []
        errors = []
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel='chrome', args=['--disable-background-networking',
                                         '--host-resolver-rules=MAP * ~NOTFOUND'])
            try:
                context = browser.new_context(viewport={'width': 390, 'height': 844}, service_workers='block')
                page = context.new_page()
                page.set_default_timeout(8000)
                page.on('pageerror', lambda e: errors.append(str(e)))
                page.route('**/*', self.local)
                session = context.new_cdp_session(page)
                session.send('WebAuthn.enable')
                session.send('WebAuthn.addVirtualAuthenticator', {'options': {
                    'protocol': 'ctap2', 'transport': 'internal', 'hasResidentKey': True,
                    'hasUserVerification': True, 'isUserVerified': True, 'automaticPresenceSimulation': True}})
                page.goto(ORIGIN)
                page.wait_for_selector('#usePasskey')
                page.fill('#login [name=user]', self.user)
                page.fill('#login [name=password]', self.password)
                page.press('#login [name=password]', 'Enter')
                page.click('[data-do=settings]')
                page.click('[data-do=accessKeys]')
                page.click('#addPasskey')
                page.fill('#keyForm [name=label]', 'Test device')
                page.fill('#keyForm [name=current]', self.password)
                page.click('#keyForm [type=submit]')
                page.wait_for_selector('.keyRow')
                self.assertEqual(len(passkeys.record()['keys']), 1)
                self.assertTrue(page.evaluate('document.documentElement.scrollWidth<=innerWidth'))
                context.clear_cookies()
                page.reload()
                page.click('#usePasskey')
                page.click('[data-do=settings]')
                page.click('[data-do=accessKeys]')
                page.click('[data-remove]')
                page.fill('#keyForm [name=current]', self.password)
                page.click('#keyForm [type=submit]')
                page.wait_for_selector('#login')
                self.assertFalse(passkeys.record()['keys'])
                self.assertFalse(api.SESSIONS)
                self.assertFalse(C.db().execute('SELECT 1 FROM sessions').fetchone())
                page.click('#usePasskey')
                page.wait_for_selector('#login .error:not(:empty)')
                self.assertFalse(api.SESSIONS)
                self.assertEqual(self.steps, [('list', 200), ('register', 200), ('register-finish', 200), ('list', 200),
                                              ('login', 200), ('login-finish', 200), ('list', 200),
                                              ('remove', 200), ('login', 200), ('login-finish', 400)])
                self.assertFalse(errors)
            finally:
                print('WebAuthn actions/statuses:', self.steps, 'page errors:', len(errors))
                browser.close()


if __name__ == '__main__':
    unittest.main()
