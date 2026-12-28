"""Check recorder wall times with a Tokyo browser and a synthetic NAS in Puerto Rico."""
from datetime import datetime
import os
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import sync_playwright

WEB = Path(__file__).resolve().parents[1] / 'web'


def ms(iso):
    return int(datetime.fromisoformat(iso+'+00:00').timestamp()*1000)


def main():
    timestamp = ms('2026-12-14T04:00:20')
    midnight = ms('2026-12-14T04:00:00')
    state = dict(now=timestamp, version='0.5.0', storage=dict(available=False),
                 settings=dict(timezone='America/Puerto_Rico', segment_seconds=10),
                 health=dict(ok=True, system={}),
                 cameras=[dict(id='gate', name='Gate', status='offline', recording=False,
                               live=dict(main=False, sub=False, snapshot=False), motion=dict(zones=[]),
                               last_recording_ms=timestamp)])
    errors = []
    with sync_playwright() as pw:
        touch = os.getenv('VEOVEO_TEST_WEBKIT') == '1'
        browser = pw.webkit.launch() if touch else pw.chromium.launch(channel='chrome')
        page = browser.new_page(timezone_id='Asia/Tokyo', is_mobile=touch, has_touch=touch,
                                viewport={'width': 390, 'height': 844} if touch else {'width': 1280, 'height': 830})
        page.set_default_timeout(5000)
        page.on('pageerror', lambda exc: errors.append(str(exc)))

        def route(request):
            url = urlsplit(request.request.url)
            assert url.netloc == 'clock.invalid'
            query = parse_qs(url.query)
            if url.path == '/api/state':
                return request.fulfill(json=state)
            if url.path == '/api/events':
                return request.fulfill(json=[dict(id=1, cam='gate', start_ms=midnight-1000, dur=8)])
            if url.path == '/api/timeline':
                interval = [int(query[k][0]) for k in ('start', 'end')]
                return request.fulfill(json=dict(segments=[interval], events=[]))
            if url.path == '/api/playback':
                return request.fulfill(json=dict(start_ms=None, end_ms=None))
            if url.path == '/api/clip.mp4':
                assert request.request.method == 'HEAD' and query.get('download') == ['1']
                return request.fulfill(content_type='video/mp4', body=b'')
            return request.fulfill(path=WEB/(url.path.lstrip('/') or 'index.html'))

        page.route('**/*', route)
        page.goto('http://clock.invalid/')
        page.wait_for_selector('#playDate')
        assert page.evaluate('recorderZone()') == 'America/Puerto_Rico'
        assert page.evaluate('Math.abs(now()-state.now)<5000')
        assert page.evaluate('new Date(state.now).getHours()') == 13
        assert page.evaluate('timeOf(state.now,true)') == '12:00:20 AM'
        assert page.evaluate('dateOf(state.now-21000)') == '2026-12-13'
        assert page.evaluate('timeOf(state.now-20000,true)') == '12:00:00 AM'
        assert page.evaluate('timeOf(state.now-20000+12*hour,true)') == '12:00:00 PM'
        assert page.evaluate('dayLabel(state.now-21000)') != 'Today'
        assert page.input_value('#playDate') == '2026-12-14'
        page.fill('#playDate', '2026-12-13')
        page.wait_for_function('ui.seek!==null')
        assert page.evaluate('Math.abs(ui.seek+day-state.now)<5000')
        page.click('[data-do="nav:events"]')
        page.wait_for_selector('.when small:text("11:59:59 PM")')
        with page.expect_request(lambda req: '/api/events?' in req.url and 'start=' in req.url) as req:
            page.fill('#eventDay', '2026-12-13')
        query = parse_qs(urlsplit(req.value.url).query)
        assert [int(query[k][0]) for k in ('start', 'end')] == [midnight-86400000, midnight]
        page.click('[data-do="export"]')
        assert 'America/Puerto_Rico' in page.text_content('#exportClip')
        page.select_option('#exportClip [name=duration]', '60')
        assert page.input_value('#exportClip [name=start]') == '2026-12-13T23:59:20'
        page.fill('#exportClip [name=start]', '2026-12-13T23:59:50')
        page.click('#prepareClip')
        page.wait_for_selector('#downloadClip:visible')
        query = parse_qs(urlsplit(page.get_attribute('#downloadClip', 'href')).query)
        assert int(query['start'][0]) == midnight-10000
        assert query.get('clock') == ['review'] and query.get('download') == ['1']
        # Dates with DST shifts have distinct wall-day and elapsed durations.
        assert page.evaluate("""() => {
          state.settings.timezone='America/New_York';
          const span=d=>{const [start,end]=recorderDay(d);return (end-start)/hour;};
          const fold='2026-11-01T01:30';
          const first=recorderTime(fold);
          const second=recorderTime(fold,first+hour);
          return [span('2026-03-08'),span('2026-11-01'),Number.isNaN(recorderTime('2026-03-08T02:30')),
                  first,second];
        }""") == [23, 25, True, ms('2026-11-01T05:30:00'), ms('2026-11-01T06:30:00')]
        assert page.evaluate("""() => {
          state.settings={utc_offset_seconds:-14400};
          return [recorderZone(),timeOf(state.now,true),recorderTime('2026-12-14T00:00')];
        }""") == ['UTC-04:00', '12:00:20 AM', midnight]
        page.goto('http://clock.invalid/?demo')
        page.wait_for_selector('#playDate')
        assert page.evaluate('recorderZone()') == 'Asia/Tokyo'
        assert page.evaluate('ms=>timeOf(ms,true)', midnight) == '1:00:00 PM'
        assert page.evaluate("ms=>{state.settings.time_format='24';return timeOf(ms,true)}", midnight) == '13:00:00'
        assert not errors, errors
        print('PASS · NAS clock, playback, events, MP4, DST, offset, demo ·', 'WebKit' if touch else 'Chrome')
        browser.close()


if __name__ == '__main__':
    main()
