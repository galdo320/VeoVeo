"""Offline browser regression for the DSM account UI with synthetic credentials."""
from pathlib import Path
import secrets
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright


WEB = Path(__file__).resolve().parents[1] / 'web'
ORIGIN = 'https://veoveo.invalid'


def check(browser, previews=None):
    page = browser.new_page(viewport={'width': 390, 'height': 844},
                            is_mobile=True, has_touch=True, service_workers='block')
    page.set_default_timeout(5000)
    username, password, token = 'User-01.name_', secrets.token_urlsafe(20), secrets.token_urlsafe(32)
    signed_in = False
    recoverable = True
    saved = False
    rotated = secrets.token_urlsafe(32)
    attempts, downloads = [], []
    updates = []
    admin = True
    private_values = [username, password, token, rotated]
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('console', lambda msg: errors.append('secret logged') if
            any(key in msg.text for key in private_values) else None)

    def handle(route):
        nonlocal signed_in, saved, username, password
        req = route.request
        if not req.url.startswith(ORIGIN + '/'):
            errors.append('Unexpected origin')
            return route.abort()
        path = urlsplit(req.url).path
        if path == '/api/state':
            if signed_in:
                return route.fulfill(json={'now': 1720000000000, 'cameras': [], 'settings': {}, 'version': 'test',
                                           'recovery_available': recoverable, 'recovery_saved': saved})
            return route.fulfill(status=401, json={'recovery_available': True, 'dsm_console': '0.9.8'} if recoverable else {})
        if path == '/api/events':
            return route.fulfill(json=[])
        if path == '/api/me':
            if not signed_in or req.method != 'GET' or urlsplit(req.url).query:
                errors.append('Incorrect identity request')
            return route.fulfill(json={'user': username, 'admin': admin})
        if path == '/api/account':
            if (not signed_in or not admin or req.method != 'POST' or urlsplit(req.url).query or
                    req.headers.get('content-type') != 'application/json'):
                errors.append('Incorrect account request')
            data = req.post_data_json
            if set(data) != {'user', 'current', 'password', 'confirm'} or data['password'] != data['confirm']:
                errors.append('Invalid account form')
            if data['current'] != password:
                updates.append('current')
                return route.fulfill(status=400, json={'ok': False, 'code': 'current'})
            updates.append((username != data['user'], bool(data['password'])))
            username, password = data['user'], data['password'] or password
            signed_in = False
            return route.fulfill(json={'ok': True})
        if path == '/api/recovery-file':
            downloads.append(req.method)
            if (not signed_in or not recoverable or req.method != 'POST' or urlsplit(req.url).query
                    or req.headers.get('content-type') != 'application/json'):
                errors.append('Incorrect recovery download request')
            if req.post_data_json == {'password': 'wrong'}:
                return route.fulfill(status=400, json={'ok': False, 'code': 'password'})
            if req.post_data_json != {'password': password}:
                errors.append('Incorrect confirmation')
            if len(downloads) == 2:
                return route.fulfill(content_type='text/plain', body='!' * 43 + '\n')
            saved = True
            return route.fulfill(content_type='text/plain', body=(rotated if attempts else token) + '\n')
        if path == '/api/recover':
            attempts.append(req.method)
            if (req.method != 'POST' or req.headers.get('content-type') != 'application/json'
                    or req.post_data_json != dict(user=username, password=password, confirm=password, recovery=token)):
                errors.append('Incorrect recovery request')
            if len(attempts) == 1:
                return route.fulfill(status=401, json={'ok': False, 'code': 'recovery'})
            saved = False
            return route.fulfill(json={'ok': True})
        if path == '/api/login':
            signed_in = req.post_data_json == dict(user=username, password=password)
            return route.fulfill(status=200 if signed_in else 401, json={'ok': signed_in})
        if path == '/api/logout':
            signed_in = False
            return route.fulfill(json={'ok': True})
        asset = (WEB / (path[1:] or 'index.html')).resolve()
        if WEB in asset.parents and asset.is_file():
            return route.fulfill(path=asset)
        return route.abort()

    def select_file(contents):
        page.set_input_files('#claim-recovery', {'name': 'VeoVeo-Recovery.txt',
                             'mimeType': 'text/plain', 'buffer': contents.encode()})

    def submit_error(field):
        page.click('#recover .primary')
        page.wait_for_selector(f'#claim-{field}[aria-invalid=true]')

    def login():
        page.fill('#login [name=user]', username)
        page.fill('#login [name=password]', password)
        page.click('#login .primary')
        page.wait_for_selector('.mobileNav')

    def download(expected):
        page.fill('#recoveryDownload input', password)
        with page.expect_download() as result:
            page.click('#recoveryDownload .primary')
        file = result.value
        assert file.suggested_filename == 'VeoVeo-Recovery.txt'
        assert file.path().read_bytes() == (expected + '\n').encode()
        file.delete()
        assert not page.locator('#recoveryReminder').count()
        assert not page.locator('dialog[open]').count()

    page.route('**/*', handle)
    page.goto(ORIGIN)
    page.wait_for_selector('#login')
    def check_brand():
        logo = page.locator('.brand img:visible').first
        logo.wait_for(timeout=5000)
        assert urlsplit(logo.get_attribute('src')).path == 'veoveo.svg'
        logo.evaluate('(img) => img.decode()')
        rect = logo.bounding_box()
        assert rect['width'] >= 96 and abs(rect['width'] - 4 * rect['height']) < 1
        assert rect['x'] >= 0 and rect['x'] + rect['width'] <= page.viewport_size['width']

    check_brand()
    assert not page.input_value('#login [name=user]')
    if previews is not None:
        previews.mkdir(exist_ok=True, parents=True)
        for w, h in ((390, 844), (820, 1180), (1366, 768)):
            page.set_viewport_size(dict(width=w, height=h))
            page.evaluate('document.fonts.ready')
            check_brand()
            assert not page.input_value('#login [type=password]')
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            page.screenshot(path=previews / f'Sign-in-{w}.png', animations='disabled')
        page.set_viewport_size(dict(width=390, height=844))
    page.fill('#login [name=user]', username)
    page.evaluate('refresh()')
    assert page.input_value('#login [name=user]') == username
    login()
    page.wait_for_selector('#recoveryReminder')
    check_brand()
    assert not page.locator('dialog[open]').count()
    page.click('[data-do=skipRecovery]')
    page.evaluate('refresh(true)')
    assert not page.locator('#recoveryReminder').count() and not downloads
    page.click('[data-do=settings]')
    page.click('dialog [data-do=recoveryFile]')
    page.fill('#recoveryDownload input', 'wrong')
    page.click('#recoveryDownload .primary')
    page.wait_for_selector('#recoveryDownload input[aria-invalid=true]')
    assert not page.input_value('#recoveryDownload input')
    page.fill('#recoveryDownload input', password)
    page.click('#recoveryDownload .primary')
    page.wait_for_selector('#recoveryDownload .error:visible')
    assert not saved
    download(token)
    page.reload()
    page.wait_for_selector('.mobileNav')
    assert not page.locator('#recoveryReminder').count()
    page.click('[data-do=settings]')
    page.wait_for_selector('dialog [data-do=recoveryFile]')
    page.click('[data-do=logout]')
    page.click('#useDSM')
    assert page.inner_text('#dsmHelp code') == 'python3 -IB /updates/app-0.9.8/nvr/dsm_recovery.py'
    assert not page.locator('#dsmHelp input').count()
    page.click('#dsmHelp [data-do=close]')
    page.click('#forgotPassword')
    page.click('#useDSM')
    page.wait_for_selector('#dsmHelp')
    page.click('#dsmHelp [data-do=close]')
    page.click('#backToLogin')
    page.click('#forgotPassword')
    assert page.inner_text('.claimPath code') == 'VeoVeo-Recovery.txt'
    assert 'File Station' not in page.inner_text('.claimGuide')
    submit_error('recovery')
    select_file('wrong')
    submit_error('recovery')
    select_file(token + '\n')
    page.fill('#claim-user', '_invalid')
    submit_error('user')
    page.fill('#claim-user', username)
    page.fill('#claim-password', 'too short')
    submit_error('password')
    page.fill('#claim-password', password)
    submit_error('confirm')
    page.fill('#claim-confirm', password)
    select_file('@' * 43 + '\n')
    submit_error('recovery')
    assert not attempts
    select_file(token + '\n')
    for lang in ('es', 'en'):
        page.click('[data-do=language]')
        page.click(f'[data-do="lang:{lang}"]')
        page.evaluate('refresh()')
        assert page.get_attribute('html', 'lang') == lang
        assert page.input_value('#claim-password') == password
        assert page.inner_text('#fileName') == 'VeoVeo-Recovery.txt'
        for width, height in [(320, 568), (390, 844), (844, 390), (820, 1180), (1320, 850)]:
            page.set_viewport_size(dict(width=width, height=height))
            assert page.evaluate("""() => document.documentElement.scrollWidth <= innerWidth &&
                [...document.querySelectorAll('.claimCard,.claimPath,.claimPicker,#recover')].every(
                  el => el.scrollWidth <= el.clientWidth+1)"""), (width, height, lang)
    submit_error('recovery')
    assert attempts == ['POST']
    page.click('#recover .primary')
    page.wait_for_selector('#login [role=status]')
    assert not signed_in and attempts == ['POST', 'POST']
    assert not page.input_value('#login [name=user]') and not page.input_value('#login [name=password]')
    assert 'download' in page.inner_text('#login [role=status]')
    login()
    page.wait_for_selector('#recoveryReminder')
    for lang in ('es', 'en'):
        page.click('[data-do=language]')
        page.click(f'[data-do="lang:{lang}"]')
        for width in (320, 390, 720, 1024):
            page.set_viewport_size(dict(width=width, height=844))
            assert page.evaluate("""() => {
                const node=document.querySelector('#recoveryReminder');
                return node.scrollWidth<=node.clientWidth+1;
            }"""), (width, lang)
    page.click('#recoveryReminder [data-do=recoveryFile]')
    download(rotated)
    assert downloads == ['POST'] * 4
    page.reload()
    for change_user, change_password, lang in [(True, False, 'es'), (False, True, 'en'), (True, True, 'es')]:
        page.click('[data-do=settings]')
        page.select_option('#lang', lang)
        page.click('dialog [data-do=account]')
        assert page.input_value('#account [name=user]') == username
        assert not page.input_value('#account [name=current]')
        for width, height in [(320, 568), (390, 844), (844, 390), (820, 1180), (1320, 850)]:
            page.set_viewport_size(dict(width=width, height=height))
            assert page.evaluate("""() => [...document.querySelectorAll('#modal,#account')].every(
                el => el.scrollWidth <= el.clientWidth+1)"""), (width, height, lang)
        page.set_viewport_size(dict(width=390, height=844))
        if not updates:
            page.click('#account .primary')
            page.wait_for_selector('#account [name=current][aria-invalid=true]')
            page.fill('#account [name=current]', 'wrong')
            page.click('#account .primary')
            assert 'guardar' in page.inner_text('#account .error')
            page.fill('#account [name=user]', '_invalid')
            page.click('#account .primary')
            page.wait_for_selector('#account [name=user][aria-invalid=true]')
            assert not updates
            page.fill('#account [name=user]', 'Changed')
            page.click('#account .primary')
            page.wait_for_selector('#account [name=current][aria-invalid=true]')
            assert not page.input_value('#account [name=current]')
            assert signed_in and updates == ['current']
        page.fill('#account [name=current]', password)
        expected_user = 'User-' + secrets.token_hex(5) if change_user else username
        expected_password = secrets.token_urlsafe(18) if change_password else password
        private_values.extend([expected_user, expected_password])
        if change_user:
            page.fill('#account [name=user]', expected_user)
        if change_password:
            page.fill('#account [name=password]', 'short')
            page.click('#account .primary')
            page.wait_for_selector('#account [name=password][aria-invalid=true]')
            page.fill('#account [name=password]', expected_password)
            page.click('#account .primary')
            page.wait_for_selector('#account [name=confirm][aria-invalid=true]')
            page.fill('#account [name=confirm]', expected_password)
        page.click('#account .primary')
        page.wait_for_selector('#login [role=status]')
        assert not signed_in and username == expected_user and password == expected_password
        assert not page.input_value('#login [name=password]')
        assert page.input_value('#login [name=user]') == expected_user
        login()
    assert updates == ['current', (True, False), (False, True), (True, True)]
    page.click('[data-do=settings]')
    page.click('[data-do=logout]')
    page.wait_for_selector('#forgotPassword')
    assert not page.input_value('#login [name=user]')
    storage = page.evaluate('JSON.stringify([localStorage,sessionStorage,document.cookie])')
    assert all(value not in storage and value not in page.content() for value in private_values)
    recoverable = False
    admin = False
    page.reload()
    page.wait_for_selector('#login')
    assert page.input_value('#login [name=user]') == 'admin' and not page.locator('#forgotPassword').count()
    login()
    with page.expect_response(ORIGIN + '/api/me') as response:
        page.click('[data-do=settings]')
    assert response.value.json()['admin'] is False
    page.evaluate('new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))')
    assert not page.locator('#recoveryReminder, [data-do=recoveryFile], [data-do=account]').count()
    assert not errors, errors
    print('PASS · DSM UI, recovery, EN/ES layouts, administrator edits, validation, sign-in and sign-out')


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--previews', type=Path)
    options = parser.parse_args()
    with sync_playwright() as pw:
        with pw.webkit.launch() as webkit:
            check(webkit, options.previews)
