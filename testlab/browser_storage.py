"""Real browser settings, dashboard and API round trips with temporary storage."""
from contextlib import ExitStack
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread, local
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from nvr import api, common as C, storage


def main():
    out = Path(__file__).resolve().parents[1] / 'outputs'
    out.mkdir(exist_ok=True)
    with ExitStack() as stack:
        root = Path(stack.enter_context(TemporaryDirectory()))
        folder = root/'recordings'
        folder.mkdir()
        stack.enter_context(patch.multiple(
            C, DATA_DIR=str(root), LIVE_DIR=str(root/'live'), CACHE_DIR=str(root/'cache'),
            DB_PATH=str(root/'temporary.db'), KEY_PATH=str(root/'temporary.key'),
            ALLOWED_ROOTS=[str(folder)], DEFAULTS={**C.DEFAULTS, 'root': str(folder)},
            _local=local(), disk_usage=lambda _: (60*10**12, 54*10**12, 6*10**12)))
        stack.enter_context(patch.dict(os.environ, {'NVR_PASSWORD':'temporary-storage-pass'}))
        stack.enter_context(patch.object(api,'SESSIONS',{}))
        db = C.init_db()
        stack.callback(db.close)
        api.bootstrap_user()
        # Dashboard fixtures only. Do not run the cleanup worker.
        now = C.now_ms()
        for camera, size in [('Porch',16),('Patio',19),('Garage',11),('Driveway',12)]:
            db.execute('INSERT INTO cameras(id,name,enabled,added_ms) VALUES (?,?,1,?)',
                       (camera.lower(),camera,now-15*86400000))
            db.executemany('INSERT INTO segments(cam,path,start_ms,dur_ms,size) VALUES (?,?,?,?,?)',
                           ((camera.lower(),camera+str(i),now-i*60000,60000,size*10**6)
                            for i in range(1,15*1440+1)))
        C.set_setting('storage_check','{"status":"ok","root":"%s","ts":%d}'%(folder,now))
        server=stack.enter_context(api.ThreadingHTTPServer(('127.0.0.1',0),api.Handler))
        Thread(target=server.serve_forever,daemon=True).start()
        stack.callback(server.shutdown)
        pw=stack.enter_context(sync_playwright())
        for mobile in (False,True):
            browser=pw.webkit.launch() if mobile else pw.chromium.launch(channel='chrome')
            stack.callback(browser.close)
            page=browser.new_page(viewport={'width':390,'height':844} if mobile else {'width':1360,'height':940},
                                  is_mobile=mobile,has_touch=mobile)
            page.set_default_timeout(6500)
            errors=[]
            page.on('pageerror',lambda exc:errors.append(str(exc)))
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.fill('#login [name=password]','temporary-storage-pass')
            page.click('#login .primary')
            page.click('[data-do="nav:storage"]')
            page.wait_for_selector('#retention')
            assert page.locator('.diskCamera').count()==4
            if not mobile:
                page.select_option('[name=retention_mode]','combined')
                page.fill('#days input','45')
                page.fill('#free input','120')
                page.click('[data-cap="80"]')
                assert not page.is_hidden('#percentHint')
                page.click('[data-cap="10"]')
                page.click('#cameraBudgets summary')
                page.fill('[name=limit_porch]','2')
                page.select_option('[name=unit_porch]','TB')
                page.once('dialog',lambda dialog:dialog.accept())
                with page.expect_response(lambda r:r.request.method=='PATCH' and r.url.endswith('/api/settings')) as result:
                    page.click('#retention .primary')
                assert result.value.ok, result.value.text()
                page.wait_for_function("state.settings.retention_limit?.value===10")
                assert storage.settings()['camera_limits']['porch']=={'value':2,'unit':'TB'}
                page.reload()
                page.click('[data-do="nav:storage"]')
            assert page.input_value('[name=retention_mode]')=='combined'
            assert page.input_value('[name=limit_global]')=='10'
            assert page.input_value('[name=unit_global]')=='TB'
            assert page.input_value('[name=limit_porch]')=='2'
            assert page.input_value('[name=unit_porch]')=='TB'
            assert page.input_value('#days input')=='45'
            assert page.input_value('#free input')=='120'
            assert '10 TB' in page.inner_text('#usage')
            if page.is_visible('#cameraBudgets .budgetField'):
                page.click('#cameraBudgets summary')
            page.evaluate("document.querySelector('.diskPath').textContent='/recordings'; document.querySelector('select[name=root] option').textContent='/recordings'")
            page.screenshot(path=out/('VeoVeo-Storage-Phone.jpg' if mobile else 'VeoVeo-Storage.jpg'),
                            full_page=not mobile,quality=92,scale='css')
            for locale in ('en','es'):
                page.evaluate('lang=>changeLanguage(lang)', locale)
                for width in [320,390,768,960,1280]:
                    page.set_viewport_size({'width':width,'height':844})
                    page.wait_for_timeout(180)
                    sizing=page.evaluate('''() => [innerWidth,document.documentElement.scrollWidth,
                      [...document.querySelectorAll('main,.card,#retention,#retention *,header,nav,.volumeDetails,.diskCamera')]
                        .filter(el=>el.scrollWidth>el.clientWidth+2).map(el=>[el.className||el.id||el.nodeName,el.scrollWidth,el.clientWidth])]''')
                    assert sizing[1]<=width and not sizing[2], (locale,width,sizing)
            assert not errors,errors
            print('PASS', 'WebKit' if mobile else 'Chrome', 'combined policy, per camera, persistence, responsive EN/ES')
            page.close()


if __name__=='__main__':
    main()
