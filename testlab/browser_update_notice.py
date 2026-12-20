"""Exercise live app update notices entirely against a simulated recorder.

Run python3 -m testlab.browser_update_notice with Chrome or set
VEOVEO_TEST_WEBKIT=1 for mobile WebKit. No recorder or GitHub access.
"""
import os
from pathlib import Path
from time import time
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

WEB = Path(__file__).resolve().parents[1] / 'web'
ORIGIN = 'http://updates.invalid'
DAY = 86_400_000


def main():
    touch = os.getenv('VEOVEO_TEST_WEBKIT') == '1'
    with sync_playwright() as pw:
        browser = pw.webkit.launch() if touch else pw.chromium.launch(channel='chrome')
        page = browser.new_page(is_mobile=touch, has_touch=touch, viewport=dict(width=390, height=844))
        page.set_default_timeout(8000)
        errors, reads, submitted = [], [], []
        page.on('pageerror', lambda e: errors.append(str(e)))
        # Advance only the recorder's clock. A client clock or sleep-based
        # snooze would never expire during this test.
        start = int(time() * 1000)
        state = dict(now=start, version='0.8.19', cameras=[])
        status = dict(current=state['version'], phase='available', repo='example/recorder',
                      fingerprint='af' * 32, latest='0.8.20', channel='preview', checked=start // 1000)

        def route(r):
            url = urlsplit(r.request.url)
            if url.netloc != 'updates.invalid':
                errors.append('unexpected origin')
                return r.abort()
            if r.request.method != 'GET':
                submitted.append((url.path, r.request.method, r.request.post_data_json))
                if submitted[-1] == ('/api/updates', 'POST', dict(action='install', version='0.8.21')):
                    status.update(phase='updated', current='0.8.21', previous=state['version'])
                    state.update(version=status['current'])
                    state.pop('update_available', None)
                    return r.fulfill(json=status)
                return r.fulfill(status=400, json={'error': 'unexpected action'})
            if url.path == '/api/state':
                return r.fulfill(json=state)
            if url.path == '/api/events':
                return r.fulfill(json=[])
            if url.path == '/api/me':
                return r.fulfill(json={'user': 'fixture', 'admin': True})
            if url.path == '/api/updates':
                reads.append(status['latest'])
                return r.fulfill(json=status)
            return r.fulfill(path=WEB / (url.path.lstrip('/') or 'index.html'))

        page.route('**/*', route)
        notice = page.locator('#updateNotice')
        later = notice.locator('[data-do^="laterUpdate:"]')
        review = notice.locator('[data-do^="reviewUpdate:"]')
        install = page.locator('#updates [data-update=install]')
        cancel = page.locator('#updates [data-update=cancel]')
        close = page.locator('#modal [data-do=close]')

        def click(control):
            control.tap() if touch else control.click()

        def fits():
            for w, h in [(320, 568), (844, 390), (820, 1180), (1280, 800), (390, 844)]:
                page.set_viewport_size(dict(width=w, height=h))
                assert notice.evaluate("""el => el.scrollWidth <= el.clientWidth+1 &&
                    [...el.querySelectorAll('button')].every(b => {
                        const r = b.getBoundingClientRect();
                        return r.width && r.height && r.left >= -1 && r.right <= innerWidth+1;
                    })"""), (w, h)

        page.goto(ORIGIN)
        expect(page.locator('main')).to_be_visible()
        expect(notice).to_be_hidden()
        click(page.locator('[data-do=settings]'))
        state['update_available'] = status['latest']
        page.evaluate('refresh()')
        # An arrival during a settings edit must leave the dialog intact.
        expect(page.locator('#appSettings')).to_be_visible()
        click(close)
        expect(notice).to_contain_text('0.8.20')
        expect(later).to_have_text('Later')
        expect(review).to_have_text('Install now')
        fits()
        click(later)
        expect(notice).to_be_hidden()
        state['now'] = start + DAY - 60_000
        page.reload()
        expect(page.locator('main')).to_be_visible()
        expect(notice).to_be_hidden()
        state['now'] = start + DAY + 60_000
        page.evaluate('refresh()')
        expect(notice).to_be_visible()
        click(later)
        expect(notice).to_be_hidden()
        state['update_available'] = status['latest'] = '0.8.21'
        page.evaluate('refresh()')
        expect(notice).to_contain_text('0.8.21')
        click(page.locator('[data-do=settings]'))
        page.select_option('#lang', 'es')
        click(close)
        expect(later).to_have_text('Más tarde')
        expect(review).to_have_text('Instalar ahora')
        fits()
        assert not submitted, submitted

        # Always check the recorder again before showing a confirmation.
        # A stale notice must never take the user straight to installing
        # a different version or a release the recorder no longer offers.
        for field, value in [('latest', '0.8.22'), ('current', '0.8.20'),
                             ('phase', 'current'), ('repo', '')]:
            original = status[field]
            status[field] = value
            with page.expect_response(ORIGIN + '/api/updates'):
                click(review)
            expect(page.locator('#updates')).to_be_visible()
            expect(page.locator('#updateActions button').first).to_be_visible()
            expect(install).to_have_count(0)
            assert reads[-1] == status['latest'] and not submitted
            click(close)
            status[field] = original
            page.reload()
        expect(review).to_be_visible()
        with page.expect_response(ORIGIN + '/api/updates'):
            click(review)
        expect(install).to_be_visible()
        expect(page.locator('#updates')).to_contain_text('0.8.21')
        click(cancel)
        expect(install).to_have_count(0)
        assert reads[-1] == '0.8.21' and not submitted
        click(close)
        page.reload()
        click(review)
        expect(cancel).to_be_visible()
        assert not submitted, submitted
        with page.expect_navigation():
            click(install)
        expect(page.locator('main')).to_be_visible()
        expect(notice).to_be_hidden()
        assert submitted == [('/api/updates', 'POST', dict(action='install', version='0.8.21'))], submitted
        assert not errors, errors
        print('PASS · app notice, 24 h snooze, new release, stale notice, cancel and explicit install,',
              'EN/ES, 320–1280 px ·', 'WebKit touch' if touch else 'Chrome')
        browser.close()


if __name__ == '__main__':
    main()
