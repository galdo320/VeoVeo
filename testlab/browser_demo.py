"""Check the standalone artifact with browser networking offline."""
from pathlib import Path
from playwright.sync_api import sync_playwright

out = Path(__file__).resolve().parents[1]/'outputs'


def main():
    with sync_playwright() as playwright:
        browser=playwright.chromium.launch()
        page=browser.new_page(viewport={'width':1440,'height':900})
        errors=[]
        requests=[]
        page.set_default_timeout(3500)
        page.on('pageerror',lambda exc:errors.append(str(exc)))
        page.on('request',lambda r:requests.append(r.url) if r.url.startswith('http') else None)
        page.context.set_offline(True)
        demo=out/'VeoVeo-Demo.html'
        if not demo.exists():
            demo=out/'VeoVeo-Demo.html'
        page.goto(demo.as_uri())
        page.on('dialog',lambda d:d.accept())
        def click(action):
            page.locator(f'[data-do="{action}"]').first.click()
        def shot(name):
            page.wait_for_timeout(220)
            page.screenshot(path=out/(name+'.jpg'),quality=95)
        assert page.locator('.feed').count()==4
        assert page.locator('html').get_attribute('lang')=='en'
        assert page.title().startswith('VeoVeo · ') and page.locator('.brand').inner_text()=='VeoVeo'
        assert page.evaluate("Array.from(document.querySelectorAll('.media img')).every(i=>i.naturalWidth>1000)")
        shot('VeoVeo')
        click('language')
        click('lang:es')
        assert page.locator('html').get_attribute('lang')=='es'
        assert page.title().startswith('VeoVeo · ') and page.locator('.brand').inner_text()=='VeoVeo'
        click('layout:focus')
        click('zoom:patio')
        assert page.locator('.feed').first.get_attribute('data-cam')=='patio'
        click('layout:single')
        assert page.locator('.feed').count()==1
        click('layout:grid')
        click('event:1')
        click('hold')
        assert 'Protegido hasta' in page.locator('dialog').inner_text()
        click('jump')
        page.wait_for_selector('#grid.focus')
        assert page.locator('h1').inner_text()=='Reproducción'
        click('play')
        click('live')
        click('scale:1')
        assert '15m' in page.locator('.range').inner_text()
        page.locator('.ruler').click(position={'x':110,'y':30})
        assert page.locator('h1').inner_text()=='Reproducción'
        click('live')
        click('nav:events')
        page.select_option('#typeFilter','locked')
        assert page.locator('.eventBody').count()==2
        click('nav:cameras')
        click('edit:drive')
        area=page.locator('.zoneEditor')
        area.scroll_into_view_if_needed()
        box=area.bounding_box()
        page.mouse.move(box['x']+12,box['y']+12)
        page.mouse.down()
        page.mouse.move(box['x']+74,box['y']+90,steps=4)
        page.mouse.up()
        assert page.locator('#rects .zone').count()==1
        page.locator('#edit .primary').click()
        click('edit:drive')
        assert page.locator('#rects .zone').count()==1
        click('close')
        click('add')
        page.fill('#newCam [name=name]','Sala')
        page.locator('#newCam .primary').click()
        assert page.locator('.cameraItem').count()==5
        click('nav:live')
        assert page.locator('.feed').count()==4
        next_page=page.locator('[data-camera-page="1"]')
        prev_page=page.locator('[data-camera-page="-1"]')
        assert prev_page.is_disabled()
        next_page.click()
        assert page.locator('.feedName').all_inner_texts()==['Sala']
        assert page.locator('.legends div').all_inner_texts()==['Sala']
        assert next_page.is_disabled()
        prev_page.click()
        # Verify that larger installations keep timeline lanes in sync and that
        # switching between layouts retains the current camera.
        page.evaluate("""() => {
            for(let i=6;i<=13;i++)state.cameras.push(sampleCam('patio','demo-'+i,'Camera '+i));
            render();
        }""")
        page.select_option('#cameraPageSize','9')
        assert page.locator('.feed').count()==9
        assert page.locator('.track').count()==9
        next_page.click()
        assert page.locator('.feedName').all_inner_texts()==['Camera '+str(i) for i in range(10,14)]
        click('zoom:demo-12')
        assert page.locator('.feedName').inner_text()=='Camera 12'
        click('layout:focus')
        assert page.locator('.feedName').first.inner_text()=='Camera 12'
        assert page.locator('.feed').count()==4
        click('layout:grid')
        assert page.locator('.legends div').all_inner_texts()==page.locator('.feedName').all_inner_texts()
        page.set_viewport_size({'width':390,'height':844})
        page.wait_for_selector('#cameraPageSize',state='detached')
        assert page.locator('.feedName').all_inner_texts()==['Camera '+str(i) for i in range(9,13)]
        next_page.click()
        assert page.locator('.feedName').inner_text()=='Camera 13'
        page.set_viewport_size({'width':1440,'height':900})
        page.wait_for_selector('#cameraPageSize')
        page.select_option('#cameraPageSize','4')
        for _ in range(3):prev_page.click()
        click('more:drive')
        click('simulate:drive')
        assert page.locator('.alert').count()==1
        click('nav:storage')
        page.select_option('[name=retention_mode]','days')
        page.fill('[name=retention_days]','7')
        page.locator('#retention .primary').click()
        page.reload()
        assert page.locator('html').get_attribute('lang')=='es'
        for w,h in [(1440,900),(1280,720),(1024,768),(820,1180),(390,844),(360,780),(320,720)]:
            page.set_viewport_size({'width':w,'height':h})
            click('nav:live')
            if w==390:
                click('language')
                click('lang:en')
                shot('VeoVeo-Mobile')
                click('language')
                click('lang:es')
            for view in ['grid','focus','single']:
                click('layout:'+view)
                width=page.evaluate("document.documentElement.scrollWidth")
                assert width<=w,(w,view,width)
            click('layout:grid')
            for screen in ['events','cameras','storage']:
                click('nav:'+screen)
                width=page.evaluate("document.documentElement.scrollWidth")
                assert width<=w,(w,screen,width)
        assert not requests,requests
        assert not errors,errors
        print('PASS · standalone offline, English/Spanish, 3 layouts, simulated playback, protection, filters, zones, 13 cameras, 4/9 paging, alert, storage, 7 dimensions')
        browser.close()

if __name__=='__main__':
    main()
