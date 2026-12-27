"""Revoke one of two lab viewers sharing a publisher, without client cooperation."""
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


def link(browser, base, owner):
    context = browser.new_context()
    grant = request(context, base, 'link', action='start', kind='browser')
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
    owner = browser.new_context()
    request(owner, base, 'login', user='admin', password=password)
    remove = link(browser, base, owner)
    first, = request(owner, base, 'link', action='list')['screens']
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
    before = [page.evaluate(COUNTS) for page in (remove, keep)]
    assert min(before[0] + before[1]) > 0, before
    start = time.monotonic()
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
    print('Last observed increase after revoke (ms), other viewer increments',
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
        print('PASS', browser.browser_type.name, 'one revoked viewer, one live peer, four writers retained')


if __name__ == '__main__':
    main()
