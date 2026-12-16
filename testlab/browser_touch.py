"""Touch layout acceptance tests using WebKit and the portable, offline demo."""
from pathlib import Path
from playwright.sync_api import sync_playwright

OUT = Path(__file__).resolve().parents[1]/'outputs'


def main():
    demo = OUT/'VeoVeo-Demo.html'
    if not demo.exists():
        from tools import release
        release.demo()
    with sync_playwright() as pw:
        engine = pw.webkit.launch()
        for width,height in [(375,667),(390,844),(430,932),(820,1180),(1024,1366)]:
            page = engine.new_page(viewport={'width':width,'height':height},
                                   has_touch=True, is_mobile=True, device_scale_factor=2)
            page.set_default_timeout(4000)
            page.context.set_offline(True)
            errors=[]
            page.on('pageerror',lambda err:errors.append(str(err)))
            page.set_content(demo.read_text(),timeout=15000)
            def tap(action):
                page.locator(f'[data-do="{action}"]').first.tap()
            def fits(label):
                result = page.evaluate("""() => {
                  const overflow=[...document.querySelectorAll('dialog[open],main,.toolbar,header,#grid,.filters,.cameraItem,.transport,nav')]
                    .filter(el=>el.scrollWidth>el.clientWidth+2).map(el=>el.className||el.id||el.nodeName);
                  return [document.documentElement.scrollWidth,innerWidth,overflow]
                }""")
                assert result[0]<=result[1] and not result[2],(label,width,height,result)
            assert page.locator('html').get_attribute('lang')=='en'
            assert page.title().startswith('VeoVeo · ') and page.locator('.brand').inner_text()=='VeoVeo'
            assert page.locator('.feed').count()==4
            page.wait_for_timeout(320)
            fits('initial grid')
            if width in (390,820):
                page.screenshot(path=OUT/('VeoVeo-'+('Phone' if width==390 else 'Tablet')+'.jpg'),quality=91,scale='css')
            # Save with the numeric field still focused. Repainting the
            # estimate on blur used to move the submit button during a tap.
            tap('nav:storage')
            page.select_option('#retention [name=retention_mode]', 'days')
            page.fill('#days input', '45')
            page.locator('#retention .primary').tap()
            page.wait_for_function("state.settings.retention_mode==='days' && state.settings.retention_days===45")
            tap('nav:live')
            page.evaluate("""() => {
                for(let i=5;i<=12;i++)state.cameras.push(sampleCam('patio','lab-'+i,'Outdoor camera '+i));
                render();
            }""")
            for w,h in [(width,height),(height,width)]:
                page.set_viewport_size({'width':w,'height':h})
                tap('nav:live')
                tap('layout:grid')
                if w>=760:
                    page.select_option('#cameraPageSize','9')
                    assert page.locator('.feed').count()==9
                    fits('nine')
                    page.select_option('#cameraPageSize','4')
                assert page.locator('.feed').count()==4
                page.locator('[data-camera-page="1"]').tap()
                fits('page two')
                page.locator('[data-camera-page="-1"]').tap()
                for mode in ('focus','single','grid'):
                    tap('layout:'+mode)
                    fits(mode)
                for view in ('events','storage','cameras'):
                    tap('nav:'+view)
                    fits(view)
                tap('add')
                fits('add')
                tap('close')
            assert not errors,errors
            print('PASS · WebKit touch',width,height,'portrait/landscape',flush=True)
            page.close()
        engine.close()


if __name__=='__main__':
    main()
