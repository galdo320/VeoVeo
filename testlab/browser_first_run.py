"""Exercise a real, disposable local setup with no cameras or external connections."""
from contextlib import ExitStack
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from threading import Thread, local
from unittest.mock import patch

from playwright.sync_api import sync_playwright
from nvr import api, common as C, first_run


def main():
    with ExitStack() as stack:
        root = Path(stack.enter_context(TemporaryDirectory()))
        setup = root / 'setup'
        recordings = root / 'recordings'
        recordings.mkdir()
        stack.enter_context(patch.multiple(C, DATA_DIR=str(root), LIVE_DIR=str(root/'live'),
            CACHE_DIR=str(root/'cache'), DB_PATH=str(root/'config.db'), KEY_PATH=str(root/'test.key'),
            ALLOWED_ROOTS=[str(recordings)], DEFAULTS={**C.DEFAULTS,'root':str(recordings)}, _local=local()))
        stack.enter_context(patch.dict(os.environ, NVR_PASSWORD='', VEO_SETUP_DIR=str(setup)))
        stack.enter_context(patch.object(api, 'SESSIONS', {}))
        C.init_db()
        stack.callback(C.close_db)
        api.bootstrap_user()
        path = setup/first_run.FILENAME
        code, password = path.read_text().strip(), secrets.token_urlsafe(24)
        server = stack.enter_context(api.ThreadingHTTPServer(('127.0.0.1',0),api.Handler))
        Thread(target=server.serve_forever,daemon=True).start()
        stack.callback(server.shutdown)
        origin = 'http://127.0.0.1:%d' % server.server_port
        pw=stack.enter_context(sync_playwright())
        touch=os.getenv('VEOVEO_TEST_WEBKIT')=='1'
        browser=pw.webkit.launch() if touch else pw.chromium.launch(channel='chrome')
        stack.callback(browser.close)
        errors=[]
        def new_page():
            page=browser.new_page(viewport={'width':390,'height':844} if touch else {'width':1320,'height':850},
                                  is_mobile=touch,has_touch=touch)
            page.set_default_timeout(6000)
            page.route('**/*',lambda route: route.continue_() if route.request.url.startswith(origin+'/') else route.abort())
            page.on('pageerror',lambda e:errors.append(str(e)))
            return page
        page=new_page()
        page.goto(origin+'/?demo')
        page.wait_for_selector('#grid .feed')
        assert not page.locator('#firstRun').count() and path.exists()
        page.goto(origin)
        other=new_page()
        other.goto(origin)
        for tab in (page,other):
            tab.wait_for_selector('#firstRun')
            assert code not in tab.content()
            assert 'setup/VeoVeo-Setup.txt' in tab.inner_text('.claimPath')
        for language in ('es','en'):
            page.click('[data-do=language]')
            page.click(f'[data-do="lang:{language}"]')
            assert page.locator('html').get_attribute('lang')==language
            for w,h in [(320,568),(390,844),(844,390),(820,1180),(1320,850)]:
                page.set_viewport_size({'width':w,'height':h})
                assert page.evaluate("""() => document.documentElement.scrollWidth<=innerWidth &&
                  [...document.querySelectorAll('input,.claimCard,.claimPath,.claimShell,#firstRun')].every(el=>
                    el.scrollWidth<=el.clientWidth+1)"""), (w,h,language)
        page.set_viewport_size({'width':390,'height':844} if touch else {'width':1320,'height':850})
        def submit(tab,token,pw,confirm):
            for name,value in [('code',token),('password',pw),('confirm',confirm)]:
                tab.fill(f'#firstRun [name={name}]',value)
            tab.click('#firstRun .primary')
        submit(page,code,'short','short')
        page.wait_for_selector('#claim-password[aria-invalid=true]')
        submit(page,code,password,'different')
        page.wait_for_selector('#claim-confirm[aria-invalid=true]')
        submit(page,secrets.token_urlsafe(24),password,password)
        page.wait_for_selector('#claim-code[aria-invalid=true]')
        assert path.exists()
        page.click('[aria-controls="claim-password"]')
        assert page.get_attribute('#claim-password','type')=='text'
        page.click('[aria-controls="claim-password"]')
        assert page.get_attribute('#claim-password','type')=='password'
        submit(page,code,password,password)
        page.wait_for_selector('.mobileNav')
        assert not path.exists()
        storage = page.evaluate("JSON.stringify([localStorage,sessionStorage,document.cookie])")
        for value in (password,code):
            assert value not in storage and value not in page.content()
        page.reload()
        page.wait_for_selector('.mobileNav')
        submit(other,code,password,password)
        other.wait_for_selector('#login .error:visible')
        other.fill('#login [name=password]',password)
        other.click('#login .primary')
        other.wait_for_selector('.mobileNav')
        assert not errors, errors
        print('PASS ·', 'WebKit' if touch else 'Chrome', 'setup, language, layout, validation, single claim, login and demo')


if __name__=='__main__':
    main()
