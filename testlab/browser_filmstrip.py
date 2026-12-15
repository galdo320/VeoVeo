"""Authenticated local recorder to browser, including mobile touch dragging."""
from playwright.sync_api import sync_playwright

from testlab.rtsp_smoke import camera_lab


def exercise(browser, lab, mode):
    mobile = mode != 'desktop'
    viewport = {'width': 390, 'height': 844} if mobile else {'width': 1360, 'height': 850}
    page = browser.new_page(viewport=viewport, is_mobile=mobile, has_touch=mobile, timezone_id='Asia/Tokyo')
    page.set_default_timeout(10000)
    errors, requests = [], []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('request', lambda r: requests.append(r.url) if '/api/filmstrip?' in r.url else None)
    page.goto(lab.url)
    unauthenticated = page.request.get(lab.url+'/api/filmstrip?cam=gate&at=1')
    assert unauthenticated.status == 401
    page.fill('#login [name=password]', lab.password)
    page.click('#login .primary')
    page.wait_for_selector('.track[data-cam="gate"] i')
    for _ in range(2):
        page.locator('[data-do="scale:1"]').click()
    page.wait_for_function('ui.span===300000 && tracks.gate.segments.length')
    page.locator('.ruler').scroll_into_view_if_needed()
    # Freeze the lab's five-minute scale at its current right edge. Live
    # polling may otherwise move a four-second test segment under the mouse.
    page.evaluate('async()=>{ui.end=now();await updateTimeline()}')
    page.wait_for_selector('.track[data-cam="gate"] i')
    first, last, y, empty = page.evaluate("""() => {
      const r=document.querySelector('.track').getBoundingClientRect();
      const [a,b]=tracks.gate.segments[0];
      const pos=ms=>Math.round(r.x+r.width*(1-(anchor-ms)/ui.span));
      return [pos(a+(b-a)*.25),pos(a+(b-a)*.75),r.y+r.height/2,r.x+5];
    }""")
    ready = """()=>{const img=document.querySelector('.filmstrip:not([hidden]) img:not([hidden])');
      return img?.naturalWidth===320 && img.naturalHeight===180 &&
        !img.closest('.filmstrip').classList.contains('waiting')}"""
    fits = """()=>{const box=document.querySelector('.filmstrip').getBoundingClientRect();
      return box.left>=0 && box.right<=innerWidth && box.top>=0 && box.bottom<=innerHeight}"""
    if mode == 'touch':
        cdp = page.context.new_cdp_session(page)

        def touch(action, x):
            cdp.send('Input.dispatchTouchEvent', {'type': 'touch'+action,
                     'touchPoints': [] if action == 'End' else [{'x': x, 'y': y}]})

        touch('Start', first)
        page.wait_for_function(ready)
        assert page.evaluate(fits)
        touch('Move', last)
        page.wait_for_function(ready)
        assert page.evaluate('dragging && ui.seek===null')
        touch('End', last)
    else:
        page.mouse.move(empty, y)
        page.wait_for_selector('.filmstrip:not([hidden]) span:visible')
        assert page.inner_text('.filmstrip span') == 'No recording'
        assert not requests
        page.mouse.move(first, y)
        page.wait_for_function(ready)
        assert page.evaluate(fits)
        assert page.inner_text('.filmstrip strong') == 'Gate'
        assert page.evaluate('!dragging && ui.seek===null')
        assert all('cam=gate' in url and 'at=' in url for url in requests)
        page.mouse.down()
        page.mouse.move(last, y, steps=12)
        page.wait_for_function(ready)
        assert page.evaluate('dragging && ui.seek===null')
        assert page.evaluate("document.querySelector('.filmstrip time').textContent===document.querySelector('#needle span').textContent")
        page.mouse.up()
    page.wait_for_function('ui.seek!==null && !dragging && !ui.playing')
    assert page.locator('.filmstrip:visible').count() == 0
    assert 1 <= len(requests) <= 6, requests
    assert not errors, errors
    print(f'PASS · filmstrip {mode}, bounded preview requests ({len(requests)}), paused seek on release', flush=True)
    page.close()


def main():
    with camera_lab() as lab, sync_playwright() as pw:
        chromium = pw.chromium.launch(channel='chrome')
        exercise(chromium, lab, 'desktop')
        exercise(chromium, lab, 'touch')
        chromium.close()
        webkit = pw.webkit.launch()
        exercise(webkit, lab, 'mobile WebKit')
        webkit.close()


if __name__ == '__main__':
    main()
