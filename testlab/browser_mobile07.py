"""Exercise touch navigation and the enlarged camera with the offline demo."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from playwright.sync_api import sync_playwright
from tools import release


def navigation(page):
    for w, h in [(320, 568), (568, 320), (390, 844), (844, 390),
                 (820, 1180), (1180, 820), (1024, 1366), (1366, 1024)]:
        page.set_viewport_size({'width': w, 'height': h})
        for target in ('events', 'cameras', 'storage', 'live'):
            page.locator(f'.mobileNav [data-do="nav:{target}"]').tap()
            page.wait_for_selector(f'.mobileNav [data-do="nav:{target}"][aria-current=page]')
            result = page.evaluate("""() => {
              const nav=document.querySelector('.mobileNav'), buttons=[...nav.querySelectorAll('button')];
              const over=[...document.querySelectorAll('header,nav,nav button,main,.toolbar,.transport,.cameraItem')]
                .filter(el=>el.scrollWidth>el.clientWidth+2).map(el=>el.className||el.nodeName);
              window.scrollTo(0,document.documentElement.scrollHeight);
              const r=nav.getBoundingClientRect();
              const footer=document.querySelector('main').lastElementChild.getBoundingClientRect();
              return {
                anchored:Math.abs(r.bottom-innerHeight)<2 && getComputedStyle(nav).position==='fixed',
                usable:buttons.length===4 && buttons.every(b=>{
                  const rect=b.getBoundingClientRect();
                  return rect.width>=44 && rect.height>=44 && b.getAttribute('aria-label') &&
                    document.elementFromPoint(rect.x+rect.width/2,rect.y+rect.height/2)?.closest('button')===b;
                }),
                clear:footer.bottom<=r.top+1, fits:document.documentElement.scrollWidth<=innerWidth, over
              };
            }""")
            assert all(result[k] for k in ('anchored', 'usable', 'clear', 'fits')) and not result['over'], (w,h,target,result)
    page.evaluate('window.scrollTo(0,0)')


def enlarged_view(page):
    page.set_viewport_size({'width': 390, 'height': 844})
    page.wait_for_function('document.querySelector(".media img")?.naturalWidth>0')
    page.evaluate("""() => {
      window.initialFrame=document.querySelector('.media img');
      window.initialSeek=ui.seek;
    }""")
    action = page.locator('[data-do="enlarge:entrance"]')
    action.tap()
    page.wait_for_selector('.feed.enlarged')
    assert page.locator('header').evaluate('el=>el.inert')
    assert page.locator('#timeline').evaluate('el=>el.inert')
    assert page.locator('.zoomMap').is_hidden()
    assert page.locator('.zoomControls button').evaluate_all('bs=>bs.every(b=>b.clientHeight>=44 && b.clientWidth>=44)')
    # A single tap cannot accidentally zoom. A second tap keeps the
    # selected subject at the same screen position.
    page.touchscreen.tap(260, 430)
    assert page.inner_text('.zoomReadout') == '1×'
    page.touchscreen.tap(260, 430)
    page.wait_for_selector('.zoomMap')
    assert page.inner_text('.zoomReadout') == '2×'
    assert page.evaluate('Math.abs(enlarged.x+65)<1')
    assert page.evaluate("enlarged.canvas.getContext('2d').getImageData(160,90,1,1).data[3]===255")
    page.touchscreen.tap(260, 430)
    page.touchscreen.tap(260, 430)
    assert page.inner_text('.zoomReadout') == '1×'
    # Playwright's touch API supports a single contact. Send a two-finger
    # sequence directly to the surface with pointer capture simulated.
    assert page.locator('.enlarged .feedAction').evaluate("""surface=>{
        const send=(type,pointerId,clientX)=>surface.dispatchEvent(new PointerEvent(type,{
          pointerType:'touch',pointerId,clientX,clientY:420,button:0
        }));
        surface.setPointerCapture=()=>{};
        try{
          send('pointerdown',11,110);
          send('pointerdown',12,190);
          send('pointermove',12,270);
          send('pointerup',11,110);
          send('pointerup',12,270);
          return enlarged.scale===2 && enlarged.x>0;
        }finally{delete surface.setPointerCapture;}
    }""")
    page.locator('[data-do="zoomReset"]').tap()
    page.locator('[data-do="zoomIn"]').tap()
    assert page.inner_text('.zoomReadout') == '1.5×'
    page.locator('[data-do="zoomIn"]').focus()
    for _ in range(14):
        page.keyboard.press('+')
    assert page.inner_text('.zoomReadout') == '8×'
    assert page.locator('[data-do="zoomIn"]').is_disabled()
    assert page.evaluate('document.activeElement===enlarged.readout')
    overview=page.locator('.zoomMap')
    box=overview.bounding_box()
    assert box['height']>=44 and box['width']>=44
    x,y,w,h=[box[key] for key in ('x','y','width','height')]
    page.touchscreen.tap(x+w*.25, y+h*.5)
    assert page.evaluate('enlarged.x>0')
    page.mouse.move(x+w*.25,y+h*.5)
    page.mouse.down()
    page.mouse.move(x+w*.8,y+h*.65,steps=4)
    page.mouse.up()
    assert page.evaluate('enlarged.x<0 && enlarged.y<0')
    overview.focus()
    page.keyboard.press('Enter')
    assert page.evaluate('enlarged.x===0 && enlarged.y===0')
    page.keyboard.press('ArrowRight')
    assert page.evaluate('enlarged.x<0')
    page.mouse.move(180, 400)
    page.mouse.down()
    page.mouse.move(285, 460, steps=4)
    page.mouse.up()
    assert page.evaluate('enlarged.x>0 && enlarged.y>0 && enlarged.scale===8')
    for w,h in [(844,390),(568,320),(1180,820),(390,844)]:
        page.set_viewport_size({'width':w,'height':h})
        page.wait_for_function('w=>enlarged?.tile.clientWidth===w',arg=w)
        assert page.evaluate("""() => {
          const controls=document.querySelector('.zoomControls').getBoundingClientRect();
          const bar=document.querySelector('.enlarged .feedTools').getBoundingClientRect();
          const map=document.querySelector('.zoomMap').getBoundingClientRect();
          const visible=r=>r.top>=0 && r.left>=0 && r.right<=innerWidth && r.bottom<=innerHeight;
          return [controls,bar,map].every(visible) && (controls.bottom<=bar.top||controls.right<=bar.left)
            && map.bottom<controls.top && enlarged.scale===8 && initialFrame.isConnected && ui.seek===initialSeek;
        }"""), (w,h)
    page.locator('[data-do="zoomReset"]').tap()
    assert overview.is_hidden() and page.inner_text('.zoomReadout')=='1×'
    page.locator('[data-do="exitZoom"]').tap()
    assert not page.locator('.zoomMap').count()
    assert page.evaluate('initialFrame.isConnected && !document.querySelector("[data-zoom-inert]") && ui.seek===initialSeek')
    assert page.locator('.feedAction').first.evaluate("b=>getComputedStyle(b).touchAction!=='none'")
    action.tap()
    page.keyboard.press('Escape')
    assert not page.locator('.feed.enlarged').count()
    # At four per page, rotation updates only the pager. The player must
    # survive both the breakpoint and the end of the gesture.
    page.evaluate("""() => {
      state.cameras.push(sampleCam('drive','extra','Lab camera'));
      render();
      window.rotatingFrame=document.querySelector('.media img');
    }""")
    action.tap()
    page.set_viewport_size({'width':844,'height':390})
    page.wait_for_selector('#cameraPageSize')
    assert page.evaluate('enlarged.tile.contains(rotatingFrame) && rotatingFrame.isConnected && !enlarged.deferGrid')
    page.locator('[data-do="exitZoom"]').tap()
    assert page.evaluate('rotatingFrame.isConnected')
    assert page.input_value('#cameraPageSize') == '4'
    # Nine per page on a wide screen really does change capacity. Defer
    # that rebuild until the user exits the enlarged view.
    page.select_option('#cameraPageSize', '9')
    assert page.locator('#grid .feed').count()==5
    page.evaluate("window.rotatingFrame=document.querySelector('.media img')")
    action.tap()
    page.set_viewport_size({'width':390,'height':844})
    page.wait_for_function('enlarged?.deferGrid && !wideGrid.matches')
    assert page.evaluate('enlarged.tile.contains(rotatingFrame) && rotatingFrame.isConnected')
    assert page.locator('#grid .feed').count()==5
    page.locator('[data-do="exitZoom"]').tap()
    assert page.locator('#grid .feed').count()==4
    assert not page.locator('#cameraPageSize').count()
    page.set_viewport_size({'width':844,'height':390})
    page.wait_for_selector('#cameraPageSize')
    assert page.input_value('#cameraPageSize')=='9'
    assert page.locator('#grid .feed').count()==5
    # The centered last tile of a three-camera wall must also fill the screen.
    page.evaluate('state.cameras.length=3; render()')
    page.locator('[data-do="enlarge:patio"]').tap()
    assert page.evaluate('enlarged.tile.clientWidth===innerWidth')
    page.locator('[data-do="exitZoom"]').tap()


def main():
    webkit=os.getenv('VEOVEO_TEST_WEBKIT')=='1'
    with sync_playwright() as pw:
        browser=pw.webkit.launch() if webkit else pw.chromium.launch(channel='chrome')
        page=browser.new_page(viewport={'width':390,'height':844},has_touch=True,is_mobile=True)
        page.set_default_timeout(4000)
        page.context.set_offline(True)
        errors=[]
        page.on('pageerror',lambda e:errors.append(str(e)))
        with TemporaryDirectory() as temp, patch.object(release, 'OUT', Path(temp)):
            release.demo()
            page.set_content((release.OUT/'VeoVeo-Demo.html').read_text(), timeout=15000)
        page.wait_for_selector('.mobileNav')
        navigation(page)
        enlarged_view(page)
        page.evaluate("changeLanguage('es')")
        navigation(page)
        assert not errors, errors
        browser.close()
        print('PASS ·', 'WebKit' if webkit else 'Chrome', 'offline touch navigation EN/ES, double tap, 8×, pan, overview, rotation and focus')


if __name__=='__main__':
    main()
