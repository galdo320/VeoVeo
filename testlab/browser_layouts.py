"""Offline desktop and touch multiview tests with generated, silent HLS."""
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

WEB = Path(__file__).resolve().parents[1] / 'web'


def main():
    touch = os.getenv('VEOVEO_TEST_WEBKIT') == '1'
    with TemporaryDirectory() as folder, sync_playwright() as pw:
        root = Path(folder)
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                        'testsrc2=size=320x180:rate=10', '-f', 'lavfi', '-i', 'anullsrc=r=44100:cl=mono',
                        '-t', '30', '-c:v', 'libx264', '-preset', 'ultrafast', '-g', '20', '-c:a', 'aac',
                        '-hls_segment_type', 'fmp4', '-hls_time', '2', '-hls_list_size', '0',
                        str(root/'index.m3u8')], check=True)
        browser = pw.webkit.launch() if touch else pw.chromium.launch(channel='chrome')
        page = browser.new_page(viewport={'width': 844, 'height': 390} if touch else {'width': 1360, 'height': 900},
                                is_mobile=touch, has_touch=touch)
        page.set_default_timeout(8500)
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.on('dialog', lambda dialog: dialog.accept())
        cameras = [dict(id=str(i), name='Test camera '+str(i), host='private.invalid', status='online',
                        recording=True, live=dict(main=True, sub=False, snapshot=False),
                        motion=dict(zones=[]), audio=True, audio_codec='aac', width=320, height=180)
                   for i in range(1, 7)]

        def route_requests(route):
            url = urlsplit(route.request.url)
            if url.scheme == 'blob' and url.path.startswith('http://layout.invalid/'):
                return route.continue_()
            assert url.netloc == 'layout.invalid'
            if url.path == '/api/state':
                return route.fulfill(json=dict(now=int(time.time()*1000), version='0.8.0', cameras=cameras,
                    health=dict(ok=True, system={}), storage=dict(available=False),
                    settings=dict(timezone='America/Puerto_Rico', segment_seconds=60)))
            if url.path == '/api/timeline':
                return route.fulfill(json=dict(segments=[], events=[]))
            if url.path == '/api/events':
                return route.fulfill(json=[])
            if url.path.startswith('/live/'):
                return route.fulfill(path=root/Path(url.path).name,
                    content_type='application/vnd.apple.mpegurl' if url.path.endswith('.m3u8') else 'video/mp4')
            return route.fulfill(path=WEB/(url.path.lstrip('/') or 'index.html'))

        def click(selector):
            button = page.locator(selector)
            button.tap() if touch else button.click()

        def drag_touch(first, second, *, cancel=False):
            start = page.locator(f'#layoutSlots [data-cam="{first}"] .layoutGrip')
            end = page.locator(f'#layoutSlots [data-cam="{second}"] span')
            for el in start, end:
                el.scroll_into_view_if_needed()
            assert start.evaluate("el=>getComputedStyle(el).touchAction==='none'")
            assert end.evaluate("el=>getComputedStyle(el).touchAction!=='none'")
            a, b = start.bounding_box(), end.bounding_box()
            assert min(a['width'], a['height']) >= 44
            def send(name, box):
                start.dispatch_event(name, dict(pointerType='touch', pointerId=19, isPrimary=True,
                    clientX=box['x'] + box['width']/2, clientY=box['y'] + box['height']/2,
                    bubbles=True, button=0))
            send('pointerdown', a)
            send('pointermove', b)
            assert page.locator('#layoutSlots .layoutTarget').get_attribute('data-cam') == second
            assert page.locator('.layoutDragTag').inner_text() == 'Test camera ' + first
            if os.getenv('VEOVEO_TEST_LAYOUT_SHOTS') and cancel:
                page.screenshot(path=Path(os.environ['VEOVEO_TEST_LAYOUT_SHOTS']) /
                                f"drag-{page.viewport_size['width']}.png")
            send('pointercancel' if cancel else 'pointerup', b)
            assert not page.locator('.layoutDragTag,.layoutSource,.layoutTarget').count()
            assert not page.locator('#layoutSlots [aria-pressed=true]').count()

        def order(expected):
            # Check actual positions, independently of document order.
            page.wait_for_function("""expected => {
                const tiles=[...document.querySelectorAll('#grid .feed')].map(tile=>{
                    const {top,left}=tile.getBoundingClientRect();
                    return {top,left,id:tile.dataset.cam};
                });
                tiles.sort((a,b)=>a.top-b.top || a.left-b.left);
                const labels=[...document.querySelectorAll('.legends div')].map(el=>el.textContent);
                return tiles.map(t=>t.id).join('')===expected &&
                    labels.join(',')===tiles.map(t=>'Test camera '+t.id).join(',');
            }""", arg=expected)

        page.route('**/*', route_requests)
        page.goto('http://layout.invalid/')
        order('1234')
        page.wait_for_function('players.length===4 && players.every(p=>p.ready && p.video.currentTime>0)')
        click('[data-do="sound:1"]')
        page.wait_for_function("ui.sound==='1' && !players[0].video.muted")
        page.evaluate("""() => {
            window.originalPlayers=[...players];
            window.startedAt=originalPlayers[0].video.currentTime;
        }""")
        click('[data-do="fullscreen"]')
        page.wait_for_function('players.length===6 && players.every(p=>p.ready && p.video.currentTime>0)')
        page.evaluate("window.extraPlayers=players.filter(p=>!originalPlayers.includes(p))")
        assert page.evaluate("originalPlayers.every(p=>players.includes(p)) && !originalPlayers[0].video.muted")
        click('.wallExit')
        order('1234')
        assert page.evaluate('''players.length===4 && originalPlayers.every(p=>players.includes(p)&&!p.dead)
            && extraPlayers.every(p=>p.dead&&!p.video.isConnected) && !originalPlayers[0].video.muted''')
        if touch:
            click('#layoutTools')
            drag_touch('1', '4')
            click('.layoutEditor [data-do="close"]')
        else:
            page.drag_and_drop('[data-do="zoom:1"]', '[data-do="zoom:4"]')
        order('4231')
        page.wait_for_function("""() => originalPlayers.every(p=>players.includes(p)&&!p.dead&&
            p.video.isConnected&&!p.video.paused)&&ui.sound==='1'&&!originalPlayers[0].video.muted&&
            originalPlayers[0].video.currentTime>startedAt+.1""")
        if touch:
            page.set_viewport_size({'width': 390, 'height': 844})
            page.wait_for_selector('#cameraPageSize', state='detached')
            for width, height in [(390, 844), (820, 1180)]:
                page.set_viewport_size({'width': width, 'height': height})
                click('#layoutTools')
                drag_touch('4', '2', cancel=True)
                order('4231')
                drag_touch('4', '2')
                order('2431')
                click('#layoutSlots [data-cam="4"] .layoutGrip')
                click('#layoutSlots [data-cam="2"] span')
                order('4231')
                click('.layoutEditor [data-do="close"]')
            page.set_viewport_size({'width': 390, 'height': 844})
        click('#layoutTools')
        page.fill('#layoutName', 'North <gate>')
        click('#saveLayout .primary')
        assert page.locator('[data-load-layout] span').inner_text() == 'North <gate>'
        assert page.evaluate("!JSON.stringify(localStorage).includes('Test camera') && "
                             "!JSON.stringify(localStorage).includes('private.invalid')")
        click('.layoutEditor [data-do="close"]')
        page.reload()
        order('4231')
        click('[data-camera-page="1"]')
        order('56')
        click('[data-do="layout:focus"]')
        click('#layoutTools')
        page.fill('#layoutName', 'South')
        click('#saveLayout .primary')
        click('[data-load-layout="1"]')
        order('4231')
        click('#layoutTools')
        click('[data-load-layout="0"]')
        order('56')
        assert page.locator('#grid.focus').count() == 1
        click('#layoutTools')
        click('[data-delete-layout="0"]')
        click('#layoutSlots [data-cam="1"]')
        click('#layoutSlots [data-cam="5"]')
        click('.layoutEditor [data-do="close"]')
        order('16')
        # Removed cameras drop out of favorites. New ones are still reachable.
        cameras.pop(3)
        cameras.append({**cameras[0], 'id': '7', 'name': 'Test camera 7'})
        page.reload()
        click('#layoutTools')
        assert page.locator('[data-load-layout]').count() == 1
        click('[data-load-layout="0"]')
        order('2315')
        click('[data-camera-page="1"]')
        order('67')
        for language in ['en', 'es']:
            page.evaluate('language=>changeLanguage(language)', language)
            for width in [320, 375, 390, 768, 1024, 1280]:
                page.set_viewport_size({'width': width, 'height': 850})
                click('#layoutTools')
                assert page.evaluate("""() => document.documentElement.scrollWidth<=innerWidth+1 &&
                    modal.scrollWidth<=modal.clientWidth+1"""), (width, language)
                click('.layoutEditor [data-do="close"]')
        page.select_option('#cameraPageSize', '9')
        order('231567')
        click('#layoutTools')
        click('#resetOrder')
        order('123567')
        page.fill('#layoutName', 'North <gate>')
        click('#saveLayout .primary')
        assert page.locator('[data-load-layout]').count() == 1
        click('.layoutEditor [data-do="close"]')
        page.select_option('#cameraPageSize', '4')
        click('#layoutTools')
        click('[data-load-layout="0"]')
        order('123567')
        assert page.input_value('#cameraPageSize') == '9'
        cameras[:] = cameras[:3]
        page.reload()
        order('123')
        click('#layoutTools')
        for camera in ['1', '3']:
            page.locator(f'#layoutSlots [data-cam="{camera}"]').press('Enter')
        click('.layoutEditor [data-do="close"]')
        order('321')
        assert page.evaluate("""() => {
            const {x,width}=document.querySelector('#grid').getBoundingClientRect();
            const bottom=document.querySelector('#grid [data-cam="1"]').getBoundingClientRect();
            return Math.abs(bottom.x+bottom.width/2-x-width/2)<1;
        }""")
        assert not errors, errors
        print('PASS · Layouts, audio and video continuity, saved views, camera changes and responsive controls ·',
              'WebKit touch' if touch else 'Chrome')
        browser.close()


if __name__ == '__main__':
    main()
