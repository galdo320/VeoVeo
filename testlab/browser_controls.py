"""Exercise controls with a private HLS/MP4 camera lab. Set VEOVEO_TEST_WEBKIT=1 for touch."""
import os
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import sync_playwright
from testlab.rtsp_smoke import camera_lab


def main():
    touch = os.getenv('VEOVEO_TEST_WEBKIT') == '1'
    with patch('nvr.onboarding.devices', return_value={'ok': True, 'devices': []}), \
            camera_lab() as lab, sync_playwright() as pw:
        browser = pw.webkit.launch() if touch else pw.chromium.launch(channel='chrome')
        viewport = {'width': 390, 'height': 844} if touch else {'width': 1360, 'height': 880}
        page = browser.new_page(viewport=viewport, is_mobile=touch, has_touch=touch, timezone_id='Asia/Tokyo')
        page.set_default_timeout(10000)
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.goto(lab.url)
        page.fill('#login [name=password]', lab.password)
        page.click('#login .primary')

        def act(name):
            button = page.locator(f'[data-do="{name}"]:visible').first
            button.tap() if touch else button.click()

        def playing():
            page.wait_for_function("""() => {
              const v=document.querySelector('.media video');
              if(!v||v.paused||v.videoWidth!==640||v.readyState<2)return false;
              if(!v.dataset.sampleTime)v.dataset.sampleTime=v.currentTime;
              return v.currentTime>Number(v.dataset.sampleTime)+.25;
            }""", timeout=25000)

        def snapshot():
            with page.expect_download() as done:
                act('snapshot:gate')
            image = done.value
            assert image.suggested_filename.endswith('.jpg')
            assert image.path().read_bytes()[:3] == b'\xff\xd8\xff'

        def enlarge(playback):
            # Opening and closing the viewer must preserve the decoder and playhead.
            page.evaluate("""() => {
              window.subject=document.querySelector('.media video');
              window.originalTime=subject.currentTime;
              const r=document.querySelector('.feed').getBoundingClientRect();
              window.originalArea=r.width*r.height;
            }""")
            act('enlarge:gate')
            page.wait_for_selector('.feed.enlarged')
            rate = page.locator('.zoomControls .reviewSpeed')
            if playback:
                assert rate.evaluate('s=>s.offsetWidth>0 && Array.from(s.options,x=>Number(x.value)).join(",")==="0.5,1,1.5,2,2.5,3,4,8,16"')
                rate.select_option('3')
                assert page.evaluate('subject.paused && subject.playbackRate*(subject.reviewScale||1)===3 && ui.speed===3')
                rate.select_option('1')
            else:
                assert rate.count() == 0
            page.wait_for_function("""() => {
              const r=document.querySelector('.feed').getBoundingClientRect();
              return r.width*r.height>originalArea*1.2;
            }""")
            width = page.locator('.media video').bounding_box()['width']
            act('zoomIn')
            page.wait_for_function('w=>subject.getBoundingClientRect().width>w*1.05', arg=width)
            act('zoomOut')
            page.wait_for_function('w=>Math.abs(subject.getBoundingClientRect().width-w)<2', arg=width)
            act('zoomIn')
            act('zoomIn')
            page.wait_for_function('w=>subject.getBoundingClientRect().width>w*1.1', arg=width)
            x, y = viewport['width']//2, viewport['height']//2
            before = page.locator('.media video').bounding_box()['x']
            page.mouse.move(x, y)
            page.mouse.down()
            page.mouse.move(x+45, y, steps=5)
            page.mouse.up()
            page.wait_for_function('x=>subject.getBoundingClientRect().left>x+15', arg=before)
            if not playback:
                output = Path(__file__).resolve().parents[1] / 'outputs'
                output.mkdir(exist_ok=True)
                name = 'VeoVeo-Enlarged-Phone.jpg' if touch else 'VeoVeo-Enlarged.jpg'
                page.screenshot(path=output/name, quality=92, scale='css')
            act('zoomReset')
            page.wait_for_function('w=>Math.abs(subject.getBoundingClientRect().width-w)<2', arg=width)
            act('exitZoom')
            page.wait_for_selector('.feed.enlarged', state='detached')
            act('enlarge:gate')
            act('enlarge:gate')
            page.wait_for_selector('.feed.enlarged', state='detached')
            act('enlarge:gate')
            page.wait_for_selector('.feed.enlarged')
            page.keyboard.press('Escape')
            page.wait_for_selector('.feed.enlarged', state='detached')
            assert page.evaluate("subject===document.querySelector('.media video') && subject.isConnected")
            if playback:
                assert page.evaluate('subject.paused && Math.abs(subject.currentTime-originalTime)<.1')
            else:
                page.wait_for_function('!subject.paused && subject.currentTime>originalTime+.15')

        def check_view_changes(paused=False):
            # A layout-only action must keep the decoder and its source, including
            # the exact frame the operator paused on while reviewing a recording.
            page.evaluate("""() => {
              const video=document.querySelector('.media video');
              window.viewMedia={video,src:video.currentSrc,stream:video.srcObject,
                                time:video.currentTime,seek:ui.seek,muted:video.muted};
            }""")

            def check(action):
                assert page.evaluate("""paused => {
                  const {video,src,stream,time,seek,muted}=viewMedia;
                  return video.isConnected && video===document.querySelector('.media video') &&
                    video.currentSrc===src && video.srcObject===stream && video.muted===muted &&
                    video.paused===paused && ui.seek===seek &&
                    (!paused || Math.abs(video.currentTime-time)<.1);
                }""", paused), action

            if not touch:
                act('hideSide')
                assert not page.locator('aside').is_visible()
                check('hide activity')
            act('wall')
            assert not page.locator('header').is_visible()
            check('expand')
            act('wall')
            assert page.locator('header').is_visible()
            check('restore')
            if not touch:
                assert not page.locator('aside').is_visible()
                act('hideSide')
                assert page.locator('aside').is_visible()
                check('show activity')
            act('wall')
            act('enlarge:gate')
            page.wait_for_selector('.feed.enlarged')
            page.keyboard.press('Escape')
            assert not page.locator('.feed.enlarged').count()
            assert not page.locator('header').is_visible()
            check('Escape from zoom')
            page.keyboard.press('Escape')
            assert page.locator('header').is_visible()
            check('Escape from expanded view')
            if not paused:
                act('settings')
                for theme in ('light', 'dark'):
                    button = page.locator(f'#appSettings [data-do="appearance:{theme}"]')
                    button.tap() if touch else button.click()
                    assert page.locator('html').get_attribute('data-theme') == theme
                    check(theme)
                act('close')
                page.wait_for_function('viewMedia.video.currentTime>viewMedia.time+.25')
                check('continued playback')

        playing()
        enlarge(False)
        check_view_changes()
        snapshot()
        act('sound:gate')
        assert 'audio' in page.locator('#toast:visible').inner_text().lower()
        assert page.locator('.media video').evaluate('v=>v.muted')
        print('PASS · Live enlarge, geometry, zoom, reset, Escape, preserved HLS, JPEG and audio notice', flush=True)

        for layout in ('single', 'focus', 'grid'):
            act('layout:'+layout)
            assert page.locator(f'[data-do="layout:{layout}"]').evaluate("b=>b.classList.contains('picked')")
            assert page.locator('.feed').count() == 1
        act('add')
        page.wait_for_selector('#setup .setupEmpty')
        act('close')
        act('settings')
        page.wait_for_selector('#modal .recorderClock')
        page.select_option('#lang', 'es')
        assert page.inner_text('#modalTitle') == 'Ajustes'
        page.select_option('#lang', 'en')
        act('logs')
        page.wait_for_selector('#modal .log')
        act('close')
        act('filter')
        act('feed:gate')
        page.wait_for_selector('[data-do=clearSide]')
        act('clearSide')
        page.wait_for_selector('[data-do=clearSide]', state='detached')
        act('more:gate')
        act('edit:gate')
        assert page.input_value('#edit [name=name]') == 'Gate'
        act('close')
        act('more:gate')
        act('history:gate')
        page.wait_for_selector('#camFilter')
        assert page.input_value('#camFilter') == 'gate'
        print('PASS · Layouts, wall, settings, logs, language, activity filter, camera menu and history', flush=True)

        # Play the oldest motion event so its recording has had time to finish.
        page.locator('.eventBody').last.click()
        page.wait_for_function("document.querySelector('.preview video')?.videoWidth===640")
        event_speed = page.locator('#eventSpeed')
        assert event_speed.evaluate('s=>[...s.options].map(o=>Number(o.value))') == [.5, 1, 1.5, 2, 2.5, 3, 4, 8, 16]
        mark = page.eval_on_selector('.preview video', 'v=>{v.pause();return v.currentTime}')
        event_speed.select_option('1.5')
        assert page.eval_on_selector('.preview video', 'v=>v.paused && v.playbackRate===1.5')
        assert abs(page.eval_on_selector('.preview video', 'v=>v.currentTime')-mark) < .1
        act('hold')
        page.get_by_text('Protected until', exact=False).wait_for()
        act('close')
        page.select_option('#typeFilter', 'locked')
        page.wait_for_function("document.querySelectorAll('.eventBody').length===1")
        page.locator('.eventBody').click()
        # Leave room for playback, a 10 s forward seek and one closed segment.
        # Jumping beyond the live edge correctly returns to live (ui.seek=null).
        page.wait_for_function('now()-openedEvent.start_ms>=18000', timeout=22000)
        event_speed.select_option('0.5')
        act('jump')
        playing()
        assert page.evaluate("ui.speed===.5 && document.querySelector('.media video').playbackRate*(document.querySelector('.media video').reviewScale||1)===.5")
        act('play')
        page.wait_for_function("!ui.playing && document.querySelector('.media video').paused")
        enlarge(True)
        check_view_changes(paused=True)
        snapshot()
        print('PASS · Protected event, paused MP4 zoom, preserved frame and playback JPEG', flush=True)

        for rate in ['1.5', '2.5', '3', '4', '2']:
            act('speed')
            act('rate:'+rate)
            assert page.evaluate('r=>subject.paused && subject.playbackRate*(subject.reviewScale||1)===r && ui.speed===r',float(rate))
            assert page.eval_on_selector('.speed', 's=>s.title===s.ariaLabel && s.title.endsWith(s.innerText.trim())')
        assert '2×' in page.inner_text('.speed')
        initial=page.evaluate('ui.seek')
        act('play')
        page.wait_for_function("""origin=>{
          if(!ui.playing||ui.speed!==2||ui.seek<=origin+250)return false;
          if(!sampleGrid())return subject.playbackRate*(subject.reviewScale||1)===2 &&
                                  subject.currentTime>originalTime+.25;
          return players.length>=2&&players.every(p=>p.ready&&!p.error&&!p.scanHidden&&
            p.scannedAt===ui.seek&&p.scanCanvas?.isConnected&&p.scanCanvas.width>0&&
            getComputedStyle(p.scanCanvas).visibility==='visible'&&p.video.paused);
        }""",arg=initial)
        act('play')
        assert page.evaluate('subject.paused')
        act('speed')
        act('rate:1')
        initial = page.evaluate('ui.seek')
        act('skip:10')
        assert abs(page.evaluate('ui.seek')-initial-10000) < 1
        act('skip:-10')
        assert abs(page.evaluate('ui.seek')-initial) < 1
        page.wait_for_function("document.querySelector('.media video')?.videoWidth===640")
        act('scale:1')
        assert page.evaluate('ui.span===15*60000')
        act('scale:-1')
        assert page.evaluate('ui.span===hour')
        act('hour:-1')
        assert abs(page.evaluate('ui.seek')-initial+3600000) < 1
        act('hour:1')
        assert abs(page.evaluate('ui.seek')-initial) < 1
        previous_day = page.evaluate('dateOf(ui.seek-day)')
        page.fill('#playDate', previous_day)
        assert page.evaluate('dateOf(ui.seek)') == previous_day
        page.wait_for_selector('.videoMessage')
        act('live')
        playing()
        assert page.evaluate('ui.seek===null')
        page.locator('.ruler').click(position={'x': 25, 'y': 10})
        assert page.evaluate('ui.seek!==null && !ui.playing')
        before = page.evaluate('ui.seek')
        page.locator('.ruler').press('ArrowRight')
        assert page.evaluate('ui.seek') == before+10000
        act('live')
        playing()
        assert not errors, errors
        print('PASS · Speed, play/pause, skip ±10 s, scale, intervals, date, ruler and return to live', flush=True)
        browser.close()


if __name__ == '__main__':
    main()
