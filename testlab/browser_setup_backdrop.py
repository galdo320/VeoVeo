"""Offline WebKit tests for modal dialogs. All requests use local fixtures."""
from pathlib import Path
from secrets import token_urlsafe
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

WEB = Path(__file__).resolve().parents[1] / 'web'
ORIGIN = 'https://veoveo.invalid'
PROFILES = [dict(name=f'Stream {i+1}', width=w, height=h, video_codec='h264', fps=20)
            for i, (w, h) in enumerate([(7680, 4320), (3840, 2160), (2688, 1520),
                                        (1920, 1080), (1280, 720), (640, 360)])]


def test_setup(browser, width, height, touch, language):
    page = browser.new_page(viewport={'width': width, 'height': height}, is_mobile=touch,
                            has_touch=touch, service_workers='block')
    page.set_default_timeout(6000)
    errors, scans, saved, refreshed = [], [], [], []
    name = 'Door ' + token_urlsafe(8)
    password = token_urlsafe(16)
    page.on('pageerror', lambda e: errors.append(str(e)))

    def route_request(route):
        request = route.request
        if not request.url.startswith(ORIGIN + '/'):
            errors.append('Unexpected origin')
            return route.abort()
        path = urlsplit(request.url).path
        if path == '/api/state':
            return route.fulfill(json={'cameras': saved, 'version': 'testing', 'now': 1720000000000,
                                       'settings': {}, 'alerts': []})
        if path == '/api/events':
            return route.fulfill(json=[])
        if path == '/api/me':
            return route.fulfill(json={'admin': True, 'user': 'fixture'})
        if path == '/api/cameras/discover':
            scans.append(request.method)
            return route.fulfill(json={'devices': [
                {'name': 'Fixture', 'host': '192.0.2.20', 'source': 'onvif', 'ticket': 'fixture'}]})
        if path == '/api/cameras/profiles':
            data = request.post_data_json
            if data.get('device') != 'fixture' or data.get('password') != password:
                errors.append('Source or credentials changed')
            return route.fulfill(json={'source': 'onvif', 'host': '192.0.2.20', 'ticket': 'catalog',
                                       'profiles': PROFILES})
        if path == '/api/cameras':
            data = request.post_data_json
            if (data.get('name'), data.get('main'), data.get('sub'), data.get('audio'),
                    data.get('password')) != (name, 2, 4, False, password):
                errors.append('Verified fields changed')
            saved.append(dict(id='door', name=name, host='192.0.2.20', live={}, motion={'zones': []},
                              streams={'source': 'onvif', 'main': PROFILES[2], 'sub': PROFILES[4],
                                       'can_refresh': True}))
            return route.fulfill(json={'ok': True, 'id': 'door'})
        if path == '/api/cameras/door/refresh-profiles':
            refreshed.append((request.method, request.post_data_json))
            return route.fulfill(json={'ok': True, 'count': 6, 'missed': 0})
        asset = (WEB / (path[1:] or 'index.html')).resolve()
        if WEB in asset.parents and asset.is_file():
            return route.fulfill(path=asset)
        errors.append(f'Unexpected request {path}')
        return route.abort()

    def outside():
        # Click an actual pixel of the backdrop, not padding inside the dialog.
        dialog = page.locator('dialog[open]')
        dialog.wait_for()
        assert dialog.evaluate('el => el.scrollWidth <= el.clientWidth + 1')
        rect = dialog.bounding_box()
        assert rect['x'] > 2
        (page.touchscreen.tap if touch else page.mouse.click)(2, height // 2)
        assert dialog.is_visible(), 'Backdrop dismissed a dialog'

    def click(selector):
        button = page.locator(selector).first
        (button.tap if touch else button.click)()

    page.route('**/*', route_request)
    page.add_init_script(f"localStorage.setItem('veoveo.lang','{language}')")
    page.goto(ORIGIN)
    click('[data-do="nav:cameras"]:visible')
    click('[data-do=add]')
    page.wait_for_selector('[data-device]')
    outside()
    click('[data-device]')
    page.fill('#newCam [name=password]', password)
    outside()
    assert page.input_value('#newCam [name=password]') == password
    click('#changeDevice')
    click('[data-device]')
    assert page.input_value('#newCam [name=password]') == ''
    assert scans == ['POST']
    page.fill('#newCam [name=password]', password)
    click('#newCam .primary')
    page.wait_for_selector('#chooseStreams')
    assert page.locator('.profileRow').count() == 6
    click('[data-which="0"][data-index="2"]')
    click('[data-which="1"][data-index="4"]')
    hint = page.inner_text('#subHint')
    assert '720p' in hint and ('sin audio' if language == 'es' else 'video-only') in hint
    click('#chooseStreams [name=dual]')
    hint = page.inner_text('#subHint')
    assert '1520p' in hint and ('grabación' if language == 'es' else 'recording') in hint
    assert not page.locator('[data-which="1"]:visible').count()
    outside()
    click('#chooseStreams [name=dual]')
    page.uncheck('#chooseStreams [name=audio]')
    page.fill('#chooseStreams [name=name]', name)
    outside()
    assert page.input_value('#chooseStreams [name=name]') == name
    assert page.locator('.roleBtn[aria-pressed=true]').evaluate_all(
        'els=>els.map(el=>el.dataset.index)') == ['2', '4']
    assert not page.is_checked('#chooseStreams [name=audio]')
    assert scans == ['POST'] and not saved
    click('#chooseStreams .primary')
    page.wait_for_selector('dialog', state='hidden')
    click('[data-do="streams:door"]')
    page.wait_for_selector('#findMore')
    assert not refreshed
    outside()
    click('#findMore')
    page.wait_for_selector('#findMoreResult:has-text("6")')
    assert refreshed == [('POST', {})] and len(saved) == 1
    click('[data-source=rtsp]')
    page.fill('#newCam [name=name]', name + ' changed')
    page.fill('#newCam [name=password]', password)
    outside()
    assert page.input_value('#newCam [name=name]') == name + ' changed'
    assert page.input_value('#newCam [name=password]') == password
    click('#findMore')
    page.wait_for_selector('#findMoreResult:has-text("6")')
    assert refreshed == [('POST', {}), ('POST', {})]
    assert page.input_value('#newCam [name=name]') == name + ' changed'
    click('#newCam [data-do=close]')
    page.wait_for_selector('dialog', state='hidden')
    click('[data-do=add]')
    click('[data-source=rtsp]')
    assert not page.input_value('#newCam [name=password]')
    assert not page.input_value('#newCam [name=name]')
    page.keyboard.press('Escape')
    page.wait_for_selector('dialog', state='hidden')
    click('[data-do=add]')
    click('dialog .modalTitle [data-do=close]')
    page.wait_for_selector('dialog', state='hidden')
    click('[data-do="edit:door"]')
    page.fill('#edit [name=name]', name + ' draft')
    page.fill('#edit [name=cooldown]', '25')
    outside()
    assert page.input_value('#edit [name=name]') == name + ' draft'
    assert page.input_value('#edit [name=cooldown]') == '25'
    click('#edit [data-do=close]')
    page.wait_for_selector('dialog', state='hidden')
    click('[data-do=settings]')
    outside()
    assert page.locator('#appSettings').is_visible()
    page.keyboard.press('Escape')
    page.wait_for_selector('dialog', state='hidden')
    stores = page.evaluate('JSON.stringify([localStorage, sessionStorage])')
    assert name not in stores and password not in stores
    assert not errors, errors
    page.close()
    print(f'PASS setup, stream roles, camera settings and explicit close · {width} × {height} · {language}')


if __name__ == '__main__':
    with sync_playwright() as pw:
        browser = pw.webkit.launch()
        for size in [(1366, 800, False, 'en'), (390, 844, True, 'en'),
                     (320, 568, True, 'es'), (844, 390, True, 'es'), (820, 1180, True, 'en')]:
            test_setup(browser, *size)
        browser.close()
