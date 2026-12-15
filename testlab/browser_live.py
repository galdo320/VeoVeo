"""Exercise the local web UI end to end against the disposable RTSP lab."""
import os
from pathlib import Path
from unittest.mock import patch
from playwright.sync_api import sync_playwright, TimeoutError
from testlab.rtsp_smoke import camera_lab


def main():
    with patch('nvr.discovery.discover', return_value=[]), camera_lab() as lab, sync_playwright() as playwright:
        brave = os.getenv('VEO_TEST_BRAVE')
        browser = playwright.chromium.launch(executable_path=str(Path(brave).resolve(strict=True)),
                                             args=['--mute-audio']) if brave else playwright.chromium.launch(channel='chrome')
        page = browser.new_page(viewport={'width': 1280, 'height': 830})
        errors = []
        page.on('pageerror', lambda exc: errors.append(str(exc)))
        page.on('response', lambda r: print(r.status, r.url, flush=True) if r.status >= 400 else None)
        page.goto(lab.url)
        page.fill('input[name=password]', lab.password)
        page.click('#login .primary')
        page.wait_for_function('document.querySelector(".media video")?.videoWidth === 640', timeout=30000)
        page.wait_for_function('document.querySelector(".media video")?.currentTime > 0.5')
        page.wait_for_selector('.viewQuality:text("Main · 360p")')
        print('PASS · Desktop login + main HLS video', flush=True)
        page.click('[data-do="nav:events"]')
        page.click('[data-do="export"]')
        page.click('#prepareClip')
        page.wait_for_selector('#downloadClip:visible')
        with page.expect_download() as done:
            page.click('#downloadClip')
        assert done.value.suggested_filename.endswith('.mp4')
        with done.value.path().open('rb') as file:
            assert file.read(8)[4:8]==b'ftyp'
        page.click('#modal [data-do=close]')
        print('PASS · MP4 export and download', flush=True)
        page.locator('.eventBody').last.click()
        page.wait_for_function('document.querySelector(".preview video")?.videoWidth === 640')
        page.click('[data-do=hold]')
        page.get_by_text('Protected until', exact=False).wait_for()
        page.click('[data-do=jump]')
        page.wait_for_function('document.querySelector(".media video")?.videoWidth === 640 && document.querySelector(".media video")?.currentTime > 0')
        page.click('[data-do=live]')
        page.wait_for_selector('.rec .red')
        page.click('[data-do="nav:events"]')
        page.select_option('#typeFilter', 'locked')
        page.wait_for_function('document.querySelectorAll(".eventBody").length===1')
        print('PASS · Desktop event MP4 + protection + playback + live', flush=True)
        page.click('[data-do="nav:cameras"]')
        page.click('[data-do="edit:gate"]')
        page.fill('#edit [name=name]', 'Test gate')
        page.click('#edit .primary')
        page.wait_for_selector('.camInfo h2:text-is("Test gate")')
        page.click('[data-do=add]')
        page.click('[data-source=rtsp]')
        page.fill('#newCam [name=name]', 'Patio')
        page.fill('#newCam [name=url_main]', lab.rtsp + '/main')
        page.fill('#newCam [name=url_sub]', lab.rtsp + '/sub')
        page.click('#newCam .primary')
        page.wait_for_selector('.result:text("640 × 360")', timeout=40000)
        page.click('#newCam .primary')
        page.wait_for_selector('.camInfo h2:text-is("Patio")', timeout=40000)
        page.click('[data-do="nav:live"]')
        try:
            # The media clock can start before a decoded frame reaches the display.
            page.wait_for_function("""players.length===2 && players.every(p=>
                p.ready && p.frameAt && !p.error && p.video.isConnected &&
                p.quality==='main' && p.video.videoWidth===640 && p.video.currentTime>0)""", timeout=45000)
        except TimeoutError:
            print('Camera state', [(c['id'], c['live'], c['motion']['worker']) for c in lab.request('/api/state')['cameras']])
            print('Player state', page.evaluate("""() => players.map(p => [
              p.c.id, p.media.parentNode.dataset.quality, p.ready, p.error,
              p.video.videoWidth, p.video.currentTime, p.media.innerText])"""))
            print('Page errors', errors)
            raise
        assert page.locator('.viewQuality:text("Main · 360p")').count() == 2
        # Require moving time and real decoded pixels from the local test card,
        # even when the playlist, player and resolution label all look healthy.
        patio = '[data-cam="patio"]'
        quality = patio+' select.liveQuality'

        def playing(width):
            page.wait_for_function("""expected => {
                const tile = document.querySelector('[data-cam="patio"]');
                const v = tile?.querySelector('video');
                if (!v || v.readyState < 2 || v.paused || (expected && v.videoWidth !== expected)) return false;
                if (!tile.querySelector('.viewQuality').textContent.includes(v.videoHeight+'p')) return false;
                if (!v.dataset.sampleTime) v.dataset.sampleTime = v.currentTime;
                if (v.currentTime < Number(v.dataset.sampleTime)+0.25) return false;
                const canvas = document.createElement('canvas');
                canvas.width = canvas.height = 8;
                const ctx = canvas.getContext('2d');
                ctx.drawImage(v,0,0,8,8);
                return ctx.getImageData(0,0,8,8).data.some((x,i) => i%4 !== 3 && x > 25);
            }""", arg=width, timeout=30000)

        def select(mode, width):
            page.select_option(quality, mode)
            playing(width)
            assert page.input_value(quality) == mode

        assert page.input_value(quality) == 'main'
        playing(640)
        page.evaluate("""window.other = document.querySelector('[data-cam="gate"] video')""")
        select('main', 640)
        select('sub', 320)
        select('auto', 320)
        assert page.evaluate("""window.other===document.querySelector('[data-cam="gate"] video')""")
        # A freeze after loadeddata must still trip the playback watchdog.
        # Simulate only the stalled media clock. The replacement player must
        # decode the actual HLS stream before the next assertion succeeds.
        page.evaluate("""() => {
            window.stalled = document.querySelector('[data-cam="patio"] video');
            const stopped = stalled.currentTime;
            Object.defineProperty(stalled,'currentTime',{get:()=>stopped,set:()=>{}});
            stalled.dispatchEvent(new Event('waiting'));
        }""")
        page.wait_for_function("""!window.stalled.isConnected""", timeout=30000)
        playing(None)
        assert page.evaluate("""window.other===document.querySelector('[data-cam="gate"] video')""")
        # An explicit playback error should also re-open only that tile.
        page.evaluate("""() => {
            window.broken = document.querySelector('[data-cam="patio"] video');
            broken.dispatchEvent(new Event('error'));
        }""")
        page.wait_for_function("""!window.broken.isConnected""", timeout=30000)
        playing(None)
        assert page.evaluate("""window.other===document.querySelector('[data-cam="gate"] video')""")
        page.locator('[data-do="zoom:patio"]').first.click()
        assert page.input_value(quality) == 'auto'
        playing(640)
        select('sub', 320)
        select('main', 640)
        output = Path(os.getenv('VEO_TEST_OUTPUT', Path(__file__).resolve().parents[1]/'outputs'))
        output.mkdir(exist_ok=True)
        page.screenshot(path=output/'VeoVeo-Live-Quality.jpg', quality=93)
        select('auto', 640)
        page.locator('[data-do="zoom:patio"]').first.click()
        playing(320)
        assert page.locator('.feed').count() == 2
        print('PASS · Moving HLS frames, manual and automatic quality, stall and error recovery on one tile', flush=True)
        page.click('[data-do=settings]')
        page.click('[data-do=logout]')
        page.wait_for_selector('#login')
        assert not errors, errors
        print('PASS · browser configuration + logout', flush=True)
        browser.close()


if __name__=='__main__':
    main()
