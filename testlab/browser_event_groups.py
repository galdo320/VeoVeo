"""Exercise the archive and activity panel in a fully routed, offline demo."""
import os
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

WEB = Path(__file__).resolve().parents[1] / 'web'


def main():
    with sync_playwright() as pw:
        engine = pw.webkit if os.getenv('VEOVEO_TEST_WEBKIT') == '1' else pw.chromium
        channel = 'chrome' if engine.name == 'chromium' and os.getenv('VEO_TEST_SYSTEM_CHROME') == '1' else None
        browser = engine.launch(channel=channel)
        page = browser.new_page(viewport={'width': 1440, 'height': 900}, timezone_id='Asia/Tokyo')
        page.set_default_timeout(5000)
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))

        def route_local(route):
            url = urlsplit(route.request.url)
            path = WEB / (url.path.lstrip('/') or 'index.html')
            if url.netloc == 'events.invalid' and path.is_file():
                return route.fulfill(path=path)
            errors.append(route.request.url[:90])
            return route.abort()

        page.route('**/*', route_local)
        page.goto('http://events.invalid/?demo')
        page.wait_for_selector('#activity .eventBody')
        page.evaluate("""() => {
          state.settings.timezone='America/Puerto_Rico';
          const base=Date.parse('2026-01-04T04:59:30Z');
          window.samplesForTest=count=>Array.from({length:count},(_,i)=>({
            id:i+1,kind:'motion',cam:i%2?'drive':'patio',dur:10,thumb:true,
            start_ms:base-i*60000,protected_until_ms:0
          }));
          allSamples=samplesForTest(218);
          return refresh();
        }""")
        if os.getenv('VEOVEO_EVENT_PREVIEW'):
            page.locator('#activity').screenshot(path=Path(os.environ['VEOVEO_EVENT_PREVIEW']) / 'activity.png')
        page.click('#activity summary')
        page.evaluate('refresh()')
        assert page.locator('#activity details[open]').count() == 1
        page.click('#activity [data-do="event:3"]')
        assert page.evaluate('openedEvent.id') == 3
        page.click('#modal [data-do="close"]')
        page.click('#activity [data-do="event:1"]')
        assert page.evaluate('openedEvent.id') == 1
        page.click('#modal [data-do="close"]')
        page.click('[data-do="nav:events"]')
        toggle = page.locator('.archiveGrouping')
        assert toggle.get_attribute('aria-pressed') == 'true'
        days = page.locator('.archiveDay')
        assert days.count() == 2
        assert days.first.locator('h2 span').inner_text() == '60'
        assert days.last.locator('h2 span').inner_text() == '158'
        groups = page.locator('.archiveGroup')
        assert groups.count() == 8
        page.wait_for_function("Array.from(document.querySelectorAll('.groupPreview img')).every(img=>img.naturalWidth>0)")
        if os.getenv('VEOVEO_EVENT_PREVIEW'):
            page.screenshot(path=Path(os.environ['VEOVEO_EVENT_PREVIEW']) / 'events.png', animations='disabled')
        first = groups.first
        assert '12:01 AM' in first.inner_text() and '12:59 AM' in first.inner_text()
        assert first.locator('.groupCount').inner_text() == '30 events'
        assert first.locator('img').count() == 1
        assert first.locator('.activityMinutes path').last.get_attribute('d').count('M') == 30
        assert page.locator('.archive .eventBody').count() == 0
        first.locator('summary').press('Enter')
        first.locator('[data-do="lock:1"]').click()
        assert first.locator('.groupLocked').inner_text() == '1'
        assert first.locator('.eventBody').count() == 30
        assert first.locator('.eventBody').last.get_attribute('data-do') == 'event:59'
        page.evaluate("""() => {
          allSamples.unshift({...allSamples[1],id:219,start_ms:allSamples[0].start_ms+1000});
          return refresh();
        }""")
        assert groups.nth(1).locator('.eventBody').count() == 30
        page.select_option('#typeFilter', 'locked')
        assert groups.count() == 1
        page.click('.archive [data-do="event:1"]')
        assert page.evaluate('isLocked(openedEvent)')
        page.click('#modal [data-do="close"]')
        page.select_option('#typeFilter', 'all')
        page.select_option('#camFilter', 'drive')
        page.fill('#eventDay', '2026-01-04')
        assert groups.count() == 1 and '31 events' in first.inner_text()
        toggle.click()
        assert page.locator('.archive .eventBody').count() == 31
        page.click('[data-do="clearEvents"]')
        assert page.locator('.archive .eventBody').count() == 219
        toggle.click()
        page.evaluate("() => { allSamples=samplesForTest(500); return refresh(); }")
        assert '500' in page.inner_text('.archiveLimit')
        page.evaluate("() => { state.settings.time_format='24'; return refresh(); }")
        assert '00:59' in first.inner_text()
        for language in ('en', 'es'):
            page.evaluate('locale=>changeLanguage(locale)', language)
            first.locator('summary').click()
            for theme in ('light', 'dark'):
                page.evaluate('mode=>appearance.choose(mode)', theme)
                for width in (320, 390, 768, 1440):
                    page.set_viewport_size({'width': width, 'height': 820})
                    for mode in ('list', 'grid'):
                        page.click(f'[data-archive-mode="{mode}"]')
                        if os.getenv('VEOVEO_EVENT_PREVIEW') and width==320 and mode=='grid' and language=='es' and theme=='light':
                            page.screenshot(path=Path(os.environ['VEOVEO_EVENT_PREVIEW']) / 'mobile.png', animations='disabled')
                        assert page.evaluate("""() => {
                          const row=document.querySelector('.archiveGroup summary');
                          return row.querySelector('.groupPreview').getBoundingClientRect().right <=
                            row.querySelector('.groupCaption strong').getBoundingClientRect().left;
                        }"""), (language, width, mode)
                        assert not page.evaluate("""() => [...document.querySelectorAll(
                          'html,main,.archiveFilters,.archiveGroup summary,.archive .clipStrip'
                        )].some(el=>el.clientWidth&&el.scrollWidth>el.clientWidth+2)"""), (language, width, mode)
        assert page.evaluate("""() => {
          state.settings.timezone='America/New_York';
          const fallBack=['2026-11-01T06:55Z','2026-11-01T05:55Z'].map(s=>({cam:'drive',start_ms:Date.parse(s)}));
          return eventGroups(fallBack).size===2;
        }""")
        assert not errors, errors
        browser.close()
        print('PASS · grouped activity, 218 events, recorder clock, filters, protection, 500 limit, mobile EN/ES')


if __name__ == '__main__':
    main()
