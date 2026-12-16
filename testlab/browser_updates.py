"""Exercise the real settings UI with a local, deterministic update API double."""
import os
from pathlib import Path
from time import time
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

WEB = Path(__file__).resolve().parents[1] / 'web'


def main():
    with sync_playwright() as pw:
        touch = os.getenv('VEOVEO_TEST_WEBKIT') == '1'
        browser = pw.webkit.launch() if touch else pw.chromium.launch(channel='chrome')
        page = browser.new_page(is_mobile=touch, has_touch=touch)
        page.set_default_timeout(10000)
        status = dict(current='0.5.0', phase='idle', repo='', fingerprint='')
        errors, submitted, next_reads = [], [], []
        failures = ['not_ready', 'backup_failed']
        page.on('pageerror', lambda err: errors.append(str(err)))

        def route(request):
            url = urlsplit(request.request.url)
            assert url.netloc == 'updates.invalid'
            if url.path == '/api/events':
                return request.fulfill(json=[])
            if url.path == '/api/me':
                return request.fulfill(json={'user': 'fixture', 'admin': True})
            if url.path == '/api/state':
                return request.fulfill(json=dict(now=int(time()*1000), cameras=[], version=status['current']))
            if url.path == '/api/updates':
                if request.request.method == 'POST':
                    data = request.request.post_data_json
                    submitted.append(data)
                    if data['action'] == 'configure':
                        status.update(phase='checking')
                        if len(submitted) == 1:
                            next_reads.append(dict(phase='failed', error='no_release'))
                        else:
                            next_reads.append(dict(phase='available', repo=data['repo'], fingerprint=data['fingerprint'],
                                                   checked=int(time()), latest='0.5.1', error=''))
                    elif data['action'] == 'check':
                        status.update(phase='current', checked=int(time()))
                    elif data['action'] == 'install':
                        if failures:
                            return request.fulfill(status=503, json={'ok': False, 'code': failures.pop(0)})
                        status.update(phase='downloading')
                        next_reads.extend([dict(phase='restarting'), None,
                                           dict(phase='updated', current='0.5.1', previous='0.5.0')])
                    elif data['action'] == 'rollback':
                        status.update(phase='restarting')
                        next_reads.append(dict(phase='rolled_back', current='0.5.0', previous=''))
                elif next_reads:
                    change = next_reads.pop(0)
                    if change is None:
                        return request.abort('connectionreset')
                    status.update(change)
                return request.fulfill(json=status)
            return request.fulfill(path=WEB/(url.path.lstrip('/') or 'index.html'))

        page.route('**/*', route)
        page.goto('http://updates.invalid/')

        def click(selector):
            control = page.locator(selector)
            control.tap() if touch else control.click()

        def act(name):
            click(f'[data-update="{name}"]')

        def open_panel():
            click('[data-do="settings"]')
            click('[data-do="updates"]')
            page.wait_for_selector('#updates')

        def fits():
            for w, h in [(320, 568), (390, 844), (844, 390), (820, 1180), (1280, 800)]:
                page.set_viewport_size(dict(width=w, height=h))
                assert page.locator('#modal').evaluate('el=>el.scrollWidth<=el.clientWidth+1'), w
            page.set_viewport_size(dict(width=390, height=844))

        open_panel()
        page.wait_for_selector('#updateSource')
        assert page.text_content('#modalTitle') == 'Updates'
        fits()
        page.fill('#updates [name=repo]', 'https://github.com/example/recorder')
        page.fill('#updates [name=fingerprint]', 'f')
        click('#updateSource button')
        assert '64' in page.text_content('#updates .error') and not submitted
        page.fill('#updates [name=fingerprint]', ':'.join(['AF']*32))
        click('#updateSource button')
        fits()
        act('cancel')
        assert not submitted
        click('#updateSource button')
        act('configure')
        page.wait_for_selector('#updateSource')
        assert 'public release' in page.text_content('#updates .error')
        click('#updateSource button')
        act('configure')
        page.wait_for_selector('[data-update="review"]')
        assert submitted == [dict(action='configure', repo='example/recorder', fingerprint='af'*32)]*2
        click('#updates summary')
        fits()
        act('review')
        act('cancel')
        assert len(submitted) == 2
        for expected in ('still starting', 'backup failed'):
            act('review')
            act('install')
            page.wait_for_selector('[data-update="retry"]')
            assert expected in page.text_content('#updates .error')
            act('retry')
        act('review')
        with page.expect_navigation():
            act('install')
        assert submitted[2:] == [dict(action='install', version='0.5.1')]*3
        open_panel()
        act('check')
        page.wait_for_selector('.updateBanner strong:text("Up to date")')
        click('[data-do="close"]')
        click('[data-do="settings"]')
        page.select_option('#lang', 'es')
        click('[data-do="updates"]')
        act('return')
        assert 'configuración' in page.text_content('#updates')
        fits()
        with page.expect_navigation():
            act('rollback')
        assert submitted[5:] == [dict(action='check'), dict(action='rollback', version='0.5.0')]
        status.update(phase='failed', error='bad_signature')
        open_panel()
        page.wait_for_selector('#updates .error:text("firma")')
        assert not page.locator('#updateSource').count()
        fits()
        assert not errors, errors
        print('PASS · update panel, failed source, confirmation, restart, rollback, EN/ES, 320–1280 px ·',
              'WebKit touch' if touch else 'Chrome')
        browser.close()


if __name__ == '__main__':
    main()
