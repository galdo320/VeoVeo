"""Offline geometry, lifecycle, keyboard and touch coverage for the camera wall."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from tools import release


def main():
    touch = os.getenv('VEOVEO_TEST_WEBKIT') == '1'
    with TemporaryDirectory() as temp, patch.object(release, 'OUT', Path(temp)), sync_playwright() as pw:
        release.demo()
        browser = pw.webkit.launch() if touch else pw.chromium.launch()
        page = browser.new_page(has_touch=touch, is_mobile=touch, viewport=dict(width=1440, height=900))
        page.set_default_timeout(6000)
        page.context.set_offline(True)
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.set_content((release.OUT / 'VeoVeo-Demo.html').read_text())
        wall = page.locator('[data-do="fullscreen"]')
        start = wall.tap if touch else wall.click

        def geometry(n, mode="contain"):
            page.wait_for_function("""n=>{
              const tiles=$$('#grid .feed').map(tile=>tile.getBoundingClientRect());
              const inside=r=>r.left>=0&&r.top>=0&&r.right<=innerWidth+1&&r.bottom<=innerHeight+1&&r.width>0&&r.height>0;
              const separate=(r,s)=>r.right<=s.left||s.right<=r.left||r.bottom<=s.top||s.bottom<=r.top;
              return tiles.length===n && tiles.every((r,i)=>inside(r)&&tiles.slice(i+1).every(s=>separate(r,s)));
            }""", arg=n)
            assert page.evaluate("""() => !$$('#app header,.liveToolbar,#timeline,aside,.feedDock,.feedAction,.overlay,.detection')
                .some(el=>el.getClientRects().length) && $('#grid').inert""")
            assert page.locator('.wallControls').count() == 1
            assert page.evaluate("getComputedStyle($('.media img')).objectFit") == mode, page.evaluate(
                "[innerWidth,innerHeight,$('#grid').clientWidth,$('#grid').clientHeight,wallScale,videoWall.crop,ui.seek,app.className]")
            if mode == 'cover':
                assert page.evaluate("getComputedStyle($('#grid')).gap") == '0px'

        start()
        geometry(4, "cover")
        if not touch:
            page.wait_for_function('document.fullscreenElement===app')
        page.wait_for_function("app.classList.contains('wallIdle')")
        page.wait_for_function("getComputedStyle($('.wallControls')).opacity==='0'")
        if touch:
            page.touchscreen.tap(100, 120)
        else:
            page.mouse.move(75, 90)
        page.wait_for_function("!app.classList.contains('wallIdle')")
        page.click('.wallFit')
        geometry(4)
        if not touch:
            page.evaluate('document.exitFullscreen()')
        else:
            page.tap('.wallExit')
        page.wait_for_function("!videoWall")
        # Emulate browsers that deny the native request.
        page.evaluate("() => { app.requestFullscreen=()=>Promise.reject(new Error('not supported')); }")
        for i, n in enumerate((1, 2, 3, 4, 5, 6, 7, 9, 10, 20, 25, 32)):
            w, h = [(1440, 900), (390, 844), (844, 390), (320, 620), (1024, 768),
                    (1920, 1080)][i % 6]
            page.set_viewport_size(dict(width=w, height=h))
            page.evaluate("""n=>{
              state.cameras=Array.from({length:n},(_,i)=>sampleCam(['entrance','drive','patio','side'][i%4],
                  'test'+i, 'Camera '+(i+1)));
              ui.primary=cams().at(-1).id;
              lang=n%2?'es':'en';
              ui.mode=['grid','focus','single'][n%3];
              ui.hideSide=n%2===0;
              appearance.choose(n%2?'light':'dark');
              render();
              window.beforeWall=$$('#grid .media img');
              window.layoutBefore=JSON.stringify(currentLayout());
            }""", n)
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth+1"), (w, h, n)
            start()
            geometry(n)
            assert page.evaluate("""()=> videoWall.tiles.every((tile,i)=>tile.dataset.cam===layoutCameras()[i].id)
                && beforeWall.every(el=>el.isConnected) && !nativeWall()""")
            if n == 20:
                assert page.locator('[data-wall-hls]').count() == 11
                page.set_viewport_size(dict(width=1920, height=1080))
                geometry(n)
                page.set_viewport_size(dict(width=w, height=h))
                geometry(n)
            if n % 2:
                page.keyboard.press("Escape")
            else:
                page.click('.wallExit')
            assert page.evaluate("""()=>!videoWall&&beforeWall.every(el=>el.isConnected)&&!$('#grid').inert&&
                   !$('.wallExtra')&&layoutBefore===JSON.stringify(currentLayout())"""), n
        page.evaluate("ui.mode='grid';render();goTo(now()-120000,false)")
        start()
        geometry(page.evaluate("visible().length"))
        page.keyboard.press("Escape")
        assert page.evaluate('ui.seek!==null&&!ui.playing')
        assert not errors, errors
        print('Camera wall passed with 1–32 simulated feeds, rotation, playback, native or viewport exit and node reuse.')
        browser.close()


if __name__ == '__main__':
    main()
