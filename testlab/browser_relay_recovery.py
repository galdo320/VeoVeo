"""Set VEO_TEST_FROZEN_PEER=1 when running testlab.browser_realtime.

Simulate a presentation stall on the original video element only. MediaMTX,
ICE, audio, playback time, recording, and the watchdog continue normally.
"""
from nvr import realtime


def check_frozen_peer(page, writer, check_tone, origin='camera'):
    pid = writer.proc.pid
    offers, hls = [], []

    def observe(request):
        if '/live/gate/' in request.url:
            hls.append(request.resource_type)
        if request.url.endswith('/gate/webrtc') and request.method == 'POST':
            data = request.post_data_json
            if data.get('action') == 'offer':
                offers.append(data.get('source'))

    page.on('request', observe)
    assert origin in ('tap', 'camera') and realtime._pool['gate'].origin == origin
    assert page.evaluate("""origin => {
        const p=players[0], v=p.video;
        if(!p.ready || !p.c.live.picture || p.ice.source!==origin ||
           !v.requestVideoFrameCallback || v.muted || !p.frameAt)return false;
        window.frozenPeer=tonePeer;
        window.frozenVideo=v;
        window.frozenTime=v.currentTime;
        // The outstanding callback can still run. Suppress subsequent ones
        // without touching the player's freshness timestamps or retry logic.
        v.requestVideoFrameCallback=()=>0;
        return true;
    }""", origin)
    page.wait_for_function("""() => {
        const p=players[0];
        return tonePeer===frozenPeer && frozenPeer.connectionState==='connected' &&
            p.ready && performance.now()-p.frameAt>2000 && p.video.currentTime>frozenTime+1;
    }""", timeout=6500)
    check_tone(page, f'{origin} peer still connected during frame stall')
    page.wait_for_function("""() => {
        const p=players[0];
        return p?.ready && p.video!==frozenVideo;
    }""", timeout=26000)
    assert not hls and offers == ['recorder'], (offers, hls)
    assert page.evaluate("""() => {
        const p=players[0];
        return rtcFailures.get('gate')?.reason===t('Video stalled','Video detenido') &&
            p.quality==='main' && p.delivery==='rtc' && p.ice.source==='recorder' &&
            frozenPeer.connectionState==='closed' && tonePeer!==frozenPeer &&
            tonePeer.connectionState==='connected' && performance.now()-p.frameAt<1500;
    }""")
    assert realtime._pool['gate'].origin == 'recorder'
    check_tone(page, 'automatic RTC recovery via recorder')
    assert writer.proc.pid == pid and writer.proc.poll() is None
    assert not hls and offers == ['recorder'], (offers, hls)
    print('PASS stalled frames → recorder WebRTC at 1520p with Opus, no HLS, same recording process')
    if origin == 'tap':
        gap = page.evaluate("""() => {
            window.relayVideo=players[0].video;
            return players[0].rtcRecoveryMs;
        }""")
        assert gap and gap > 2000, gap
        page.wait_for_function("""() => {
            const p=players[0];
            return p?.ready && p.delivery==='rtc' && p.ice?.source==='tap' &&
                p.video!==relayVideo && !p.video.muted && !relayVideo.isConnected &&
                p.video.videoHeight===1520 && p.video.videoWidth===2688 &&
                p.video.srcObject?.getAudioTracks().some(t=>t.readyState==='live'&&!t.muted);
        }""", timeout=22000)
        check_tone(page, 'shared live recovery')
        assert page.evaluate('players[0].rtcRecoveryMs') == gap
        assert not hls and offers == ['recorder','tap'], (offers,hls)
        assert writer.proc.pid == pid and writer.proc.poll() is None
        print('PASS foreground WebRTC gap (ms)',gap,'→ shared 1520p with Opus and audio focus')
