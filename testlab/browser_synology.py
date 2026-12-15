"""Exercise the generated Synology setup page and its download without network access."""
from ipaddress import IPv4Interface
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import sync_playwright
import yaml

from tools import release


def check(page, touch):
    downloads = []
    page.on('download', lambda event: downloads.append(event))
    assert page.locator('html').get_attribute('lang') == 'en'
    assert page.locator('.brand img').evaluate('img=>img.complete && img.naturalWidth>0')
    assert page.input_value('#port') == '8099'
    assert page.input_value('#mask') == '24'
    assert page.locator('#mask option').count() == 15
    assert not page.locator('#visit a').count()
    button = page.locator('#project button')
    click = button.tap if touch else button.click

    def fill(host, bits, port):
        page.fill('#host', host)
        page.select_option('#mask', str(bits))
        page.fill('#port', str(port))

    zone = page.evaluate("Intl.DateTimeFormat().resolvedOptions().timeZone")
    for host, bits, port in [('192.168.44.23', 24, 8099), ('172.28.119.22', 21, 1024),
                             ('10.23.1.254', 30, 65535), ('192.168.6.255', 16, 8123)]:
        fill(host, bits, port)
        network = str(IPv4Interface(f'{host}/{bits}').network)
        assert network in page.inner_text('#scope')
        assert page.locator('#visit a').get_attribute('href') == f'http://{host}:{port}/'
        with page.expect_download() as event:
            click()
        download = event.value
        assert download.suggested_filename == 'docker-compose.yml'
        assert not download.failure(), download.failure()
        text = download.path().read_text(encoding='utf-8')
        expected = release.synology_template()
        for token, value in {'HOST': host, 'PORT': str(port), 'LAN': network, 'ZONE': zone}.items():
            expected = expected.replace('@'+token+'@', value)
        assert text == expected, 'Downloaded project differs from the release template'
        services = yaml.safe_load(text)['services']
        assert services['web']['ports'] == [f'{host}:{port}:8099/tcp', f'{host}:8189:18189/udp']
        assert services['web']['environment']['TZ'] == zone
        assert services['localmedia']['environment'] == {'VEO_LAN_IP': host, 'VEO_LAN_CIDR': network}
        assert services['realtime']['environment']['MTX_WEBRTCADDITIONALHOSTS'] == host

    for host in ['127.0.0.1', '192.0.2.10', '172.32.0.1', '172.15.0.2', '192.168.1.256',
                 '10.0.03.17', '10.20.30', '192.168.9.0', '192.168.9.255', 'localhost']:
        fill(host, 24, 8099)
        click()
        assert page.locator('#scope.bad').inner_text(), host
        assert not page.locator('#visit a').count(), host
    for port in [1023, 65536, 2024.5]:
        fill('192.168.9.45', 24, port)
        assert not page.locator('#project').evaluate('form=>form.checkValidity()')
        click()
        assert page.locator('#scope.bad').inner_text()
        assert not page.locator('#visit a').count()
    fill('192.168.9.45', 24, 8099)
    for width, height in ((320, 700), (390, 844), (844, 390), (820, 1180), (1400, 880)):
        page.set_viewport_size({'width': width, 'height': height})
        assert page.evaluate("""() => {
            const form=document.querySelector('form').getBoundingClientRect();
            return document.documentElement.scrollWidth<=innerWidth+1 &&
                [...document.querySelectorAll('input,select,button')].every(control=>{
                    const rect=control.getBoundingClientRect();
                    return rect.left>=form.left && rect.right<=form.right+1 && rect.height>=44;
                });
        }"""), ('Control bounds or touch size', width, height)
    assert len(downloads) == 4, 'Invalid settings must not start downloads'


def main():
    touch = os.getenv('VEOVEO_TEST_WEBKIT') == '1'
    with TemporaryDirectory() as temp, sync_playwright() as playwright:
        wizard = Path(temp) / 'Synology Setup.html'
        wizard.write_text(release.wizard(), encoding='utf-8')
        browser = playwright.webkit.launch() if touch else playwright.chromium.launch(channel='chrome')
        context = browser.new_context(accept_downloads=True, is_mobile=touch, has_touch=touch,
            timezone_id='America/Puerto_Rico',
            viewport={'width': 390, 'height': 844} if touch else {'width': 1440, 'height': 900})
        # WebKit's offline switch also blocks file: navigation. Deny every
        # network request in both browsers while allowing the local HTML.
        context.route('**/*', lambda route: route.continue_()
                      if route.request.url.startswith(('file:', 'blob:', 'data:')) else route.abort())
        external, errors = [], []
        context.on('request', lambda r: external.append(r.url)
                   if not r.url.startswith(('file:', 'blob:', 'data:')) else None)
        page = context.new_page()
        page.set_default_timeout(5000)
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.on('websocket', lambda ws: external.append(ws.url))
        page.goto(wizard.as_uri())
        check(page, touch)
        assert not external, external
        assert not errors, errors
        context.close()
        browser.close()
        print('PASS · Offline Synology wizard, 4 YAML downloads, 13 invalid cases, 5 viewports ·',
              'WebKit touch' if touch else 'Chrome')


if __name__ == '__main__':
    main()
