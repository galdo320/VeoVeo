"""Browser-only camera order. Exercise both entry points without a recorder."""
import os
from pathlib import Path
import time
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

WEB = Path(__file__).resolve().parents[1] / 'web'


def check(browser, touch):
    page = browser.new_page(
        viewport={'width': 375, 'height': 812} if touch else {'width': 1440, 'height': 900},
        has_touch=touch, is_mobile=touch)
    page.set_default_timeout(5000)
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    names = {str(i): 'Camera ' + str(i) for i in range(1, 22)}
    names['3'] = 'Kitchen & <Office>'
    names['5'] = 'Access to the north garden and parking area'
    cameras = [dict(id=key, name=name, host='recorder.invalid', status='offline',
                    recording=False, live=dict(main=False, sub=False, snapshot=False),
                    motion=dict(enabled=False, zones=[]), width=2688, height=1520,
                    video_codec='h264', audio=False) for key, name in names.items()]
    new_camera = cameras.pop()
    original = [c['id'] for c in cameras]

    def serve(route):
        url = urlsplit(route.request.url)
        assert url.netloc == 'order.invalid' and route.request.method == 'GET'
        if url.path == '/api/state':
            return route.fulfill(json=dict(now=int(time.time()*1000), version='0.8.9', cameras=cameras,
                health=dict(ok=True, system={}), storage=dict(available=False),
                settings=dict(timezone='America/Puerto_Rico', segment_seconds=60)))
        if url.path == '/api/events':
            return route.fulfill(json=[])
        if url.path == '/api/timeline':
            return route.fulfill(json=dict(segments=[], events=[]))
        return route.fulfill(path=WEB/(url.path.lstrip('/') or 'index.html'))

    def click(selector):
        target = page.locator(selector)
        target.tap() if touch else target.click()

    def edit():
        click('[data-do="reorder"]')
        page.locator('#orderRows').wait_for()
        assert page.evaluate('modal.scrollWidth <= modal.clientWidth')

    def rows():
        return page.locator('#orderRows li').evaluate_all('els=>els.map(el=>el.dataset.cam)')

    def order(expected, start=0):
        visible = expected[start:start+4]
        page.wait_for_function("""ids => {
            const tiles=[...document.querySelectorAll('#grid .feed')].map(tile=>{
                const {top,left}=tile.getBoundingClientRect();
                return {top,left,id:tile.dataset.cam};
            }).sort((a,b)=>a.top-b.top || a.left-b.left);
            return tiles.length===ids.length&&tiles.every((item,i)=>item.id===ids[i]);
        }""", arg=visible)
        page.locator('.legends div').first.wait_for(state='attached')
        assert page.locator('.legends div').all_text_contents() == [names[key] for key in visible]
        assert page.locator('#shortcuts [data-do^="quick:"]').evaluate_all(
            "els=>els.map(el=>el.dataset.do.slice(6))") == expected

    page.route('**/*', serve)
    if touch:
        page.add_init_script("localStorage.setItem('veoveo.lang','es');localStorage.setItem('veoveo.appearance','light')")
    page.goto('http://order.invalid/')
    order(original)
    edit()
    assert rows() == original
    assert page.locator('#orderSave').is_disabled()
    assert page.locator('#orderRows [data-cam="1"] [data-step="-1"]').is_disabled()
    assert page.locator('#orderRows [data-cam="20"] [data-step="1"]').is_disabled()
    assert page.locator('#orderRows [data-cam="3"] span').text_content() == names['3']
    click('#orderRows [data-cam="2"] [data-step="-1"]')
    page.mouse.click(5, 5)
    assert page.locator('#modal').is_visible() and rows()[:2] == ['2', '1']
    click('#orderEditor [data-do="close"]')
    order(original)

    edit()
    first = '#orderRows [data-cam="1"] .layoutGrip'
    third = '#orderRows [data-cam="3"] span'
    if touch:
        grip = page.locator(first)
        a, b = grip.bounding_box(), page.locator(third).bounding_box()
        assert min(a['width'], a['height']) >= 44
        assert grip.evaluate("el=>getComputedStyle(el).touchAction==='none'")
        for end in ('pointercancel', 'pointerup'):
            for event, box in [('pointerdown', a), ('pointermove', b), (end, b)]:
                grip.dispatch_event(event, dict(pointerType='touch', pointerId=12, button=0, isPrimary=True,
                    clientX=box['x'] + box['width']/2, clientY=box['y'] + box['height']/2, bubbles=True))
            assert page.locator('.layoutDragTag,.layoutTarget,.layoutSource').count() == 0
            if end == 'pointercancel':
                assert rows() == original
    else:
        page.drag_and_drop(first, third)
    expected = ['2', '3', '1'] + original[3:]
    assert rows() == expected
    page.evaluate("window.tilesBeforeOrder=Array.from(document.querySelectorAll('#grid .feed'))")
    click('#orderSave')
    order(expected)
    assert page.evaluate('tilesBeforeOrder.every(tile=>tile.isConnected)')
    page.reload()
    order(expected)

    click('#layoutTools')
    page.fill('#layoutName', 'Evening')
    click('#saveLayout button')
    click('.layoutEditor [data-do="close"]')
    click('[data-do="nav:cameras"]')
    page.locator('.cameraItem').first.wait_for()
    assert page.locator('.cameraItem h2').all_text_contents() == [names[key] for key in expected]
    edit()
    page.locator('#orderRows [data-cam="20"] [data-step="-1"]').press('Home')
    assert rows() == ['20'] + expected[:-1]
    click('#orderSave')
    assert page.locator('.cameraItem h2').all_text_contents() == [names[key] for key in ['20'] + expected[:-1]]
    click('[data-do="nav:live"]')
    order(['20'] + expected[:-1])
    # Moving the selected camera off a grid page should leave the page in place.
    click('[data-camera-page="1"]')
    order(['20'] + expected[:-1], start=4)
    edit()
    page.locator('#orderRows [data-cam="4"] [data-step="-1"]').press('ArrowUp')
    click('#orderSave')
    order(['20', '2', '3', '4', '1'] + expected[4:-1], start=4)
    click('#layoutTools')
    click('[data-load-layout="0"]')
    order(expected)

    click('[data-do="layout:single"]')
    active = page.locator('#singleCam').input_value()
    edit()
    page.locator('#orderRows [data-cam="2"] [data-step="1"]').press('End')
    changed = expected[1:] + ['2']
    assert rows() == changed
    click('#orderSave')
    assert page.locator('#singleCam').input_value() == active
    assert page.locator('#singleCam option').all_text_contents() == [names[key] for key in changed]
    edit()
    click('#orderReset')
    assert rows() == original
    # The recorder refreshes its inventory while the editor is open.
    cameras.remove(next(c for c in cameras if c['id'] == '4'))
    cameras.append(new_camera)
    page.evaluate('refresh(true)')
    click('#orderSave')
    updated = [c['id'] for c in cameras]
    assert page.locator('#singleCam option').all_text_contents() == [names[key] for key in updated]
    assert page.evaluate("JSON.parse(localStorage['veoveo.layouts.v1']).current.order") == updated
    assert page.evaluate("!localStorage['veoveo.layouts.v1'].includes('Camera') && "
                         "!localStorage['veoveo.layouts.v1'].includes('recorder.invalid')")
    assert not errors, errors
    page.close()


def main():
    with sync_playwright() as pw:
        browser = (pw.webkit if os.getenv('VEOVEO_TEST_WEBKIT') == '1' else pw.chromium).launch()
        for touch in (False, True):
            check(browser, touch)
        print('PASS camera order on desktop and touch, 20 cameras, draft, drag, keyboard, favorites and inventory')
        browser.close()


if __name__ == '__main__':
    main()
