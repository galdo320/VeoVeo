"""Exercise real Live view styles and an HLS player using intercepted browser requests."""
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

WEB = Path(__file__).resolve().parents[1] / 'web'
ORIGIN = 'http://theme.invalid/'


def fixture(folder):
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                    'testsrc2=size=320x180:rate=10', '-f', 'lavfi', '-i', 'anullsrc=r=44100:cl=mono',
                    '-t', '45', '-c:v', 'libx264', '-preset', 'ultrafast', '-g', '20', '-c:a', 'aac',
                    '-hls_segment_type', 'fmp4', '-hls_time', '2', '-hls_list_size', '0',
                    str(folder/'index.m3u8')], check=True)
    camera = dict(id='gate', name='Gate', status='online', recording=True, audio=True, audio_codec='aac',
                  live=dict(main=True, sub=False, snapshot=False), motion=dict(zones=[]), width=320, height=180)

    settings = dict(segment_seconds=60, home_name='')

    def respond(route):
        url = urlsplit(route.request.url)
        if url.scheme == 'blob' and url.path.startswith(ORIGIN):
            return route.continue_()
        assert url.netloc == 'theme.invalid', url.netloc
        if url.path == '/api/state':
            return route.fulfill(json=dict(now=int(time.time()*1000), version='0.8.9', cameras=[camera],
                health=dict(ok=True, system={}), storage=dict(available=False), settings=settings))
        if url.path == '/api/settings':
            assert route.request.method == 'PATCH'
            patch = route.request.post_data_json
            assert set(patch) == {'home_name'}
            settings.update(patch)
            return route.fulfill(json=settings)
        if url.path == '/api/timeline':
            return route.fulfill(json=dict(segments=[], events=[]))
        if url.path == '/api/events':
            return route.fulfill(json=[])
        if url.path == '/api/me':
            return route.fulfill(json=dict(admin=False))
        if url.path.startswith('/live/'):
            return route.fulfill(path=folder/Path(url.path).name,
                                 content_type='application/vnd.apple.mpegurl' if url.path.endswith('.m3u8') else 'video/mp4')
        return route.fulfill(path=WEB/(url.path.lstrip('/') or 'index.html'))

    return respond


def check(page, theme, mode=None):
    """Check rendered surfaces instead of trusting the selected button or HTML attribute."""
    page.wait_for_selector(f'html[data-theme="{theme}"]')
    page.wait_for_function("document.querySelector('.brand img')?.naturalWidth > 0")
    result = page.evaluate("""async () => {
        // WebKit can retain an interrupted transition in a closed dialog.
        // Always inspect the actual final colors, even if it never resolves.
        const transitions=document.getAnimations().filter(a => a instanceof CSSTransition && a.playState==='running');
        await Promise.race([Promise.all(transitions.map(a => a.finished.catch(()=>{}))),
            new Promise(resolve => setTimeout(resolve, 800))]);
        const ctx=document.createElement('canvas').getContext('2d');
        const light=(...colors)=>{
            ctx.clearRect(0,0,1,1);
            for (const color of colors) {
                ctx.fillStyle=color;
                ctx.fillRect(0,0,1,1);
            }
            const [r,g,b,a]=ctx.getImageData(0,0,1,1).data;
            return a ? (.2126*r+.7152*g+.0722*b)>128 : null;
        };
        const surfaces=['html','header','#timeline','#activity','#health','.liveToolbar .fullScreen'];
        if (document.querySelector('.range button:hover')) surfaces.push('.range button:hover');
        if (document.querySelector('dialog[open]')) surfaces.push('dialog','#appSettings #lang');
        return {
            scheme:getComputedStyle(document.documentElement).colorScheme,
            declared:document.querySelector('meta[name="color-scheme"]').content,
            chrome:light(document.querySelector('meta[name="theme-color"]').content),
            selected:Array.from(document.querySelectorAll('.themePicker [aria-pressed=true]'),b=>b.dataset.do),
            colors:surfaces.map(s=>{
                const el=document.querySelector(s), backgrounds=[];
                for(let p=el;p;p=p.parentElement) backgrounds.unshift(getComputedStyle(p).backgroundColor);
                return [s,light(...backgrounds),light(getComputedStyle(el).color)];
            })
        };
    }""")
    assert result['declared'] == result['scheme'] == theme, result
    assert result['chrome'] == (theme == 'light'), result
    for selector, background, text in result['colors']:
        assert background == (theme == 'light') and text != background, (selector, theme, result)
    pick = 'appearance:' + (mode or theme)
    assert result['selected'] and all(value == pick for value in result['selected']), result
    return page.locator('.brand img').first.get_attribute('src')


def main():
    webkit = os.getenv('VEOVEO_TEST_WEBKIT') == '1'
    with TemporaryDirectory() as temp, sync_playwright() as pw:
        browser = pw.webkit.launch() if webkit else pw.chromium.launch(
            channel='chrome' if os.getenv('VEO_TEST_SYSTEM_CHROME') == '1' else None, args=['--mute-audio'])
        respond = fixture(Path(temp))
        for touch in (False, True):
            context = browser.new_context(viewport=dict(width=390, height=844) if touch else dict(width=1440, height=900),
                                          is_mobile=touch, has_touch=touch, color_scheme='light')
            context.route('**/*', respond)
            errors = []
            context.on('weberror', lambda error: errors.append(str(error.error)))
            context.set_default_timeout(8000)
            page = context.new_page()
            page.goto(ORIGIN)
            page.wait_for_function('players.length===1 && players[0].ready && players[0].video.currentTime>0')

            def press(action, area=''):
                control = page.locator(f'{area} [data-do="{action}"]:visible').first
                control.tap() if touch else control.click()

            def choose(mode):
                menu = page.is_visible('header [data-do="themes"]')
                if menu:
                    press('themes', 'header')
                press('appearance:'+mode, '#menu' if menu else 'header')

            press('sound:gate')
            page.wait_for_function("ui.sound==='gate' && !players[0].video.muted")
            page.evaluate("window.original=players[0]; window.started=original.video.currentTime")
            name = 'Hill & <West> "Oak" 🏡'
            assert page.inner_text('.homeTitle').strip() == 'My home'
            assert page.locator('#shortcuts [data-do="quick:gate"] .dot.red').count() == 1
            assert page.evaluate("""() => {
                const cam={status:'online', recording_enabled:true, recording:false};
                return cameraStatusDot(cam)===dot('attention')
                    && liveBadge(cam).includes(dot('attention'))
                    && cameraStatusDot({...cam,recording:true})===dot('red')
                    && cameraStatusDot({...cam,recording_enabled:false})===dot('green')
                    && cameraStatusDot({...cam,enabled:false})===dot('off');
            }""")
            press('renameHome', '.homeTitle')
            field = page.locator('#renameHome input')
            field.fill('  '+name+'  ')
            page.locator('#renameHome [type=submit]').click()
            page.wait_for_function("name => document.querySelector('.homeTitle span').textContent===name", arg=name)
            assert not page.locator('.homeTitle west').count()
            assert page.title() == 'VeoVeo · '+name
            assert page.evaluate(r"""() => {
                const label=document.querySelector('.liveToolbar .status');
                const dot=label.querySelector('.dot.red');
                const red=value=>{
                    const [r,g,b]=value.match(/\d+/g).map(Number);
                    return r>g+60 && r>b+60;
                };
                return red(getComputedStyle(label).color) && red(getComputedStyle(dot).backgroundColor)
                    && document.documentElement.scrollWidth<=innerWidth;
            }""")
            dark_logo = check(page, 'dark')
            if not touch and page.is_visible('header [data-do="sidebar"][aria-expanded=false]'):
                press('sidebar', 'header')
            choose('light')
            assert check(page, 'light') != dark_logo
            if not touch:
                page.locator('.range button:enabled').first.hover()
                check(page, 'light')
            page.emulate_media(color_scheme='dark')
            check(page, 'light')
            for span, label in ((900000, '15m'), (3600000, '1h')):
                press('timeRange')
                press('setRange:'+str(span), '#menu')
                assert page.inner_text('.timeRange') == label
            press('timelineExport')
            assert page.is_visible('#exportClip') and page.input_value('#exportCam') == 'gate'
            press('close', '#modal')
            press('settings', 'header')
            # Model an external palette override without changing browser preferences.
            override = page.add_style_tag(content='body { background-color:rgb(21,25,30) !important }')
            page.evaluate('appearance.checkContrast()')
            assert page.is_visible('.themeNotice')
            assert page.locator('.brand img').first.get_attribute('src') == dark_logo
            assert page.locator('html').get_attribute('data-theme') == 'light'
            override.evaluate('s=>s.remove()')
            page.evaluate('appearance.checkContrast()')
            assert page.is_hidden('.themeNotice')
            press('appearance:system', '#appSettings')
            assert check(page, 'dark', 'system') == dark_logo
            page.emulate_media(color_scheme='light')
            check(page, 'light', 'system')
            press('appearance:dark', '#appSettings')
            check(page, 'dark')
            press('close', '#modal')
            page.wait_for_function("""players[0]===original && !original.dead && original.video.isConnected &&
                original.video.currentTime>started && !original.video.paused && !original.video.muted""")
            choose('light')
            page.reload()
            check(page, 'light')
            assert page.inner_text('.homeTitle').strip() == name
            press('settings', 'header')
            press('renameHome', '#appSettings')
            assert field.input_value() == name
            field.fill('')
            page.locator('#renameHome [type=submit]').click()
            page.wait_for_function("document.querySelector('.homeTitle span').textContent==='My home'")
            page.evaluate("state.viewer=true; refreshHomeTitle()")
            assert not page.locator('.homeTitle button').count()
            page.evaluate("state.viewer=false; refreshHomeTitle()")
            if touch:
                # A choice on a second tab must not leave a stale checkmark in the first tab.
                press('themes', 'header')
                assert page.locator('#menu [aria-pressed=true]').get_attribute('data-do') == 'appearance:light'
                other = context.new_page()
                other.goto(ORIGIN+'?demo')
                other.tap('header [data-do="themes"]')
                other.tap('#menu [data-do="appearance:dark"]')
                check(page, 'dark')
                if page.is_visible('#menu'):
                    assert page.locator('#menu .selected[aria-pressed=true]').get_attribute('data-do') == 'appearance:dark'
                    assert page.locator('#menu .selected svg + svg').count() == 1
                    assert page.locator('#menu svg + svg').count() == 1
            assert not errors, errors
            print('PASS', browser.browser_type.name, 'phone' if touch else 'desktop',
                  '· Live view, home name, recording color, Settings, playback, audio and reload', flush=True)
            context.close()
        browser.close()


if __name__ == '__main__':
    main()
