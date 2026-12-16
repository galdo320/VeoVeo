"""Exercise signed-in administrative controls with a temporary recorder and simulated camera."""
from contextlib import ExitStack
import json
import os
import re
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from threading import Thread, local
from unittest.mock import patch

from playwright.sync_api import sync_playwright, expect

from nvr import api, common as C, onboarding
from testlab.browser_setup import stream_info


def main():
    with ExitStack() as stack:
        root = Path(stack.enter_context(TemporaryDirectory()))
        first, second = (root / name for name in ('recordings', 'second'))
        first.mkdir()
        second.mkdir()
        stack.enter_context(patch.multiple(
            C, DATA_DIR=str(root), LIVE_DIR=str(root / 'live'), CACHE_DIR=str(root / 'cache'),
            DB_PATH=str(root / 'temporary.db'), KEY_PATH=str(root / 'temporary.key'),
            ALLOWED_ROOTS=[str(first), str(second)], DEFAULTS={**C.DEFAULTS, 'root': str(first)},
            _local=local(), stream_info=stream_info))
        stack.enter_context(patch.dict(os.environ, {'NVR_PASSWORD': 'management-lab-pass'}))
        stack.enter_context(patch.object(onboarding.discovery, 'discover', return_value=[]))
        stack.enter_context(patch.object(api, 'SESSIONS', {}))
        db = C.init_db()
        stack.callback(db.close)
        api.bootstrap_user()
        server = stack.enter_context(api.ThreadingHTTPServer(('127.0.0.1', 0), api.Handler))
        Thread(target=server.serve_forever, daemon=True).start()
        stack.callback(server.shutdown)

        playwright = stack.enter_context(sync_playwright())
        touch = os.getenv('VEOVEO_TEST_WEBKIT') == '1'
        browser = playwright.webkit.launch() if touch else playwright.chromium.launch(channel='chrome')
        stack.callback(browser.close)
        page = browser.new_page(viewport={'width': 390, 'height': 844} if touch else {'width': 1366, 'height': 950},
                                is_mobile=touch, has_touch=touch)
        page.set_default_timeout(5000)
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.on('response', lambda r: errors.append((r.url, r.status)) if r.status >= 500 else None)
        page.goto('http://127.0.0.1:%d/' % server.server_port)

        def click(action, container=''):
            control = page.locator(f'{container} [data-do="{action}"]:visible').first
            control.tap() if touch else control.click()

        def nav(tab):
            click('nav:' + tab, 'nav')
            page.wait_for_selector(f'nav [data-do="nav:{tab}"].active')

        def close():
            click('close', '.modalTitle')
            page.wait_for_selector('dialog', state='hidden')

        def confirm(accept):
            page.once('dialog', lambda dialog: dialog.accept() if accept else dialog.dismiss())

        def camera():
            return db.execute("SELECT * FROM cameras WHERE id='gate'").fetchone()

        def menu(action):
            click('more:gate', '.camInfo')
            expect(page.locator('#menu .menuItem')).to_have_count(8)
            expect(page.locator('#menu [data-do^=diagnose]')).to_have_count(1)
            click(action + ':gate', '#menu')

        def save(form, method, endpoint):
            submit = page.locator(form + ' .primary')
            invalid = page.locator(form + ' :invalid').evaluate_all('xs=>xs.map(x=>x.name)')
            assert not invalid, (form, invalid)
            with page.expect_response(lambda r: r.request.method == method and r.url.endswith(endpoint)) as response:
                submit.tap() if touch else submit.click()
            assert response.value.ok, (endpoint, response.value.status)

        def configure_retention(mode, count=None):
            page.select_option('#retention [name=retention_mode]', mode)
            for selector in ('days', 'free'):
                assert page.is_visible('#' + selector) == (selector == mode)
                assert page.is_disabled('#' + selector + ' input') == (selector != mode)
            if count:
                page.fill('#' + mode + ' input', str(count))
            confirm(True)
            save('#retention', 'PATCH', '/api/settings')
            assert C.setting('retention_mode') == mode
            page.wait_for_function('(mode)=>state.settings.retention_mode===mode', arg=mode)

        def video_check(path):
            page.fill('#newCam [name=url_main]', 'rtsp://10.23.14.24:554/' + path)
            page.fill('#newCam [name=url_sub]', 'rtsp://10.23.14.24:554/Small')
            save('#newCam', 'POST', '/api/cameras/test')
            expect(page.locator('#newCam .result')).to_contain_text('1920 × 1080')

        # Use only the local web UI to sign in, manage retention and add a camera.
        click('language')
        click('lang:es')
        expect(page.locator('#login h1')).to_have_text('Iniciar sesión')
        page.reload()
        expect(page.locator('html')).to_have_attribute('lang', 'es')
        click('language')
        click('lang:en')
        page.fill('#login [name=password]', 'management-lab-pass')
        save('#login', 'POST', '/api/login')
        nav('storage')
        page.select_option('#retention [name=root]', str(second))
        confirm(False)
        page.select_option('#retention [name=retention_mode]', 'never')
        page.click('#retention .primary')
        assert C.setting('root') == str(first) and C.setting('retention_mode') == 'free'
        configure_retention('never')
        assert C.setting('root') == str(second)
        configure_retention('days', 45)
        assert C.setting('retention_days') == '45'
        configure_retention('free', 10)
        assert C.setting('retention_free_gb') == '10'
        configure_retention('never')

        nav('cameras')
        click('add')
        page.wait_for_selector('.setupEmpty')
        page.click('[data-source=rtsp]')
        page.fill('#newCam [name=name]', 'Gate')
        video_check('Main')
        # Provide a fresh simulated recorder snapshot for the interactive zone editor.
        snap = root / 'live/live/gate/snapshot.jpg'
        snap.parent.mkdir(parents=True)
        copyfile(Path(api.WEB_DIR) / 'demo/entrance.jpg', snap)
        save('#newCam', 'POST', '/api/cameras')
        expect(page.locator('.camInfo h2')).to_have_text('Gate')
        click('edit:gate', '.camInfo')
        page.fill('#edit [name=name]', 'Courtyard')
        for field in ('recording', 'audio', 'motion_enabled'):
            page.uncheck('#edit [name=' + field + ']')
        page.fill('#edit [name=sensitivity]', '77')
        page.fill('#edit [name=min_duration]', '4')
        page.fill('#edit [name=cooldown]', '11')
        editor = page.locator('.zoneEditor')
        page.wait_for_function('document.querySelector(".zoneEditor img")?.naturalWidth > 0')
        editor.scroll_into_view_if_needed()
        rect = editor.bounding_box()
        # Pointer drags are synthesized with a mouse, including on the WebKit viewport.
        for start in (.15, .50):
            page.mouse.move(rect['x'] + start * rect['width'], rect['y'] + .2 * rect['height'])
            page.mouse.down()
            page.mouse.move(rect['x'] + (start + .25) * rect['width'], rect['y'] + .65 * rect['height'], steps=6)
            page.mouse.up()
        expect(page.locator('#rects .zone')).to_have_count(2)
        click('undo')
        expect(page.locator('#rects .zone')).to_have_count(1)
        save('#edit', 'PATCH', '/api/cameras/gate')
        expect(page.locator('.camInfo h2')).to_have_text('Courtyard')
        cam = camera()
        fields = ('recording', 'audio', 'motion_enabled', 'sensitivity', 'min_duration', 'cooldown')
        assert [cam[key] for key in fields] == [0, 0, 0, 77, 4, 11]
        zone, = json.loads(cam['zones'])
        assert abs(zone['x'] - .15) < .02 and abs(zone['h'] - .45) < .02

        menu('edit')
        click('undo')
        expect(page.locator('#rects .zone')).to_have_count(0)
        click('close', '#edit')
        assert camera()['zones'] == cam['zones']
        menu('edit')
        expect(page.locator('#rects .zone')).to_have_count(1)
        page.check('#edit [name=recording]')
        page.check('#edit [name=motion_enabled]')
        save('#edit', 'PATCH', '/api/cameras/gate')
        expect(page.locator('.camInfo')).to_contain_text('Motion on')
        assert camera()['recording'] == 1 and camera()['motion_enabled'] == 1

        menu('reconnect')
        expect(page.locator('#toast')).to_have_text('Reconnecting…')
        assert int(C.setting('reconnect_gate')) > 0
        menu('streams')
        expect(page.locator('#newCam [name=name]')).to_have_value('Courtyard')
        video_check('MainAlternate')
        save('#newCam', 'POST', '/api/cameras/gate/streams')
        expect(page.locator('#modal')).not_to_be_visible()
        assert C.cam_urls(camera())[0].endswith('/MainAlternate')
        assert camera()['zones'] == cam['zones'] and camera()['audio'] == 0

        menu('history')
        expect(page.locator('#camFilter')).to_have_value('gate')
        page.select_option('#typeFilter', 'locked')
        page.fill('#eventDay', '2025-02-10')
        click('clearEvents')
        expect(page.locator('#camFilter')).to_have_value('all')
        expect(page.locator('#typeFilter')).to_have_value('all')
        expect(page.locator('#eventDay')).to_have_value('')
        nav('cameras')
        menu('export')
        expect(page.locator('#exportCam')).to_have_value('gate')
        page.select_option('#exportClip [name=duration]', '60')
        close()
        snap.touch()
        menu('watch')
        page.wait_for_selector('#grid [data-cam=gate]')
        # The first-frame watchdog gives a starting camera 10 seconds before
        # exposing snapshot recovery. Verify the poster during that interval.
        page.wait_for_selector('#grid .media video[poster]')
        page.wait_for_function('document.querySelector("#grid .media img")?.naturalWidth > 0', timeout=14000)
        page.evaluate('window.savedPlayer=players[0]')
        click('settings')
        page.check('#zones')
        expect(page.locator('#grid .zoneFrame .zone')).to_have_count(1)
        assert page.evaluate('players[0]===window.savedPlayer && !window.savedPlayer.dead')
        expect(page.locator('#modal .recorderClock time')).to_have_text(
            re.compile(r'^(?:[1-9]|1[0-2]):\d\d:\d\d (?:AM|PM)$'))
        close()
        click('settings')
        expect(page.locator('#zones')).to_be_checked()
        page.uncheck('#zones')
        expect(page.locator('#grid .zoneFrame')).to_have_count(0)
        page.select_option('#lang', 'es')
        expect(page.locator('#modalTitle')).to_have_text('Ajustes')
        page.select_option('#lang', 'en')
        click('logs')
        expect(page.locator('.log')).to_contain_text('Reconnect requested')
        expect(page.locator('.log')).to_contain_text('Streams updated')
        close()
        if page.is_visible('#health .system'):
            click('nav:storage', '#health')
        else:
            nav('storage')
        expect(page.locator('#retention [name=root]')).to_be_disabled()
        nav('cameras')
        click('watch:gate', '.cameraItem')
        page.wait_for_selector('#grid [data-cam=gate]')
        nav('cameras')

        # Destructive actions touch only this test's ephemeral row and temporary file.
        placeholder = second / 'sample.mp4'
        placeholder.write_bytes(b'protected test fixture')
        confirm(False)
        menu('remove')
        assert camera() is not None
        confirm(True)
        menu('remove')
        expect(page.locator('.camInfo')).to_have_count(0)
        assert camera() is None and placeholder.read_bytes() == b'protected test fixture'
        click('settings')
        click('logout')
        page.wait_for_selector('#login')
        assert db.execute('SELECT count(*) FROM sessions').fetchone()[0] == 0
        assert not errors, errors
        print('PASS ·', 'WebKit phone' if touch else 'Chrome desktop',
              '· language, sessions, retention, RTSP, camera settings, zones, context menu, filters and logs')


if __name__ == '__main__':
    main()
