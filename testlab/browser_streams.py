"""WebKit touch playback and quality switching with an isolated loopback RTSP feed."""
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from playwright.sync_api import sync_playwright, TimeoutError

from testlab.rtsp_smoke import camera_lab


def main():
    full_size = os.getenv('VEOVEO_TEST_FULL_SIZE') == '1'
    main_size, sub_size = ((2688, 1520), (640, 360)) if full_size else ((640, 360), (320, 180))
    with camera_lab(full_size=full_size) as lab, sync_playwright() as pw:
        browser = pw.webkit.launch()
        page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True,
                                has_touch=True, device_scale_factor=2, timezone_id='Asia/Tokyo')
        native_only = os.getenv('VEOVEO_TEST_NATIVE_HLS') == '1'
        if native_only:
            page.route('**/vendor/hls.light.min.js*',
                       lambda route: route.fulfill(body='', content_type='application/javascript'))
        errors = []
        page.on('pageerror', lambda exc: errors.append(str(exc)))
        page.goto(lab.url)
        page.fill('input[name=password]', lab.password)
        page.tap('#login .primary')
        page.wait_for_selector('select.liveQuality')
        if full_size:
            zone, stamp, label = page.evaluate('[recorderZone(),state.now,recorderStamp(state.now)]')
            assert zone == 'America/Puerto_Rico', zone
            assert label == datetime.fromtimestamp(stamp/1000, ZoneInfo(zone)).isoformat(timespec='seconds')[:19]
            print('Tokyo browser · recorder clock', zone, label, flush=True)
        print('WebKit capabilities', page.evaluate("""() => ({
            native:document.createElement('video').canPlayType('application/vnd.apple.mpegurl'),
            library:!!window.Hls&&Hls.isSupported()
        })"""), flush=True)
        output = Path(__file__).resolve().parents[1] / 'outputs'
        output.mkdir(exist_ok=True)

        def playing(mode, size, switch=True):
            if switch:
                page.select_option('select.liveQuality', mode)
            try:
                page.wait_for_function("""expected => {
                    const v=document.querySelector('.media video');
                    if (!v || !v.videoWidth || v.paused || v.readyState<2 || !players[0]?.ready) return false;
                    if (v.videoWidth!==expected[0] || v.videoHeight!==expected[1]) return false;
                    if (!v.dataset.since) v.dataset.since=v.currentTime;
                    return v.currentTime > Number(v.dataset.since)+0.4 &&
                        document.querySelector('.viewQuality').textContent.includes(v.videoHeight+'p');
                }""", arg=size, timeout=35000)
            except TimeoutError:
                print('Playback failure', mode, errors, page.evaluate("""() => players.map(p=>({
                    quality:p.quality,hls:!!p.hls,ready:p.ready,error:p.error,dimensions:[p.video.videoWidth,p.video.videoHeight],
                    time:p.video.currentTime,state:p.video.readyState,reason:p.video.error?.message,notice:p.media.innerText
                }))"""), flush=True)
                raise
            assert page.input_value('select.liveQuality') == mode
            result = page.evaluate("""() => {
                const p=players[0],v=p.video;
                const canvas=document.createElement('canvas');
                canvas.width=canvas.height=16;
                const ctx=canvas.getContext('2d');
                ctx.drawImage(v,0,0,16,16);
                return {
                    engine:p.hls?'Hls.js':'native', delivery:p.delivery, width:v.videoWidth, height:v.videoHeight,
                    illuminated:ctx.getImageData(0,0,16,16).data.some((x,i)=>i%4!==3&&x>25)
                };
            }""")
            print('WebKit ·', mode, result, flush=True)
            assert result['illuminated']
            if native_only:
                assert result['engine'] == 'native'
            assert page.locator('select.liveQuality').evaluate("""el=>{
                const r=el.getBoundingClientRect();
                return document.elementFromPoint(r.left+r.width/2,r.top+r.height/2)===el;
            }""")
            assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')

        playing('main', main_size, switch=False)
        assert page.evaluate("players[0].delivery==='picture'")
        if full_size:
            # Ensure TS advances past multiple playlist rolls without a hidden
            # change of player, resolution or recording state.
            page.evaluate("window.initial=players[0];window.positionAtStart=initial.video.currentTime")
            page.wait_for_function("initial.video.currentTime>positionAtStart+16",timeout=26000)
            assert page.evaluate("players[0]===initial && initial.ready && !initial.error && initial.video.videoHeight===1520")
            assert lab.request('/api/state')['cameras'][0]['recording']
            print('PASS · Continuous 1520p video-only HLS across playlist rolls',flush=True)
        # An existing browser can leave its saved low profile. Maximum persists
        # on reload and always reconnects at full size, even if manual fallback
        # was enabled for other modes.
        playing('sub', sub_size)
        playing('max', main_size)
        page.reload()
        playing('max', main_size, switch=False)
        page.evaluate("""() => {
            state.settings.allow_fallback=true;
            players[0].video.dispatchEvent(new Event('error'));
        }""")
        playing('max', main_size, switch=False)
        page.evaluate("""() => {
            const p=players[0];
            p.video.dispatchEvent(new Event('error'));
            clearTimeout(p.retry);
            window.dispatchEvent(new Event('online'));
            if(!p.dead)throw Error('Network recovery did not restart a failed player');
        }""")
        playing('max', main_size, switch=False)
        print('PASS · Maximum persisted and recovered twice at full resolution',flush=True)
        playing('sub', sub_size)
        playing('auto', main_size)
        # Stall a video that has already decoded its first frames. The actual
        # recovery must detach the old player and decode the alternate feed.
        page.evaluate("""() => {
            window.stuck=document.querySelector('.media video');
            const stamp=stuck.currentTime;
            Object.defineProperty(stuck,'currentTime',{get:()=>stamp,set:()=>{}});
            stuck.dispatchEvent(new Event('waiting'));
        }""")
        page.wait_for_function('!window.stuck.isConnected', timeout=25000)
        playing('auto', sub_size, switch=False)
        # The next poll should not immediately return to the failed stream.
        assert page.evaluate("""() => {
            const p=players[0];
            p.playedAt=performance.now()-50000;
            refreshFeeds();
            return !p.dead && p.quality==='sub';
        }""")
        playing('main', main_size)
        name = 'VeoVeo-Live-Quality-Native.jpg' if native_only else 'VeoVeo-Live-Quality-Phone.jpg'
        if full_size:
            name = 'VeoVeo-Live-1520p.jpg'
        page.screenshot(path=output/name, quality=94, scale='css')
        if full_size:
            page.locator('.media video').dispatch_event('error')
            shortcut=page.locator('.playerAlternative')
            assert shortcut.inner_text()=='Watch 360p'
            assert page.inner_text('.viewQuality')=='Main'
            page.screenshot(path=output/'VeoVeo-Recovery-Phone.jpg',quality=94,scale='css')
            shortcut.tap()
            playing('sub',sub_size,switch=False)
            assert page.input_value('select.liveQuality')=='sub'
            assert lab.request('/api/state')['cameras'][0]['recording']
            print('PASS · Watch 360p from a failed 1520p player',flush=True)
        assert page.evaluate('players.length===1 && players[0].video.isConnected')
        assert not errors, errors
        print('PASS · WebKit touch, live pixels, main/sub, stalled feed recovery', flush=True)
        browser.close()


if __name__ == '__main__':
    main()
