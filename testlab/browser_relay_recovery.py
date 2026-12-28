"""Set VEO_TEST_FROZEN_PEER=1 when running testlab.browser_realtime.

Simulate a presentation stall on the original video element only. MediaMTX,
ICE, audio, playback time, recording, and the watchdog continue normally.
"""
from nvr import realtime


def check_audio_recovery(page, relay):
    """Only the first WebRTC viewer loses audio, always on loopback."""
    assert len(relay.peers) == 1
    peer = next(iter(relay.peers))
    assert peer[0] == '127.0.0.1'
    pt = page.evaluate("""async () => {
        const p=window.priorRTC=players[0],stats=await tonePeer.getStats();
        const audio=[...stats.values()].find(v=>v.type==='inbound-rtp'&&v.kind==='audio');
        const codec=stats.get(audio.codecId);
        if(codec.mimeType.toLowerCase()!=='audio/opus'||p.video.muted||p.ice.source!=='tap')return null;
        window.handoff={max:0,last:0,count:0,problems:0,probed:false};
        const count=(s)=>{
            if(!p.video.isConnected||p.dead)return;
            const h=handoff;
            if(h.last)h.max=Math.max(h.max,s-h.last);
            h.last=s;h.count++;
            if(p.audioProblem)h.problems++;
            if(p.audioProblem&&p.cancelProbe)h.probed=true;
            p.video.requestVideoFrameCallback(count);
        };
        p.video.requestVideoFrameCallback(count);
        return codec.payloadType;
    }""")
    assert type(pt) is int and 96 <= pt <= 127, pt
    relay.front.drop = (peer, pt)
    try:
        page.wait_for_function("""() => players[0]!==priorRTC && players[0]?.ready &&
             players[0].video.videoHeight===1520 && players[0].audioPackets>0""", timeout=23000)
        sample = page.evaluate("""() => {
            const p=players[0];
            return [handoff.count,handoff.problems,handoff.probed,Math.round(handoff.max),
                    Math.round(p.frameAt-handoff.last),!!priorRTC.dead,!priorRTC.video.isConnected,
                    p.recovery.audioSwitches,p.ice?.source,p.delivery,p.video.muted,
                    !!p.audioAdvancedAt,rtcFailures.size,checkingLatency===null];
        }""")
        print('Audio interruption', relay.front.dropped, 'dropped, frames/affected/probe/max/ms/flags',
              sample, flush=True)
        assert relay.front.dropped > 200
        assert sample[0] > 60 and sample[1] > 2 and sample[2], sample
        assert sample[3] < 1000 and 0 <= sample[4] < 1000, sample
        assert sample[5:] == [True, True, 1, 'tap', 'rtc', False, True, 0, True], sample
    finally:
        relay.front.drop = None


def check_buffer_recovery(page):
    """Inflate *only* the initial player's buffer statistics.

    The old and candidate streams, audio, decoder, competing viewers and
    recorder must all be real. Do not raise the reported latency of a probe.
    """
    page.evaluate("""() => {
        const current=players[0];
        if(current.ice?.source!=='tap'||!current.ready)throw Error('Expected a playing shared feed');
        window.priorRTC=current;
        window.priorMeasure=sampleRTCBuffer;
        window.priorMuted=current.video.muted;
        window.priorFrames=current.decodedFrames;
        window.didProbe=0;
        window.heldOriginal=true;
        sampleRTCBuffer=(p,v,t)=>{
            if(p===current){
                priorMeasure(p,{id:'backlog', jitterBufferEmittedCount:v.jitterBufferEmittedCount,
                      jitterBufferDelay:v.jitterBufferEmittedCount*2.7},t);
            }else{
                priorMeasure(p,v,t);
                if(p.tapOnly&&p.c.id===current.c.id){
                    didProbe++;
                    heldOriginal&&=current.video.isConnected&&!current.video.paused&&
                        current.decodedFrames>priorFrames&&p.video.muted;
                }
            }
        };
    }""")
    try:
        page.wait_for_function("""() => players.some(p => p.c.id===priorRTC.c.id &&
            p!==priorRTC&&p.ready&&p.video.videoHeight===1520&&p.ice?.source==='tap'&&
            p.recentBufferMs!=null&&p.recentBufferMs<=800&&p.audioPackets>0&&
            p.video.muted===priorMuted&&!p.video.paused)""", timeout=24500)
        assert page.evaluate("""() => heldOriginal&&didProbe>=2&&priorRTC.dead&&
            !priorRTC.video.isConnected&&checkingLatency===null&&
            players.some(p=>p.c.id===priorRTC.c.id && p.recovery.bufferRetryAt>performance.now() &&
                p.recovery.bufferSwitches===1 && p.audioAdvancedAt>0 && !p.measuringDelay)""")
    finally:
        page.evaluate('sampleRTCBuffer=priorMeasure; void 0')
    print('PASS shared feed → measured lower-buffer peer with audio', flush=True)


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
    if origin == 'tap':
        page.wait_for_function("""() => {
            const p=players[0];
            return p?.ready && p.ice?.source==='tap' && p.video!==frozenVideo &&
                p.video.videoHeight===1520 && p.video.videoWidth===2688 &&
                !p.video.muted && !frozenVideo.isConnected && p.rtcRecoveryMs>0 &&
                frozenPeer.connectionState==='closed' && performance.now()-p.frameAt<500;
        }""", timeout=10000)
        check_tone(page,'shared recovery without playlist')
        assert not hls and offers == ['tap'], (offers,hls)
        assert writer.proc.pid == pid and writer.proc.poll() is None
        print('PASS presentation stall → shared 1520p with Opus, gap (ms)',
              page.evaluate('players[0].rtcRecoveryMs'), flush=True)
        return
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
