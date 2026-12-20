"""Exercise monitor controls against a disposable loopback recorder.

Run python3 -m testlab.browser_monitor. Set VEOVEO_TEST_WEBKIT=1 for touch.
Only the viewer error and alarm sample are injected. Both live feeds, saved
video, browser decoders, preferences and segment holds use the normal paths.
"""
from datetime import datetime
import os
import time
from unittest.mock import patch
from zoneinfo import ZoneInfo

from playwright.sync_api import sync_playwright

HOST_ZONE = 'America/Puerto_Rico'


def main():
    # Establish the simulated NAS timezone before nvr.clock initializes.
    os.environ['TZ'] = HOST_ZONE
    time.tzset()
    from nvr import monitor
    from testlab.rtsp_smoke import camera_lab

    touch = os.getenv('VEOVEO_TEST_WEBKIT') == '1'
    with patch.object(monitor, 'alarms', monitor.AlarmMonitor()), camera_lab() as lab, sync_playwright() as pw:
        browser = pw.webkit.launch() if touch else pw.chromium.launch(channel='chrome')
        page = browser.new_page(viewport={'width': 390, 'height': 844} if touch else {'width': 1360, 'height': 880},
                                is_mobile=touch, has_touch=touch, timezone_id='Asia/Tokyo')
        page.set_default_timeout(12000)
        errors = []
        page.on('pageerror', lambda exc: errors.append(str(exc)))

        def press(selector):
            el = page.locator(selector + ':visible').first
            el.tap() if touch else el.click()

        def act(action):
            press(f'[data-do="{action}"]')

        def enter_time(value):
            # datetime-local normalizes zero seconds away on WebKit.
            stamp=value.isoformat(timespec='seconds' if value.second else 'minutes')
            page.fill('#findRecording [name=stamp]', stamp)

        def live(width):
            page.wait_for_function("""expected => {
              const p=players[0],v=p?.video;
              return p?.base===null && p.ready && p.frameAt && !v.paused && v.readyState>=2 &&
                     v.videoWidth===expected && !p.error;
            }""", arg=width, timeout=30000)

        def preferences(manual):
            act('settings')
            act('preferences')
            zone, fmt = ('UTC', '12') if manual else ('', '24')
            form = page.locator('#preferences')
            assert form.locator('[name=allow_fallback]').is_checked() != manual
            form.locator('[name=time_format]').select_option(fmt)
            form.locator('[name=display_zone]').select_option(zone)
            form.locator('[name=allow_fallback]').set_checked(manual)
            form.locator('[name=alert_storage]').set_checked(not manual)
            form.locator('[name=alert_delay]').fill('5' if manual else '30')
            with page.expect_response('**/api/settings') as saved:
                press('#preferences .primary')
            assert saved.value.ok, saved.value.status
            form.wait_for(state='hidden')
            settings = lab.request('/api/state')['settings']
            assert settings['host_zone'] == HOST_ZONE and settings['display_zone'] == zone
            assert settings['time_format'] == fmt and settings['timezone'] == (zone or HOST_ZONE)
            assert settings['allow_fallback'] == manual and settings['alert_storage'] != manual
            assert settings['alert_delay'] == (5 if manual else 30)
            page.wait_for_function('z => recorderZone()===z', arg=zone or HOST_ZONE)

        def retry(width):
            # Force a single browser media error without interrupting the source.
            page.locator('.media video').dispatch_event('error')
            page.wait_for_selector('.playerNotice:text("Retry")')
            assert 'p' not in page.inner_text('.viewQuality').lower()
            assert page.inner_text('.playerAlternative') == 'Watch 180p'
            live(width)
            assert page.input_value('.liveQuality') == 'main'
            assert lab.request('/api/state')['cameras'][0]['recording']

        page.goto(lab.url)
        page.fill('#login [name=password]', lab.password)
        press('#login .primary')
        page.select_option('select.liveQuality', 'main')
        live(640)
        # Change the UI around a decoded stream and keep the original player.
        assert page.evaluate("state.settings.time_format") == '12'
        page.evaluate("window.initialVideo=players[0].video")
        act('settings')
        press('dialog [data-do="appearance:light"]')
        act('close')
        assert page.evaluate("document.documentElement.dataset.theme==='light' && players[0].video===initialVideo")
        live(640)
        # Simulate suspended frame callbacks without inventing a new frame.
        page.evaluate("""() => {
            const p=window.suspended=players[0];
            p.video.cancelVideoFrameCallback(p.frameToken);
            p.frameAt=performance.now()-30000;
            window.savedStamp=p.frameAt;
            document.dispatchEvent(new Event('visibilitychange'));
        }""")
        page.wait_for_timeout(1600)
        assert page.evaluate('players[0]===suspended && !suspended.error && suspended.frameAt===savedStamp')
        print('PASS · Resume does not count hidden time as a stall or fabricate a displayed frame', flush=True)
        engines = [page.evaluate('players[0].engine')]
        both = page.evaluate("""!!(players[0].video.canPlayType('application/vnd.apple.mpegurl') &&
                                window.Hls && Hls.isSupported())""")
        for _ in range(2):
            retry(640)
            engines.append(page.evaluate('players[0].engine'))
        assert engines[0]==engines[2] and (not both or engines[0]!=engines[1]), engines
        print('PASS · Two errors following successful starts', engines, flush=True)
        page.locator('.media video').dispatch_event('error')
        press('.playerAlternative')
        live(320)
        assert page.input_value('.liveQuality') == 'sub'
        assert lab.request('/api/state')['cameras'][0]['recording']
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        page.select_option('select.liveQuality', 'main')
        live(640)
        print('PASS · Quick switch to lower resolution keeps recording enabled', flush=True)
        assert page.evaluate('recorderZone()') == HOST_ZONE
        act('more:gate')
        act('diagnose:gate')
        page.wait_for_selector('#diagnostics .diagHeader:text("Recording")')
        assert page.input_value('#diagnosticCam') == 'gate'
        values = page.locator('.diagLine').evaluate_all(
            'rows=>Object.fromEntries(rows.map(r=>[r.firstChild.textContent,r.lastChild.textContent]))')
        for key in ('Configured stream', 'Last frame', 'Last write', 'Last complete fragment', 'Last indexed video',
                    'Stream', 'First frame', 'Last displayed frame', 'Reconnects · total', 'Player', 'Last playback error'):
            assert values[key] != '—', (key, values)
        assert 'Media error' in values['Last playback error'], values
        assert 'Playback recovered' in page.inner_text('#diagnostics .advice')
        assert page.evaluate("""()=>{
          const c={...players[0].c,enabled:true,audio:true,audio_codec:'',recording_enabled:true};
          const p={...players[0],quality:'main',ready:true,error:false,frameAt:performance.now()};
          const check=(c,p)=>cameraAdvice(c,p,null,false).map(i=>i.title);
          return check({...c,status:'offline'},null).includes('Connection interrupted')&&
            check({...c,status:'online',recording:false},null).includes('Recording interrupted')&&
            check({...c,status:'online',recording:true},p).includes('No audio track detected')&&
            check({...c,status:'online',recording:true},{...p,error:true}).includes('Viewer stalled');
        }""")
        assert page.locator('#diagnostics').evaluate('el=>el.scrollWidth<=el.clientWidth+1')
        press('#checkRecording')
        page.wait_for_selector('#recordReport .diagLine')
        report = page.locator('#recordReport')
        assert 'Indexed files' in report.inner_text() and 'Gaps between files' in report.inner_text()
        assert report.evaluate('el=>el.scrollWidth<=el.clientWidth+1')
        act('close')
        retry(640)
        preferences(True)
        page.reload()
        live(640)
        assert page.evaluate('recorderZone()') == 'UTC'
        assert page.inner_text('#needle span').endswith((' AM', ' PM'))
        retry(320)
        print('PASS · Diagnostics, saved clock and alert settings, main retry and optional substream fallback', flush=True)

        # Feed the normal alarm sampler a controlled offline transition.
        state = lab.request('/api/state')
        camera = dict(state['cameras'][0], status='offline')
        for stamp in (state['now'] - 5500, state['now']):
            monitor.alarms.sample([camera], state['storage'], state['settings'], stamp)
        page.wait_for_selector('#alarms:has-text("Camera offline")')
        act('alerts')
        press('#modal [data-do="diagnose:gate"]')
        page.wait_for_selector('#diagnostics')
        act('close')
        monitor.alarms.sample(state['cameras'], state['storage'], state['settings'], state['now']+1)
        page.wait_for_selector('#alarms', state='hidden')

        first = lab.request('/api/next?cam=gate&start=1')['start_ms']
        target = (first // 1000 + 2) * 1000
        utc = datetime.fromtimestamp(target/1000, ZoneInfo('UTC'))
        act('findTime')
        enter_time(utc.replace(tzinfo=None))
        assert utc.strftime('%I:%M:%S %p').lstrip('0') in page.inner_text('#findRecording output')
        press('#findRecording .primary')
        page.wait_for_function('t=>ui.seek===t && !ui.playing && players[0]?.ready', arg=target)
        assert page.locator('.media video').evaluate('v=>v.videoWidth===640 && v.paused')
        preferences(False)
        local = datetime.fromtimestamp(target/1000, ZoneInfo(HOST_ZONE))
        assert page.evaluate('ui.seek') == target
        assert page.inner_text('#needle span') == local.strftime('%H:%M:%S')
        assert page.input_value('#playDate') == local.strftime('%Y-%m-%d')
        print('PASS · Offline alert, recovery, UTC 12 h search and same paused instant on NAS 24 h clock', flush=True)

        timeline = f"/api/timeline?cam=gate&start=1&end={state['now']}"
        act('more:gate')
        with page.expect_response('**/api/cameras/gate/hold') as hold:
            act('protectVideo:gate')
        saved = hold.value.json()
        assert saved['start_ms'] == first <= target < saved['end_ms']
        remaining = saved['protected_until_ms'] - lab.request('/api/state')['now']
        assert 60*86400000-10000 < remaining <= 60*86400000
        page.wait_for_selector('.track .manualHold')
        assert lab.request(timeline)['holds'] == [[first, saved['end_ms']]]
        act('more:gate')
        page.wait_for_selector('[data-do="protectVideo:gate"]:has-text("Release segment")')
        page.once('dialog', lambda dialog: dialog.accept())
        act('protectVideo:gate')
        page.wait_for_selector('.track .manualHold', state='detached')
        assert not lab.request(timeline)['holds']
        act('findTime')
        before = datetime.fromtimestamp(first/1000 - 60, ZoneInfo(HOST_ZONE))
        enter_time(before.replace(tzinfo=None))
        with page.expect_response('**/api/next?*') as jumped:
            act('nextVideo')
        assert jumped.value.json()['start_ms'] == first
        page.wait_for_function('t=>ui.playing && players[0]?.base===t && players[0]?.ready', arg=first)
        act('live')
        live(640)
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
        assert not errors, errors
        print('PASS · Segment protection, release, next recording and return to live ·',
              'WebKit touch' if touch else 'Chrome desktop', flush=True)
        browser.close()


if __name__ == '__main__':
    main()
