"""Revoke one of two lab viewers sharing a publisher, without client cooperation.

Set VEO_TEST_EXPIRY=1 to test an actual 15-minute expiry without revoking.
"""
from contextlib import ExitStack
import os
import time

from playwright.sync_api import sync_playwright

from nvr import realtime
from testlab.browser_rtc_grid import lab


def request(context, base, path, expected=200, **body):
    headers = {'Origin': base.rstrip('/'), 'Content-Type': 'application/json'}
    response = context.request.post(base + 'api/' + path, data=body, headers=headers)
    assert response.status == expected, (path, body.get('action'), response.status)
    return response.json()


def approve(owner, base, pin, seconds):
    # Follow the same QR link and approval form as a phone. The URL
    # contains only a disposable number, never the private polling token.
    page = owner.new_page()
    page.set_default_timeout(10000)
    media = []
    page.on('request', lambda r: media.append(r.method) if '/api/cameras/' in r.url else None)
    try:
        page.goto(base + '#link-' + pin)
        lifetime = page.locator('#screenLifetime')
        lifetime.wait_for()
        assert page.url == base and lifetime.input_value() == '2592000'
        assert page.locator('#denyDevice:focus').count() == 1
        assert page.locator('.pairDigits').inner_text().replace(' ', '') == pin
        assert page.locator('.linkConfirm').evaluate('e=>e.scrollWidth<=e.clientWidth+1')
        assert page.locator('label[for=screenLifetime]').inner_text() in (
            'Permitir acceso por', 'Allow access for')
        # A status poll, tab resume or page redraw must not start the wall
        # while a code opened directly from the camera app is being reviewed.
        page.evaluate('''async () => {
            await refresh();
            await refresh(true);
            render();
        }''')
        assert not media and page.locator('#grid').count() == 0, media
        assert lifetime.input_value() == '2592000'
        lifetime.select_option(value=str(seconds))
        page.locator('#approveDevice').click()
        page.wait_for_selector('#deviceForm [role=status]')
        page.evaluate('() => refresh()')
        assert not media and page.locator('#grid').count() == 0, media
        # Closing the dialog must still return to the usual live view.
        page.route('**/api/cameras/**', lambda route: route.abort())
        page.keyboard.press('Escape')
        page.wait_for_selector('#grid')
        if not media:
            page.wait_for_event('request', predicate=lambda r: '/api/cameras/' in r.url)
    finally:
        page.close()


def link(browser, base, owner, duration=None):
    context = browser.new_context()
    grant = request(context, base, 'link', action='start', kind='browser')
    if duration:
        approve(owner, base, grant['pin'], duration)
    else:
        check = request(owner, base, 'link', action='check', pin=grant['pin'])
        request(owner, base, 'link', action='approve', pin=grant['pin'], claim=check['claim'])
    result = request(context, base, 'link', action='poll', device=grant['device'])
    assert result['linked']
    # Use a minimal receiver. The app's auto-logout must not hide a relay
    # which still delivers media to a client that ignores sign-out.
    page = context.new_page()
    assert page.goto(base + 'api/me').status == 200
    return page


START = """async () => {
  const pc = window.peer = new RTCPeerConnection({iceServers:[], bundlePolicy:'max-bundle'});
  const stream = new MediaStream();
  const video = window.preview = document.createElement('video');
  document.body.appendChild(video);
  video.muted=true; video.volume=0; video.autoplay=true; video.playsInline=true;
  window.displayed=0;
  video.requestVideoFrameCallback(function image(){
      window.displayed++;
      video.requestVideoFrameCallback(image);
  });
  video.srcObject=stream;
  pc.ontrack = event => stream.addTrack(event.track);
  for(const kind of ['video','audio'])pc.addTransceiver(kind,{direction:'recvonly'});
  await pc.setLocalDescription(await pc.createOffer());
  const result=await fetch('/api/cameras/gate/webrtc',{
    method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({action:'offer',offer:pc.localDescription.sdp})
  });
  if(!result.ok)throw Error('Signaling failed '+result.status);
  const data=await result.json();
  await pc.setRemoteDescription({type:'answer',sdp:data.answer});
  return data.viewer;
}"""

COUNTS = """async () => {
  let audio=0, video=0, frames=0;
  for(const s of (await peer.getStats()).values()){
    if(s.type!=='inbound-rtp')continue;
    if((s.kind||s.mediaType)==='audio')audio+=s.packetsReceived||0;
    if((s.kind||s.mediaType)==='video'){
      video+=s.packetsReceived||0;
      frames+=s.framesDecoded||0;
    }
  }
  return [video,audio,frames,window.displayed];
}"""


def check(browser, base, password):
    expiry = os.getenv('VEO_TEST_EXPIRY') == '1'
    duration = 900 if expiry else 43200
    owner = browser.new_context(locale='es-PR' if browser.browser_type.name == 'webkit' else 'en-US',
                                viewport={'width':320, 'height':640}, reduced_motion='reduce')
    request(owner, base, 'login', user='admin', password=password)
    started = time.time()
    remove = link(browser, base, owner, duration)
    first, = request(owner, base, 'link', action='list')['screens']
    deadline = first['expires_ms'] / 1000
    assert started - .001 <= deadline - duration <= time.time()
    print('PASS  Owner selected duration in the browser', duration, flush=True)
    keep = link(browser, base, owner)
    sessions = [page.evaluate(START) for page in (remove, keep)]
    for page in (remove, keep):
        page.wait_for_function('preview.videoHeight===1520 && displayed>8', timeout=12000)
    with realtime._lock:
        shared = realtime._pool['gate']
        assert set(shared.viewers) == set(sessions)
    path = 'cameras/gate/webrtc'
    for page, viewer in zip((remove, keep), sessions):
        request(page.context, base, path, action='renew', viewer=viewer)
    if expiry:
        # Keep both viewers active until just before the approved time.
        # Renew past the deadline so a normal media lease cannot hide a bug.
        last = [page.evaluate(COUNTS) for page in (remove, keep)]
        while deadline - time.time() > 6:
            time.sleep(max(0, min(10, deadline - time.time() - 5)))
            for index, page in enumerate((remove, keep)):
                request(page.context, base, path, action='renew', viewer=sessions[index])
                fresh = page.evaluate(COUNTS)
                assert all(x > y for x,y in zip(fresh, last[index]))
                last[index] = fresh
        with realtime._lock:
            assert shared.viewers[sessions[0]][1] > time.monotonic()+10
        time.sleep(max(0,deadline - time.time() - .15))
    before = [page.evaluate(COUNTS) for page in (remove, keep)]
    assert min(before[0] + before[1]) > 0, before
    if expiry:
        time.sleep(max(0,deadline - time.time() + .02))
    start = time.monotonic()
    if not expiry:
        request(owner, base, 'link', action='revoke', id=first['id'])
    request(remove.context, base, path, expected=401, action='renew', viewer=sessions[0])
    assert remove.request.get(base + 'api/me').status == 401
    request(keep.context, base, path, action='renew', viewer=sessions[1])
    # Sample packets separately from any final frames already in the decoder.
    previous = before[0]
    changed = [0] * len(previous)
    while time.monotonic() - start < 4:
        now = remove.evaluate(COUNTS)
        elapsed = round(1000 * (time.monotonic() - start))
        for i, (x, y) in enumerate(zip(previous, now)):
            if y > x:
                changed[i] = elapsed
        previous = now
        time.sleep(.075)
    after = keep.evaluate(COUNTS)
    delta = [x - y for x, y in zip(after, before[1])]
    print('Expiry' if expiry else 'Revocation', 'last change (ms), other viewer increments',
          changed, delta, '(video packets, audio packets, decoded, displayed)', flush=True)
    assert max(changed) < 2000 and min(delta) >= 20
    with realtime._lock:
        assert realtime._pool['gate'] is shared and list(shared.viewers) == [sessions[1]]
    request(keep.context, base, 'logout')
    assert keep.request.get(base + 'api/me').status == 401
    assert request(owner, base, 'link', action='list')['screens'] == []
    request(owner, base, 'logout')


def main():
    with ExitStack() as stack:
        base, password, writers = lab(stack)
        original = [w.proc for w in writers]
        pw = stack.enter_context(sync_playwright())
        browser = (pw.webkit.launch() if os.getenv('VEOVEO_TEST_WEBKIT') == '1'
                   else pw.chromium.launch(channel='chrome', args=['--mute-audio']))
        stack.callback(browser.close)
        check(browser, base, password)
        assert all(w.proc is p and p.poll() is None and w.verified for w, p in zip(writers, original))
        print('PASS', browser.browser_type.name, 'one viewer ended, one live peer, four writers retained')


if __name__ == '__main__':
    main()
