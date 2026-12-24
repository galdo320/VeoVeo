"""Verify appearance, navigation and times in the self-contained demo file."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from tools import release


def main():
    with TemporaryDirectory() as temp, patch.object(release, 'OUT', Path(temp)), sync_playwright() as pw:
        release.demo()
        demo = release.OUT / 'VeoVeo-Demo.html'
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={'width': 1440, 'height': 900}, color_scheme='light',
                                timezone_id='America/Puerto_Rico')
        page.set_default_timeout(4500)
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.context.set_offline(True)
        page.goto(demo.as_uri())

        def press(action):
            page.locator(f'[data-do="{action}"]:visible').first.click()

        def check(theme):
            page.wait_for_selector(f'html[data-theme="{theme}"]')
            page.wait_for_function("document.querySelector('.brand img')?.naturalWidth > 0")
            assert page.evaluate("getComputedStyle(document.documentElement).colorScheme") == theme

        check('dark')
        assert page.inner_text('#needle span').endswith((' AM', ' PM'))
        assert page.inner_text('#health time').endswith((' AM', ' PM'))
        page.evaluate("window.initial=document.querySelector('.media img')")
        assert page.is_visible('#app.compact')
        press('sidebar')
        press('appearance:light')
        check('light')
        press('appearance:system')
        page.emulate_media(color_scheme='dark')
        check('dark')
        page.emulate_media(color_scheme='light')
        check('light')
        assert page.evaluate("initial === document.querySelector('.media img')")
        page.reload()
        check('light')
        assert page.get_attribute('header [data-do="appearance:system"]', 'aria-pressed') == 'true'
        press('sidebar')
        assert page.is_visible('#app.compact')
        press('themes')
        press('appearance:dark')
        check('dark')
        page.reload()
        assert page.is_visible('#app.compact')
        press('sidebar')
        page.click('#layoutTools')
        page.fill('#layoutName', 'My view')
        page.press('#layoutName', 'Enter')
        press('close')
        press('quick:drive')
        assert page.is_visible('.shortcut.current[data-do="quick:drive"]')
        assert page.locator('#grid.single [data-cam=drive]').count() == 1
        press('nav:events')
        page.click('[data-archive-mode="list"]')
        press('favorite:0')
        assert page.locator('#grid.grid .feed').count() == 4
        press('nav:events')
        assert page.is_visible('.archive[data-view=list]')
        press('nav:live')
        press('settings')
        assert page.input_value('[name=time_format]') == '12'
        page.select_option('[name=time_format]', '24')
        assert not page.inner_text('#needle span').endswith((' AM', ' PM'))
        page.select_option('[name=time_format]', '12')
        press('close')
        for language in ['en', 'es']:
            page.evaluate('language=>changeLanguage(language)', language)
            for w, h in [(320, 568), (390, 844), (568, 320), (820, 1180), (1024, 768), (1440, 900)]:
                page.set_viewport_size({'width': w, 'height': h})
                page.evaluate('paintTracks()')
                for theme in ('light', 'dark'):
                    page.evaluate('mode=>appearance.choose(mode)', theme)
                    check(theme)
                    over = page.evaluate("""() => {
                      const nodes=document.querySelectorAll('html,header,nav,main,.toolbar,.transport,#timeline');
                      return Array.from(nodes).filter(el=>el.scrollWidth>el.clientWidth+2)
                        .map(el=>[el.className||el.nodeName,el.clientWidth,el.scrollWidth]);
                    }""")
                    assert not over, (w, h, language, theme, over)
                    assert page.evaluate("""() => {
                      const rect=s=>document.querySelector(s).getBoundingClientRect();
                      const box=rect('.ruler');
                      for(const ratio of [0,0.02,0.45,0.91,1]){
                        moveCursor(anchor-ui.span*(1-ratio));
                        const label=rect('#needle span');
                        if(label.left<box.left-2 || label.right>box.right+2)return false;
                      }
                      return true;
                    }"""), (w, h, theme)
        assert not errors, errors
        browser.close()
        print('PASS · standalone file · themes, persistence, shortcuts, clock format, timeline, six window sizes in EN/ES')


if __name__ == '__main__':
    main()
