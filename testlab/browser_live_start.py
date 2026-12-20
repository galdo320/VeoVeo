"""Time four 1520p WebRTC first frames after login and a publisher loss.

Set VEO_TEST_MEDIAMTX to a local executable. Run python3 -m
testlab.browser_live_start with Chrome, or set VEOVEO_TEST_WEBKIT=1.
All cameras, storage and accounts come from the loopback grid fixture.
"""
from contextlib import ExitStack
import os
import threading
import time
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from nvr import api, realtime
from testlab.browser_rtc_grid import TONES, lab


def hold_responses(stack):
    """Slow activity, timeline and first camera responses must not block the rest."""
    get = api.Handler.api_get
    signal = realtime.request
    all_offers = threading.Event()
    slow = {}
    offers = []
    lock = threading.Lock()

    def delayed(handler, path, query):
        if path in ('/api/events', '/api/timeline'):
            key = 'events' if path == '/api/events' else query['cam'][0]
            slow.setdefault(key, all_offers.wait(2.5))
        return get(handler, path, query)

    def observe(cid, session, data):
        if data.get('action') == 'offer':
            with lock:
                first = not offers
                offers.append((cid, time.monotonic()))
                if {c for c, _ in offers} == TONES.keys():
                    all_offers.set()
            if first:
                slow['camera'] = all_offers.wait(2.5)
        return signal(cid, session, data)

    stack.enter_context(patch.object(api.Handler, 'api_get', delayed))
    stack.enter_context(patch.object(realtime, 'request', observe))
    stack.callback(all_offers.set)
    return offers, slow


def exercise(page, url, password, offers, slow):
    page.goto(url)
    page.fill('input[name=password]', password)
    # Measure from the user's gesture, including the state query and queue.
    # A poster, a successful SDP exchange or live audio alone is not video.
    page.evaluate("""() => {
        document.querySelector('#login').addEventListener('submit', () => {
            const start=performance.now();
            window.first={};
            const monitor=setInterval(()=>{
                for(const p of players){
                    if(p.frameAt && p.delivery==='rtc' && p.video.videoHeight===1520)
                        first[p.c.id]??=Math.round(p.frameAt-start);
                }
                if(Object.keys(first).length===4)clearInterval(monitor);
            },20);
        }, {capture:true,once:true});
    }""")
    page.click('#login .primary')
    page.wait_for_function("""() => Object.keys(first).length===4 && players.length===4 &&
        players.every(p=>p.ready && p.delivery==='rtc' && p.video.videoHeight===1520 &&
            p.video.srcObject.getAudioTracks().some(t=>t.readyState==='live'&&!t.muted))""",
        timeout=35000)
    initial = list(offers)
    print('Offer offsets (ms)', [(c, round(1000*(t-initial[0][1]))) for c, t in initial], flush=True)
    print('Login to video (ms)', page.evaluate('first'), flush=True)
    assert len(initial) == 4 and {c for c, _ in initial} == TONES.keys(), initial

    page.evaluate("""() => {
        window.original=new Map(players.map(p=>[p.c.id,p.video]));
        window.cutAt=performance.now();
    }""")
    realtime.stop_camera('gate')
    page.wait_for_function("""() => players.length===4 && players.every(p=>
        p.ready && p.delivery==='rtc' && p.frameAt>cutAt && performance.now()-p.frameAt<1500 &&
        p.video.videoHeight===1520 && !p.video.paused &&
        p.video.srcObject.getAudioTracks().some(t=>t.readyState==='live'&&!t.muted) &&
        (p.video!==original.get(p.c.id))===(p.c.id==='gate'))""", timeout=22000)
    print('Publisher loss to video and audio (ms)',
          page.evaluate('Math.round(performance.now()-cutAt)'), flush=True)
    assert offers[4:] and all(c == 'gate' for c, _ in offers[4:]), offers
    assert slow == dict.fromkeys(['events', 'camera', *TONES], True), slow


def main():
    with ExitStack() as stack:
        url, password, writers = lab(stack)
        processes = [w.proc for w in writers]
        offers, slow = hold_responses(stack)
        pw = stack.enter_context(sync_playwright())
        browser = (pw.webkit.launch() if os.getenv('VEOVEO_TEST_WEBKIT') == '1'
                   else pw.chromium.launch(channel='chrome', args=['--mute-audio']))
        stack.callback(browser.close)
        page = browser.new_page(viewport={'width': 1440, 'height': 900})
        errors = []
        page.on('pageerror', lambda exc: errors.append(str(exc)))
        exercise(page, url, password, offers, slow)
        assert not errors, errors
        assert all(w.proc is proc and proc.poll() is None and w.verified
                   for w, proc in zip(writers, processes))
        print('PASS', browser.browser_type.name, 'slow activity, timeline, offer and independent recovery')


if __name__ == '__main__':
    main()
