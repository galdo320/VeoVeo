"""Offline AI panel and timeline. All API calls intercepted, synthetic pixels only."""
from base64 import b64decode
from io import BytesIO
import os
from pathlib import Path
from time import time
from urllib.parse import parse_qs, urlsplit

from PIL import Image
from playwright.sync_api import expect, sync_playwright
from nvr.ai_gemma import REGIONS

WEB = Path(__file__).resolve().parents[1] / 'web'
ORIGIN = 'http://ai.invalid'


def main():
    touch = os.getenv('VEOVEO_TEST_WEBKIT') == '1'
    with sync_playwright() as pw:
        chrome = 'chrome' if os.getenv('VEO_TEST_SYSTEM_CHROME') == '1' else None
        browser = pw.webkit.launch() if touch else pw.chromium.launch(channel=chrome)
        page = browser.new_page(is_mobile=touch, has_touch=touch, viewport=dict(width=390, height=844))
        page.set_default_timeout(8000)
        if os.getenv('VEO_TEST_OLDER_WEBKIT') == '1':
            page.add_init_script("""delete HTMLDialogElement.prototype.showModal; delete Object.hasOwn;""")
        errors, actions, labels = [], [], []
        page.on('pageerror', lambda err: errors.append(str(err)))
        page.on('dialog', lambda dialog: dialog.accept())
        now = int(time()*1000)
        me = dict(user='fixture', admin=True)
        cam = dict(id='cam', name='Camera', status='offline', recording=False, live={}, motion=dict(zones=[]))
        state = dict(now=now, version='0.9.22', cameras=[cam], health=dict(ok=True, system={}),
                     storage=dict(available=False), settings=dict(timezone='UTC'))
        data = dict(caption_regions=list(REGIONS),caption_locale="",caption_effective="es-PR",enabled=False, faces=False, gemma=False, local=True, status='off', people=[],
                    analyzed=0, last_ms=0, vision_status='missing', gemma_status='missing')
        events = [dict(id=1, cam='cam', start_ms=now-45_000, dur=12, clip_ms=32000, thumb=True)]
        pictures = []
        alias = 'Fixture <i>person</i>'

        def route(r):
            req = r.request
            url = urlsplit(req.url)
            if url.scheme == 'blob' and url.path.startswith(ORIGIN+'/'):
                return r.continue_()
            if url.netloc != 'ai.invalid':
                errors.append('unexpected origin')
                return r.abort()
            if req.method != 'GET':
                assert req.method == 'POST' and url.path == '/api/ai' and data['local']
                body = req.post_data_json
                action = body.pop('action')
                actions.append(action)
                if action == 'download':
                    data[body['component']+'_status'] = 'downloading'
                elif action == 'select_model':
                    assert body==dict(model='gemma4b')
                    data.update(model='gemma4b',gemma_status='ready')
                elif action == 'caption_locale':
                    assert body == {'locale':'es-PR'} and data['local']
                    data.update(caption_locale=body['locale'],caption_effective=body['locale'])
                elif action == 'settings':
                    assert set(body) == {'enabled', 'gemma', 'faces'} and all(type(v) is bool for v in body.values())
                    data.update(body, status='running' if body['enabled'] else 'off')
                elif action == 'enroll':
                    assert set(body) == {'image', 'name', 'consent'} and body['consent'] is True
                    payload = b64decode(body['image'], validate=True)
                    assert len(payload) <= 640*1024 and b'fixture-tag' not in payload
                    with Image.open(BytesIO(payload)) as picture:
                        assert picture.format == 'JPEG' and max(picture.size) == 1024
                    if actions.count('enroll') == 1:
                        return r.fulfill(status=400, json=dict(code='many_faces', error='fixture'))
                    assert alias == body['name']
                    data['people'] = [dict(id='p1', name=alias)]
                elif action == 'forget':
                    assert body == dict(id='p1')
                    data['people'].clear()
                    events[0]['ai']['people'].clear()
                else:
                    errors.append('unexpected action')
                return r.fulfill(json=data)
            if url.path == '/api/ai':
                return r.fulfill(json=data)
            if url.path == '/api/state':
                return r.fulfill(json=state)
            if url.path == '/api/events':
                labels.append(parse_qs(url.query).get('label', [''])[0])
                return r.fulfill(json=events)
            if url.path == '/api/timeline':
                return r.fulfill(json=dict(segments=[], events=[]))
            if url.path == '/api/clip.mp4':
                return r.fulfill(status=404)
            if url.path == '/api/thumb/1.jpg':
                query = parse_qs(url.query)
                assert query['cam'] == ['cam'] and query['start'] == [str(events[0]['start_ms'])]
                pictures.append(query)
                if len(pictures) == 1:
                    return r.fulfill(status=503)
                return r.fulfill(path=WEB/'demo/drive.jpg')
            if url.path == '/api/me':
                return r.fulfill(json=me)
            path = WEB / (url.path.lstrip('/') or 'index.html')
            if path.is_file():
                return r.fulfill(path=path)
            errors.append('unexpected path '+url.path)
            return r.abort()

        page.route('**/*', route)

        def tap(selector):
            button = page.locator(selector)
            button.tap() if touch else button.click()

        def fits(selector):
            for width in (320, 390, 768, 1440):
                page.set_viewport_size(dict(width=width, height=800))
                assert page.locator(selector).evaluate('el=>el.scrollWidth <= el.clientWidth+2'), (selector, width)
            page.set_viewport_size(dict(width=390, height=844))

        def settings():
            tap('header [data-do=settings]')
            tap('[data-do=localAI]')
            expect(page.locator('#localAI .updateBanner small')).not_to_be_empty()

        close = '#modal [data-do=close]'
        vision = '[data-part=vision] button'
        enabled = page.locator('[name=enabled]')
        captions = page.locator('#aiCaptions')
        page.goto(ORIGIN)
        expect(page.locator('#activity')).to_contain_text('Motion')
        settings()
        fits('#modal')
        expect(captions).to_be_hidden()
        expect(enabled).to_be_disabled()
        assert not actions
        page.select_option('[name=captionLanguage]','es')
        for region, word in [('ES','Coche gris'),('AR','Auto gris'),('PR','Carro gris')]:
            page.select_option('[name=captionRegion]',region)
            expect(page.locator('#captionSample')).to_contain_text(word)
        tap('#saveCaptionLocale')
        expect(page.locator('#saveCaptionLocale')).to_be_disabled()
        assert actions == ['caption_locale']
        expect(page.locator('#captionCurrent')).to_contain_text('Puerto Rico')
        tap(vision)
        expect(page.locator('[data-part=vision]')).to_contain_text('Downloading')
        data.update(vision_status='ready')
        expect(enabled).to_be_enabled()
        assert not enabled.is_checked()
        tap('[name=enabled]')
        expect(page.locator('[name=faces]')).to_be_enabled()
        tap('[data-part=gemma] button')
        expect(page.locator('[data-part=gemma]')).to_contain_text('Downloading')
        data.update(gemma_status='ready', analyzed=7, last_ms=now)
        expect(page.locator('[name=gemma]')).to_be_enabled()
        expect(page.locator('.updateBanner')).to_contain_text('7')
        tap('[name=gemma]')
        expect(page.locator('[name=faces]')).to_be_enabled()
        expect(captions).to_be_hidden()  # Earlier recorders have no caption telemetry.
        data.update(caption_state='running', caption_ms=74400, caption_count=3, caption_reason='',
                    caption_pending=1, caption_last_ms=180100)
        tap('[name=faces]')
        expect(captions).to_contain_text('Describing an event · 1 min 14 s')
        expect(captions).to_contain_text('Saved this session · 3 · 1 queued')
        expect(captions).to_contain_text('3 min 00 s')
        fits('#modal')
        tap('#aiEnrollment summary')
        page.fill('[name=alias]', alias)
        file = BytesIO()
        image = Image.new('RGB', (1280, 640))
        exif = Image.Exif()
        exif[270] = 'fixture-tag'
        image.save(file, format='JPEG', exif=exif)
        photo = dict(name='fixture.jpg', mimeType='image/jpeg', buffer=file.getvalue())
        assert b'fixture-tag' in photo['buffer']
        page.set_input_files('[name=photo]', photo)
        tap('[name=consent]')
        page.fill('[name=alias]', 'New fixture')
        expect(page.locator('[name=consent]')).not_to_be_checked()
        page.fill('[name=alias]', alias)
        tap('[name=consent]')
        page.set_input_files('[name=photo]', dict(photo, name='fresh.jpg'))
        expect(page.locator('[name=consent]')).not_to_be_checked()
        tap('#aiEnroll button')
        assert 'enroll' not in actions
        tap('[name=consent]')
        tap('#aiEnroll button')
        expect(page.locator('.aiFeedback')).to_contain_text('one person')
        expect(page.locator('[name=alias]')).to_have_value(alias)
        data.update(caption_state='completed', caption_ms=92000, caption_count=4,
                    caption_pending=0, caption_last_ms=92000)
        tap('#aiEnroll button')
        expect(page.locator('#aiPeople')).to_contain_text(alias)
        expect(captions).to_contain_text('Last description saved · 1 min 32 s')
        expect(captions).not_to_contain_text('queued')
        expect(page.locator('#localAI .updateBanner strong')).to_have_text('Object detection on')
        assert not page.locator('#aiPeople i').count()
        assert alias not in page.evaluate('JSON.stringify(localStorage)')
        tap('[name=alerts]')
        tap(close)
        # A late event annotation should update even if the clip id has not changed.
        events[0]['ai'] = dict(labels=['person','truck','invalid'], people=[alias])
        page.evaluate('refresh()')
        expect(page.locator('#aiAlert')).to_contain_text('Possible match')
        expect(page.locator('#activity')).to_contain_text(alias)
        card = page.locator('#activity [data-do="event:1"] img')
        expect(card).to_have_js_property('complete', True)
        page.wait_for_function("document.querySelector('#activity img')?.naturalWidth > 0")
        assert len(pictures) > 1
        tap('#activity [data-do="event:1"]')
        expect(page.locator('#aiDetail')).to_contain_text('Truck')
        assert 'invalid' not in page.locator('#aiDetail').inner_text()
        video = page.locator('#modal video').element_handle()
        for selector, attr in [('#modal video','src'),('#modal .eventDownload','href')]:
            query = parse_qs(urlsplit(page.locator(selector).get_attribute(attr)).query)
            assert query['dur'] == ['32000'] and query['start'] == [str(events[0]['start_ms'])]
        events[0]['ai']['description'] = 'Fixture <b>example</b>'
        page.evaluate('refresh()')
        expect(page.locator('#aiDetail')).to_contain_text('<b>example</b>')
        # The thumbnail writer may report its choice on a separate poll,
        # even when labels and caption have already stopped changing.
        events[0].update(frame_ms=events[0]['start_ms']+5600, region=[.1,.3,.27,.4])
        page.evaluate('refresh()')
        expect(page.locator('#aiDetail')).to_contain_text('<b>example</b>')
        assert video.evaluate('el=>el.isConnected')
        for selector in ['.eventEvidence img','#activity [data-do="event:1"] img']:
            expect(page.locator(selector)).to_have_attribute('src','/api/thumb/1.jpg?v='+str(events[0]['frame_ms'])+
                                                             '&cam=cam&start='+str(events[0]['start_ms']))
        evidence = page.locator('.eventEvidence')
        expect(evidence).to_be_visible()
        tap('.eventEvidence button:first-child')
        still = page.locator('.eventMovie canvas.still')
        expect(still).to_be_visible()
        assert still.evaluate("""canvas => {
            const img = document.querySelector('.eventEvidence img');
            return canvas.width > 0 && canvas.width === img.naturalWidth && canvas.height === img.naturalHeight
                && canvas.getContext('2d').getImageData(0, 0, 1, 1).data[3] === 255;
        }""")
        events[0]['thumb'] = False
        page.evaluate('refresh()')
        expect(evidence).to_be_hidden()
        expect(still).to_be_hidden()
        events[0]['thumb'] = True
        page.evaluate('refresh()')
        expect(evidence).to_be_visible()
        assert video.evaluate('el=>el.isConnected')
        expect(page.locator('#clipHint button')).to_contain_text('Retry video')
        tap('#clipHint button')
        expect(page.locator('#modal')).to_be_visible()
        assert not video.evaluate('el=>el.isConnected')
        expect(page.locator('#clipHint button')).to_be_visible()
        tap(close)
        tap('.viewAll')
        expect(page.locator('.archive')).to_contain_text(alias)
        for label in ['person','vehicle','animal','match','described']:
            with page.expect_response(lambda res: 'label='+label in res.url):
                page.select_option('#typeFilter', label)
            assert label in labels
        for view in ['list', 'grid']:
            tap('[data-archive-mode='+view+']')
            fits('.archive')
        tap('header [data-do=settings]')
        page.select_option('#lang','es')
        data.update(caption_state='paused', caption_reason='write', caption_ms=14000, status='paused')
        tap('[data-do=localAI]')
        tap('#aiEnrollment summary')
        fits('#modal')
        expect(page.locator('#localAI')).to_contain_text('Reconocimiento facial')
        expect(captions).to_contain_text('En pausa · Demora al guardar video · 14 s')
        data.update(caption_state='cancelled', caption_reason='recording', status='running')
        tap('[data-forget]')
        expect(page.locator('#aiPeople')).to_be_empty()
        expect(captions).to_contain_text('Último intento cancelado · Falló la verificación de grabación')
        expect(page.locator('.archive')).not_to_contain_text(alias)
        tap(close)
        data.update(caption_state='queued', caption_reason='memory', caption_pending=2)
        settings()
        expect(captions).to_contain_text('En espera · Poca memoria disponible')
        expect(captions).to_contain_text('2 en cola')
        expect(captions.locator('.aiElapsed')).to_be_empty()
        tap(close)
        data.update(caption_state='error', caption_reason='timeout', caption_pending=0,
                    caption_ms=300000, status='error')
        settings()
        expect(captions).to_contain_text('Falló el último intento · Tiempo agotado · 5 min 00 s')
        tap(close)
        data.update(caption_reason='storage')
        settings()
        expect(captions).to_contain_text('No se pudo guardar la descripción')
        tap('[name=enabled]')
        expect(enabled).not_to_be_checked()
        expect(captions).to_be_hidden()
        tap(close)
        options=[dict(id='gemma',status='ready',reason='',download=0,minimum=6),
                 dict(id='gemma4b',status='missing',reason='memory',download=6146493536,minimum=10)]
        data.update(model='gemma',models=options)
        settings()
        fits('#modal')
        page.select_option('[name=captionModel]','gemma4b')
        expect(page.locator('#modelHint')).to_contain_text('memoria libre')
        expect(page.locator('#chooseModel')).to_be_hidden()
        tap(close)
        options[1].update(reason='',status='ready',download=0)
        settings()
        page.select_option('[name=captionModel]','gemma4b')
        tap('#chooseModel')
        expect(page.locator('#chooseModel')).to_be_hidden()
        assert data['model']=='gemma4b'
        tap(close)
        data.update(local=False, models=[], gemma_status='unsupported')
        settings()
        expect(enabled).to_be_disabled()
        expect(page.locator('#aiAccess')).to_contain_text('red local')
        expect(page.locator('[data-part=gemma]')).to_contain_text('No disponible')
        expect(captions).to_be_hidden()
        tap(close)
        me.update(admin=False)
        tap('header [data-do=settings]')
        expect(page.locator('[data-do=localAI]')).to_have_count(0)
        assert actions == ['caption_locale','download','settings','download','settings','settings','enroll','enroll','forget','settings','select_model']
        assert not data['faces'] and not data['gemma'] and not errors, errors
        print('PASS · optional models, consent, resize, metadata, local-only edits, activity, filters, clip, '
              'deletion, EN/ES, 320–1440 px ·', 'WebKit touch' if touch else 'Chromium')
        browser.close()


if __name__ == '__main__':
    main()
