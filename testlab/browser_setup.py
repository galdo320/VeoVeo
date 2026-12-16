"""Run the web + SQLite onboarding flow with only device I/O simulated."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread, local
from unittest.mock import patch
from contextlib import ExitStack
from socketserver import BaseRequestHandler, UnixStreamServer
import os

from playwright.sync_api import sync_playwright
from nvr import api, common as C, onboarding
from testlab.test_onboarding import CAM, LOGIN, aqara_info, sample
from testlab import test_onvif_media as soap

OUT = Path(__file__).resolve().parents[1] / 'outputs'


def stream_info(url, **kwargs):
    if ':8554/ch' in url:
        return aqara_info(url)
    return sample(1920,1080) if 'Main' in url else sample(640,360)


def missing_channel(url, **kwargs):
    if url.endswith('/ch2'):
        raise RuntimeError('channel unavailable')
    return stream_info(url, **kwargs)


def main():
    with ExitStack() as stack:
        temp = stack.enter_context(TemporaryDirectory())
        folder = Path(temp)
        recordings = str(folder / 'recordings')
        os.mkdir(recordings)
        stack.enter_context(patch.multiple(C, DATA_DIR=temp, LIVE_DIR=str(folder/'live'),
            CACHE_DIR=str(folder/'cache'), DB_PATH=str(folder/'config.db'),
            KEY_PATH=str(folder/'test.key'), ALLOWED_ROOTS=[recordings],
            DEFAULTS={**C.DEFAULTS, 'root': recordings}, _local=local(), stream_info=stream_info))
        stack.enter_context(patch.dict(os.environ, {'NVR_PASSWORD':'setup-test-password'}))
        # Use the real socket, session and SOAP parsers. Replace just the LAN
        # announcements and individual device replies.
        sessions = stack.enter_context(patch.object(api, 'SESSIONS', {}))
        stack.enter_context(patch.dict(os.environ, {'NVR_DISCOVERY_DIR': temp}))
        search = stack.enter_context(patch.object(onboarding.discovery, '_collect', return_value=[CAM]))
        helper = onboarding.discovery._Responder()

        def expire_setup():
            # Age only this lab's setup lists, leaving the login and clock intact.
            with onboarding._lock:
                session, = sessions.values()
                tickets = session['camera_setup']
                assert tickets
                for token, (purpose, _, value) in tickets.items():
                    tickets[token] = (purpose, 0, value)
            helper.valid_until = 0

        class LocalDiscovery(BaseRequestHandler):
            def handle(self):
                helper.handle(self.request)
        unix = stack.enter_context(UnixStreamServer(onboarding.discovery._socket_path(), LocalDiscovery))
        Thread(target=unix.serve_forever, daemon=True).start()
        stack.callback(unix.shutdown)
        stack.enter_context(patch.object(onboarding.onvif_media, '_post', side_effect=[
            soap.caps('http://10.23.14.24/onvif/media'),
            soap.profiles([(1920, 1080),(640, 360)]),
            soap.uri('rtsp://10.23.14.24/Main'), soap.uri('rtsp://10.23.14.24/Small')]))
        db = C.init_db()
        stack.callback(db.close)
        api.bootstrap_user()
        server = stack.enter_context(api.ThreadingHTTPServer(('127.0.0.1',0),api.Handler))
        Thread(target=server.serve_forever,daemon=True).start()
        stack.callback(server.shutdown)
        playwright = stack.enter_context(sync_playwright())
        touch = os.getenv('VEOVEO_TEST_WEBKIT')=='1'
        browser = playwright.webkit.launch() if touch else playwright.chromium.launch(channel='chrome')
        stack.callback(browser.close)
        page = browser.new_page(viewport={'width':390,'height':844} if touch else {'width':1280,'height':970},
                                is_mobile=touch, has_touch=touch)
        page.set_default_timeout(4500)
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.goto('http://127.0.0.1:%d/' % server.server_port)
        def click(action):
            page.locator(f'[data-do="{action}"]').first.click()
        def fill_login():
            for key, val in LOGIN.items():
                page.fill(f'#newCam [name={key}]', val)

        def detect():
            page.click('#newCam .primary')
            page.wait_for_selector('#chooseStreams, #newCam .result.error')
            assert page.locator('#chooseStreams').is_visible(), page.inner_text('#newCam .result')

        def identify():
            fill_login()
            detect()

        def verify():
            page.click('#chooseStreams .primary')
            page.wait_for_selector('dialog', state='hidden')

        def check_identity(index):
            # Other cameras advertise the same name. Never try a replacement,
            # even if it occupies the same address or position in the list.
            original = search.return_value
            camera = original[index]
            before = db.execute('SELECT COUNT(*) FROM cameras').fetchone()[0]
            fill_login()
            expire_setup()
            with patch.object(C, 'stream_info', wraps=stream_info) as probe, \
                    patch.object(onboarding.onvif_media, 'profiles') as onvif:
                for change in [dict(name='Another camera'), dict(model='Other model'),
                               dict(host='10.20.30.19', endpoint='http://10.20.30.19/onvif/device_service')]:
                    search.return_value = list(original)
                    search.return_value[index] = dict(camera, **change)
                    helper.valid_until = 0
                    page.click('#newCam .primary')
                    page.wait_for_selector('#newCam .result.error')
                    assert 'same camera' in page.inner_text('#newCam .result')
                    assert camera['host'] in page.inner_text('#newCam .selectedDevice')
                    probe.assert_not_called()
                    onvif.assert_not_called()
                    assert db.execute('SELECT COUNT(*) FROM cameras').fetchone()[0] == before
            search.return_value = original
            helper.valid_until = 0
            assert all(page.input_value(f'#newCam [name={key}]') == val for key, val in LOGIN.items())
            detect()  # Retry without reselecting the device or retyping the login.
            assert camera['host'] in page.inner_text('#chooseStreams .found')

        def check_profile_change(name):
            # Keep CH3 for recording and CH1 for motion. Losing CH2 changes
            # the index of CH3, so stale positions would now select CH4.
            before = db.execute('SELECT COUNT(*) FROM cameras').fetchone()[0]
            page.click('[data-which="0"][data-index="2"]')
            page.click('[data-which="1"][data-index="0"]')
            page.uncheck('#chooseStreams [name=audio]')
            expire_setup()
            with patch.object(C, 'stream_info', missing_channel):
                page.click('#chooseStreams .primary')
                page.wait_for_selector('#chooseStreams .result:has-text("Review")')
            assert db.execute('SELECT COUNT(*) FROM cameras').fetchone()[0] == before
            assert page.locator('.profileRow').count() == 3
            assert page.input_value('#chooseStreams [name=name]') == name
            assert not page.is_checked('#chooseStreams [name=audio]')
            assert page.is_checked('#chooseStreams [name=dual]')
            assert page.get_attribute('[data-which="0"][aria-pressed=true]', 'data-index') == '1'
            assert page.get_attribute('[data-which="1"][aria-pressed=true]', 'data-index') == '0'

        def check_expired_save_identity(index, name):
            original = search.return_value
            before = db.execute('SELECT COUNT(*) FROM cameras').fetchone()[0]
            expire_setup()
            search.return_value = list(original)
            # Only the ONVIF device reference differs. The address, model
            # and user-visible name match the previously selected device.
            search.return_value[index] = dict(original[index], reference='urn:uuid:another-camera')
            with patch.object(C, 'stream_info') as probe:
                page.click('#chooseStreams .primary')
                page.wait_for_selector('#chooseStreams .result.error')
                assert 'same camera' in page.inner_text('#chooseStreams .result')
                probe.assert_not_called()
            assert page.input_value('#chooseStreams [name=name]') == name
            assert db.execute('SELECT COUNT(*) FROM cameras').fetchone()[0] == before
            search.return_value = original
            helper.valid_until = 0

        assert page.locator('html').get_attribute('lang')=='en'
        page.fill('#login [name=password]', 'setup-test-password')
        page.click('#login .primary')
        click('nav:cameras')
        click('add')
        page.click('[data-device="0"]')
        assert page.input_value('#connectionType')=='onvif'
        page.select_option('#connectionType','rtsp')
        assert page.input_value('#newCam [name=url_main]')=='rtsp://10.23.14.24:554/'
        assert 'motion detection' in page.inner_text('#newCam #subHint')
        assert page.locator('#connectionType option').count()==2
        page.select_option('#connectionType','onvif')
        expire_setup()
        searches = search.call_count
        identify()
        assert search.call_count == searches + 1
        assert page.locator('.profileRow').count() == 2
        page.fill('#chooseStreams [name=name]', 'Entrance')
        verify()
        page.wait_for_selector('.camInfo h2:text-is("Entrance")')
        click('add')
        page.wait_for_selector('[data-device="0"]:disabled')
        search.return_value = []
        helper.valid_until = 0
        page.click('#searchAgain')
        page.wait_for_selector('.setupEmpty')
        # Four identically named ONVIF devices, a different brand already
        # saved, and a DNS-SD stream service without an ONVIF profile.
        search.return_value = [
            dict(host=f'10.20.30.{i}',name='Aqara_IPC',model='AQARA',
                 endpoint=f'http://10.20.30.{i}/onvif/device_service') for i in range(11,15)
        ] + [CAM,dict(host='10.20.30.27',name='Workshop',model='RTSP',source='rtsp',port=7554)]
        helper.valid_until=0
        page.click('#searchAgain')
        page.wait_for_selector('#filterDevices')
        assert page.locator('[data-device]').count()==6
        assert page.locator('[data-device]:disabled').count()==1
        page.fill('#filterDevices','Workshop')
        assert page.locator('[data-device]:visible').count()==1
        page.locator('[data-device]:visible').click()
        assert page.input_value('#newCam [name=url_main]')=='rtsp://10.20.30.27:7554/'
        page.click('#changeDevice')
        page.set_viewport_size({'width':390,'height':844})
        page.wait_for_timeout(180)
        OUT.mkdir(exist_ok=True)
        page.screenshot(path=OUT/'VeoVeo-Discover.jpg',quality=94)
        for i,name in enumerate(['Driveway','Backyard','Side gate','Deck']):
            page.click(f'[data-device="{i}"]')
            assert not page.locator('[name=host]').count()
            assert page.input_value('#connectionType')=='aqara'
            if not i:
                page.select_option('#connectionType','onvif')
                assert page.input_value('#connectionType')=='onvif'
                page.select_option('#connectionType','aqara')
            if i == 1:
                check_identity(i)
            else:
                identify()
            assert page.locator('.profileRow').count()==4
            assert page.locator('.roleBtn[aria-pressed=true]').evaluate_all('els=>els.map(el=>el.dataset.index)')==['0','3']
            page.fill('#chooseStreams [name=name]',name)
            if i==0:
                page.locator('#chooseStreams [name=name]').blur()
                for w,h in [(320,720),(360,780),(390,844),(820,1180),(1280,960)]:
                    page.set_viewport_size({'width':w,'height':h})
                    assert page.locator('#modal').evaluate('el=>el.scrollWidth<=el.clientWidth+1'),w
                page.wait_for_timeout(200)
                page.screenshot(path=OUT/'VeoVeo-Flujos.jpg',quality=94)
                page.set_viewport_size({'width':390,'height':844})
                page.click('[data-which="1"][data-index="2"]')
                assert '720p' in page.inner_text('#chooseStreams #subHint')
                page.uncheck('#chooseStreams [name=dual]')
                assert '1520p' in page.inner_text('#chooseStreams #subHint')
                assert page.locator('[data-which="1"]:visible').count() == 0
                page.check('#chooseStreams [name=dual]')
                assert page.get_attribute('[data-which="1"][aria-pressed=true]', 'data-index') == '2'
                expire_setup()  # Both the device and profiles have expired.
            if i == 2:
                check_profile_change(name)
            if i == 3:
                check_expired_save_identity(i, name)
            page.click('#chooseStreams .primary')
            page.wait_for_selector(f'[data-device="{i}"]:disabled')
            assert page.locator('[data-device]:disabled').count()==i+2
            camera = db.execute('SELECT host,height,audio FROM cameras WHERE name=?', (name,)).fetchone()
            assert camera['host'] == f'10.20.30.{11+i}'
            if i == 2:
                assert camera['height'] == 720 and not camera['audio']
        page.click('dialog [data-do=close]')
        page.wait_for_selector('.camInfo h2:text-is("Deck")')
        assert '1280 × 720' in page.locator('.camInfo').nth(1).inner_text()
        click('streams:driveway')
        assert page.input_value('#newCam [name=host]') == '10.20.30.11'
        page.fill('#newCam [name=host]', 'rtsp://10.20.30.11:8554/ch2')
        identify()
        assert page.get_attribute('[data-which="1"][aria-pressed=true]', 'data-index') == '2'
        page.uncheck('input[name=dual]')
        assert 'recording stream' in page.inner_text('#chooseStreams #subHint')
        expire_setup()
        verify()
        assert not db.execute("SELECT url_sub FROM cameras WHERE name='Driveway'").fetchone()['url_sub']
        assert page.locator('.camInfo').count() == 5
        click('streams:driveway')
        identify()
        assert not page.is_checked('#chooseStreams [name=dual]')
        page.click('dialog [data-do=close]')
        with page.expect_download() as done:
            click('inventory')
        csv = done.value.path().read_text(encoding='utf-8-sig')
        assert 'Driveway' in csv and 'Deck' in csv and len(csv.splitlines())==6
        for secret in ['10.20.30.', 'rtsp://', LOGIN['username'], LOGIN['password']]:
            assert secret not in csv
        click('nav:events')
        click('export')
        assert page.locator('#modal').evaluate('el=>el.scrollWidth<=el.clientWidth+1')
        page.click('#prepareClip')
        page.wait_for_selector('#exportStatus.error')
        page.click('dialog [data-do=close]')
        click('nav:cameras')
        for w,h in [(320,720),(390,844),(820,1180),(1180,820),(1440,950)]:
            page.set_viewport_size({'width':w,'height':h})
            assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
            assert page.locator('.cameraItem').evaluate_all('els=>els.every(el=>el.scrollWidth<=el.clientWidth+2)'),w
        # A fresh manual catalog can return equal-resolution streams in a
        # different order. Keep the roles even if the first verification fails.
        click('add')
        page.click('[data-source=rtsp]')
        page.fill('#newCam [name=name]', 'Office')
        url = 'rtsp://10.20.30.31:554/'
        page.fill('#newCam [name=url_main]', url + 'A')
        page.fill('#newCam [name=url_sub]', url + 'B')
        page.click('#moreUrls')
        page.fill('#newCam [name=extra]', url + 'C')
        identify()
        expire_setup()
        initial = onboarding._manual_profiles
        def reverse_order(data):
            host, records = initial(data)
            return host, records[::-1]
        with patch.object(onboarding, '_manual_profiles', side_effect=reverse_order) as catalog, \
                patch.object(C, 'stream_info', side_effect=[sample(640,360)]*3+[RuntimeError('offline')]) as probe:
            page.click('#chooseStreams .primary')
            page.wait_for_selector('#chooseStreams .result.error')
            assert probe.call_count == 4 and probe.call_args.args[0].endswith('/A')
            assert catalog.call_count == 1
            assert db.execute('SELECT COUNT(*) FROM cameras').fetchone()[0] == 5
        with patch.object(onboarding, '_manual_profiles', wraps=initial) as read_again:
            verify()
            read_again.assert_not_called()
        office = db.execute("SELECT * FROM cameras WHERE name='Office'").fetchone()
        assert [s[-2:] for s in C.cam_urls(office)] == ['/A','/B']
        assert not errors, errors
        print('PASS · ONVIF, mixed devices, four Aqara setups without IP, expired device and profile lists, '
              'identity changes, stream review, mobile edit, CSV and empty export')


if __name__ == '__main__':
    main()
