"""Exercise the settings panel against a local Tailscale API double, without joining a network."""
import os
from pathlib import Path
from time import time
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

WEB = Path(__file__).resolve().parents[1] / 'web'


def main():
    touch = os.getenv('VEOVEO_TEST_WEBKIT') == '1'
    with sync_playwright() as pw:
        browser = pw.webkit.launch() if touch else pw.chromium.launch()
        page = browser.new_page(is_mobile=touch, has_touch=touch, viewport=dict(width=390, height=844))
        page.set_default_timeout(7000)
        errors, submitted, reads, blocked = [], [], [], []
        page.on('pageerror', lambda e: errors.append(str(e)))
        code = 'example-login-for-local-test'
        url = 'https://login.tailscale.com/a/' + code
        status = dict(ok=True, supported=True, enabled=False, state='off', ip='', url='', error='')
        account = dict(user='fixture', admin=True)

        def route(r):
            target = urlsplit(r.request.url)
            if target.netloc != 'recorder.invalid':
                blocked.append(target.netloc)
                return r.abort()
            if target.path == '/api/me':
                return r.fulfill(json=account)
            if target.path == '/api/events':
                return r.fulfill(json=[])
            if target.path == '/api/state':
                return r.fulfill(json=dict(now=int(time()*1000), version='0.8.13', cameras=[]))
            if target.path == '/api/tailscale':
                if r.request.method == 'POST':
                    action = r.request.post_data_json['action']
                    submitted.append(action)
                    assert r.request.post_data_json == {'action': action}
                    if action == 'enable':
                        status.update(enabled=True, state='downloading')
                    elif action == 'retry':
                        status.update(enabled=True, state='starting')
                    else:
                        assert action == 'disable'
                        status.update(enabled=False, state='off', url='', ip='')
                else:
                    reads.append(status['state'])
                    if status['state'] == 'unreachable':
                        return r.abort('connectionreset')
                return r.fulfill(json=status)
            return r.fulfill(path=WEB/(target.path.lstrip('/') or 'index.html'))

        page.route('**/*', route)
        page.goto('http://recorder.invalid/')
        panel = page.locator('#remoteAccess')

        def click(selector):
            control = page.locator(selector)
            control.tap() if touch else control.click()

        def act(action):
            click('[data-remote="' + action + '"]')

        def wait(state):
            page.wait_for_selector('#remoteAccess[data-state="' + state + '"]')

        def open_panel():
            click('.sidebarSettings')
            click('[data-do=remoteAccess]')
            wait(status['state'])

        def fits():
            for w, h in [(320, 568), (390, 844), (844, 390), (1366, 800)]:
                page.set_viewport_size(dict(width=w, height=h))
                assert page.locator('#modal').evaluate('el=>el.scrollWidth<=el.clientWidth+1'), w
                assert panel.evaluate("""el => Array.from(el.querySelectorAll('button,a')).every(
                    b => b.getBoundingClientRect().height >= 44)""")
            page.set_viewport_size(dict(width=390, height=844))

        open_panel()
        assert not submitted and 'GitHub' in panel.inner_text()
        assert 'Remote access' == page.locator('#modalTitle').inner_text()
        fits()
        if touch:
            page.touchscreen.tap(1, 1)
        else:
            page.mouse.click(1, 1)
        assert panel.is_visible()
        act('enable')
        wait('downloading')
        status.update(state='login', url=url)
        wait('login')
        link = panel.locator('a')
        assert link.get_attribute('href') == url and link.get_attribute('target') == '_blank'
        assert 'noreferrer' in link.get_attribute('rel')
        assert code not in panel.inner_text()
        assert not page.evaluate("s=>JSON.stringify([localStorage,sessionStorage]).includes(s)", code)
        fits()
        assert not blocked and submitted == ['enable']
        status.update(state='approval', url='')
        wait('approval')
        assert not link.count() and 'administrator' in panel.inner_text()
        status.update(state='online', ip='100.124.122.121')
        wait('online')
        assert not link.count() and code not in panel.inner_html()
        assert panel.locator('input').input_value() == 'http://100.124.122.121:8099/'
        assert '1520p' in panel.inner_text() and 'iPhone' in panel.inner_text()
        fits()
        page.evaluate("""() => { document.execCommand = command => command === 'copy' }""")
        act('copy')
        assert panel.locator('.remoteContent small').is_visible()
        act('disable')
        wait('off')
        assert not panel.locator('input').count()
        click('#remoteAccess [data-do=settings]')
        page.select_option('#lang', 'es')
        status.update(state='error', enabled=True, error='verify')
        click('[data-do=remoteAccess]')
        wait('error')
        assert page.locator('#modalTitle').inner_text() == 'Acceso remoto'
        assert 'verificar la descarga' in panel.inner_text()
        fits()
        act('retry')
        wait('starting')
        assert submitted == ['enable', 'disable', 'retry']
        status.update(state='offline', error='')
        wait('offline')
        assert 'Sin conexión' in panel.inner_text() and panel.locator('[data-remote=retry]').is_visible()
        status.update(state='unreachable')
        page.wait_for_selector('[data-remote=refresh]')
        status.update(state='remote', url=url, ip='100.64.1.2')
        act('refresh')
        wait('remote')
        assert not panel.locator('[data-remote], input, a').count()
        assert 'red local' in panel.inner_text()
        click('[data-do=close]')
        for link_url in ('https://login.tailscale.com.example.org/a/test', 'http://login.tailscale.com/a/test',
                         'https://login.tailscale.com/a/test?extra=1', 'https://login.tailscale.com/a/../test'):
            status.update(state='login', url=link_url)
            open_panel()
            assert not panel.locator('a').count()
            click('[data-do=close]')
        for bad_ip in ('100.63.255.254', '100.128.0.1', '100.64.1.256', '100.64.1.2/'):
            status.update(state='online', ip=bad_ip)
            open_panel()
            assert not panel.locator('input').count()
            click('[data-do=close]')
        status.update(state='unsupported', supported=False, enabled=False)
        open_panel()
        assert not panel.locator('[data-remote], a, input').count()
        click('[data-do=close]')
        status.update(state='login', supported=True, enabled=True, url=url)
        open_panel()
        click('[data-do=close]')
        n = len(reads)
        page.wait_for_timeout(2150)
        assert len(reads) == n and submitted == ['enable', 'disable', 'retry']
        account.update(admin=False)
        with page.expect_response('http://recorder.invalid/api/me'):
            click('.sidebarSettings')
        page.evaluate('new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))')
        assert not page.locator('[data-do=remoteAccess]').count()
        assert not blocked and not errors, (blocked, errors)
        browser.close()
        print('PASS Tailscale opt-in, enrollment, copy, retry, local-only controls, offline states, EN/ES, responsive layout.')


if __name__ == '__main__':
    main()
