"""On-demand WebRTC for the configured main camera feed, via loopback WHEP."""
from contextlib import closing
from http.client import HTTPConnection, HTTPException
import os
import re
import secrets
import stat
import subprocess
import threading
import time
from urllib.parse import urlsplit

from . import common as C, record_health
from .live_tap import tap_path
from .record import end_process, fresh_playlist

SIGNAL_PORT = 18889
PUBLISH_PORT = 18554
LEASE = 25
MAX_CAMERAS = 9
MAX_VIEWERS = 32
# The default publisher lives at cid. While it still serves direct viewers,
# a parallel recorder retry uses (cid, 'recorder') and counts toward the cap.
_pool = {}
_lock = threading.Lock()


def enabled():
    return os.environ.get('VEO_WEBRTC') == '1'


def _exchange(method, path, sdp=None):
    # No redirects, proxies, or network destinations from the browser.
    timeout = .5 if method == 'DELETE' else 3
    with closing(HTTPConnection('127.0.0.1', SIGNAL_PORT, timeout=timeout)) as client:
        client.request(method, path, sdp, {'Content-Type': 'application/sdp'})
        res = client.getresponse()
        return res.status, res.getheader('Location', ''), res.read(65537)


def _drop(path):
    if not path:
        return True
    for _ in range(2):
        try:
            status, _, _ = _exchange('DELETE', path)
            if 200 <= status < 300 or status in (404, 410):
                return True
        except (HTTPException, OSError):
            continue
    return False


def _active(session):
    return (isinstance(session, dict) and not session.get('revoked') and
            session.get('expires', float('inf')) > time.time())


def _offer(text):
    if not isinstance(text, str) or len(text) > 49152 or not text.startswith('v=0'):
        return None
    # Receive only. The browser initiates the ICE checks to our LAN socket.
    lines = [s for s in text.splitlines() if not s.startswith(('a=candidate:', 'a=end-of-candidates'))]
    media = [s.split(' ', 1)[0] for s in lines if s.startswith('m=')]
    if sorted(media) not in (['m=video'], ['m=audio', 'm=video']) or lines.count('a=recvonly') != len(media):
        return None
    if any(s in ('a=sendrecv','a=sendonly') for s in lines):
        return None
    return ('\r\n'.join(lines)+'\r\n').encode()


def _command(row, path):
    source, _ = C.cam_urls(row)
    if not source.startswith(('rtsp://', 'rtsps://')):
        raise ValueError('No RTSP source')
    return _publish(C.input_args(source), path, row['audio'] and row['audio_codec'])


def _tap_input(cid):
    """Join the recorder at its next live keyframe, before HLS segmentation."""
    if not C.SAFE_ID.fullmatch(cid):
        return None
    path = tap_path(cid)
    try:
        if not stat.S_ISSOCK(os.lstat(path).st_mode):
            return None
    except OSError:
        return None
    # Keep the first complete GOP. Discarding probe packets with nobuffer
    # costs a second keyframe on cameras with long GOPs. The live producer
    # already supplies the clock, so this input must never be paced with -re.
    return ['-nostdin', '-protocol_whitelist', 'unix', '-timeout', '4000',
            '-analyzeduration', '250000', '-probesize', '2097152',
            '-f', 'mpegts', '-i', 'unix:' + path]


def _preview_input(cid):
    # The recorder atomically publishes this rolling playlist and its TS
    # fragments in RAM. Never read an archive or an address from the viewer.
    if not C.SAFE_ID.fullmatch(cid) or not fresh_playlist(cid, 'picture'):
        return None
    path = os.path.join(C.live_dir(cid, 'picture'), 'index.m3u8')
    return ['-nostdin', '-protocol_whitelist', 'file', '-analyzeduration', '2500000',
            '-probesize', '4096000', '-live_start_index', '-1', '-re', '-f', 'hls', '-i', path]


# With the recorder's arrival clock, a burst of packets can look like a
# series of near-zero frame intervals followed by a long hold. The tap's
# MPEG-TS demuxer recovers nominal frame durations from the H.264 stream.
# Predict one frame ahead, then follow 1/16 of the error to track slow
# drift. Re-anchor on real gaps or absent timing. The tap evaluates the
# arrival clock separately for PTS and DTS. Ignore sub-millisecond
# differences while preserving actual reordered pictures.
_TAP_CLOCK = (
    "if(gt(N,0)*lte(abs(PTS-DTS),0.0005/TB)*gt(PREV_OUTDURATION,0)*"
    "lte(abs(DTS-PREV_OUTDTS-PREV_OUTDURATION),min(0.15/TB,8*PREV_OUTDURATION)),"
    "TS+15*(PREV_OUTDTS+PREV_OUTDURATION-DTS)/16,TS)"
)


def _publish(args, path, audio, *, arrival_clock=False):
    cmd = [C.FFMPEG, '-hide_banner', '-loglevel', 'error'] + args
    filters = 'h264_mp4toannexb,dump_extra=freq=keyframe'
    if arrival_clock:
        # Keep the filter's time base consistent with the 90 kHz MPEG-TS
        # packet durations even when FFmpeg selects the camera frame rate.
        cmd += ['-time_base:v', '1:90000']
        filters += f",setts=pts='{_TAP_CLOCK}':dts='{_TAP_CLOCK}'"
    cmd += ['-map','0:v:0','-c:v','copy','-bsf:v',filters]
    if audio:
        cmd += ['-map','0:a:0?', '-c:a','libopus','-ar','48000','-ac','2','-b:a','64k',
                '-application','lowdelay','-frame_duration','20']
        if arrival_clock:
            # Keep Opus on its sample clock through short AAC arrival bursts.
            cmd += ['-af', 'aresample=48000:async=4800:min_hard_comp=0.18:comp_duration=1']
    else:
        cmd += ['-an']
    # Do not queue multiple video frames behind the next audio block.
    # This applies only to the local publisher fed by the live tap.
    return cmd + ['-f','rtsp','-rtsp_transport','tcp','-muxdelay','0.01' if arrival_clock else '0.05',
                  '-max_interleave_delta','10000' if arrival_clock else '100000','-flush_packets','1',
                  f'rtsp://127.0.0.1:{PUBLISH_PORT}/{path}']


class Source(threading.Thread):
    """Share a publisher and allow one startup recovery from the live preview."""
    def __init__(self, row, slot, preview=None, *, tap_only=None):
        super().__init__(daemon=True)
        self.cid = row['id']
        self.slot = slot
        self.path = 'veo_' + secrets.token_hex(12)
        self.viewers = {}
        self.audio = bool(row['audio'] and row['audio_codec'])
        # All viewers share the recorder input when available, including
        # across container boundaries. Older workers still support RTSP.
        self.tap_only = tap_only is not None
        tap = None if preview else tap_only or _tap_input(self.cid)
        if not tap and not preview and record_health.reserving_input(self.cid):
            # A missing socket is expected while the writer restarts. Connecting
            # directly now could take the camera's last available RTSP session.
            preview = _preview_input(self.cid)
            if not preview:
                raise ValueError('Writer recovering')
        self.origin = 'recorder' if preview else 'tap' if tap else 'camera'
        self.established = False
        self.done = threading.Event()
        self.ready = threading.Event()
        self.error = 'publisher_unavailable'
        self.proc = None
        args = preview or tap
        if args:
            self.command = _publish(args, self.path, self.audio, arrival_clock=bool(tap))
        else:
            self.command = _command(row, self.path)

    def retire(self):
        # Under _lock. Preserve the remaining viewers, WHEP path and process
        # when a parallel recorder feed becomes the only publisher.
        self.done.set()
        if _pool.get(self.slot) is self:
            del _pool[self.slot]
            if self.slot == self.cid:
                other = _pool.pop((self.cid, 'recorder'), None)
                if other:
                    other.slot = self.cid
                    _pool[self.cid] = other

    def _launch(self, command):
        # On Linux nvr.child ties the process to the thread that spawned it.
        # Only this source's own thread may launch either publisher. An HTTP
        # thread can disappear as soon as its connection is closed.
        try:
            self.proc = C.spawn(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        except (OSError, ValueError, subprocess.SubprocessError):
            return False

    def _publishing(self):
        if self.origin == 'camera' and record_health.reserving_input(self.cid):
            # Release a secondary connection even if its viewer is still
            # healthy. Readers of the local socket/playlist cost no RTSP slot.
            self.error = 'media_unavailable'
            return False
        # Never replace a working publisher or restart one after it has served a viewer.
        with _lock:
            if self.done.is_set() or not self.viewers or _pool.get(self.slot) is not self:
                self.retire()
                return False
            if self.proc.poll() is None:
                return True
            if self.established or self.tap_only or self.origin == 'recorder' or (self.cid, 'recorder') in _pool:
                return False
            args = _preview_input(self.cid)
            if not args:
                return False
            self.origin = 'recorder'
        return self._launch(_publish(args, self.path, self.audio)) and self.proc.poll() is None

    def run(self):
        try:
            if self.done.is_set() or not self._launch(self.command):
                self.error = 'source_unavailable'
                return
            self.command = None
            while self._publishing():
                self.ready.set()
                # Retire a dead local tap before a viewer requests a
                # recovery picture for it. Other sources keep their cadence.
                if self.done.wait(.125 if self.origin == 'tap' else .5):
                    break
                old = []
                with _lock:
                    for key, (owner, end, uri) in list(self.viewers.items()):
                        if time.monotonic() >= end or not _active(owner):
                            old.append(uri)
                            del self.viewers[key]
                    if not self.viewers:
                        self.done.set()
                for uri in old:
                    if not _drop(uri):
                        # Do not leave a revoked viewer on a shared publisher
                        # when the local media service cannot confirm DELETE.
                        self.done.set()
                        break
        finally:
            C.close_db()
            with _lock:
                self.retire()
                paths = [uri for _, _, uri in self.viewers.values()]
                self.viewers.clear()
            self.ready.set()  # Release pending offers even on startup failure.
            end_process(self.proc)
            for uri in paths:
                if not _drop(uri):
                    break  # The publisher has already stopped.

    def connect(self, key, offer):
        path = '/' + self.path + '/whep'
        deadline = time.monotonic()+5
        if not self.ready.wait(5):
            return 'publisher_unavailable'
        while time.monotonic()<deadline:
            if self.done.is_set():
                return self.error
            status, location, answer = _exchange('POST', path, offer)
            if status in (404, 503):
                self.done.wait(.18)
                continue
            if status != 201 or not answer.startswith(b'v=0') or len(answer)>65536:
                return 'signaling_failed'
            # MediaMTX versions return a relative or absolute resource path.
            uri = urlsplit(location).path
            if not re.fullmatch(re.escape(path)+r'/[a-zA-Z0-9_-]{8,128}', uri):
                break
            with _lock:
                # The exchange ran outside the lock. A logout, timeout or
                # account change during the POST takes precedence.
                lease = self.viewers.get(key)
                if (lease and lease[1] > time.monotonic() and _active(lease[0])
                        and not self.done.is_set()):
                    session = lease[0]
                    self.viewers[key] = (session, time.monotonic()+LEASE, uri)
                    self.established = True
                    return {'ok': True, 'answer': answer.decode(), 'viewer': key, 'source': self.origin}
            if not _drop(uri):
                self.done.set()
            break
        return 'media_unavailable'


def _renew(cid, key, session, release):
    if not isinstance(key, str):
        return False
    with _lock:
        src = next((s for s in _pool.values() if s.cid == cid and key in s.viewers), None)
        viewer = src and src.viewers.get(key)
        if not viewer or viewer[0] is not session or src.done.is_set():
            return False
        if not release and _active(session) and viewer[1] > time.monotonic():
            src.viewers[key] = (session, time.monotonic()+LEASE, viewer[2])
            return True
        del src.viewers[key]
        if not src.viewers and (cid, 'recorder') in _pool:
            src.retire()
    if not _drop(viewer[2]):
        src.done.set()
    return release


def request(cid, session, data):
    if not enabled() or not session:
        return 503, 'unavailable'
    action = data.get('action')
    if action in ('renew','close'):
        if _renew(cid, data.get('viewer'), session, action=='close'):
            return 200, {'ok':True}
        return 404, 'ended'
    offer = _offer(data.get('offer'))
    if action!='offer' or not offer:
        return 400, 'invalid_offer'
    key = secrets.token_urlsafe(18)
    with _lock:
        if not _active(session):
            return 401, 'ended'
        row = C.db().execute('SELECT * FROM cameras WHERE id=? AND enabled=1', (cid,)).fetchone()
        if not row or (row['video_codec'] or '').lower() not in ('h264','avc'):
            return 409, 'unsupported'
        if sum(len(s.viewers) for s in _pool.values()) >= MAX_VIEWERS:
            return 503, 'busy'
        recorder = data.get('source') == 'recorder'
        probing = data.get('source') == 'tap'
        slot = cid
        src = _pool.get(cid)
        if src and src.done.is_set():
            src.retire()
            src = _pool.get(cid)
        # A background handoff must never open another RTSP connection to a
        # camera or start a second copy of the same segmented fallback.
        tap = _tap_input(cid) if probing else None
        if probing and (not tap or (src and src.origin == 'camera')):
            return 503, 'media_unavailable'
        if (not recorder and src and src.origin == 'recorder' and
                (tap or _tap_input(cid)) and (not src.viewers or len(_pool) < MAX_CAMERAS)):
            # A reconnect or a new tab should rejoin the live feed even if
            # another viewer still needs the slower segment-based fallback.
            if src.viewers:
                src.slot = (cid, 'recorder')
                _pool[src.slot] = _pool.pop(cid)
            else:
                src.retire()
            src = None
        if probing and src and src.origin != 'tap':
            return 503, 'busy'
        if recorder and not src:
            src = _pool.get((cid, 'recorder'))
        if recorder and src and src.origin != 'recorder':
            # A stalled browser must never get the same direct publisher
            # back. Leave it running only for the viewers still using it.
            if src.viewers:
                slot = (cid, 'recorder')
            else:
                src.retire()
            src = _pool.get(slot)
        if not src or src.done.is_set():
            if sum(not s.done.is_set() for s in _pool.values()) >= MAX_CAMERAS:
                return 503, 'busy'
            try:
                preview = None
                if recorder:
                    preview = _preview_input(cid)
                    if not preview:
                        return 503, 'media_unavailable'
                src = Source(row, slot, preview, tap_only=tap)
            except (OSError, ValueError, subprocess.SubprocessError):
                return 503, 'source_unavailable'
            _pool[slot] = src
            try:
                src.start()
            except RuntimeError:
                src.retire()
                return 503, 'source_unavailable'
        src.viewers[key] = (session, time.monotonic()+LEASE, None)
    try:
        result = src.connect(key, offer)
        if isinstance(result, dict) and (not probing or result['source'] == 'tap'):
            return 200, result
        if isinstance(result, dict):
            result = 'media_unavailable'
    except (OSError, ValueError, HTTPException):
        result = 'bridge_unavailable'
    _renew(cid, key, session, True)
    return 503, result


def stop_camera(cid):
    with _lock:
        for src in _pool.values():
            if src.cid == cid:
                src.done.set()


def logout(session):
    with _lock:
        if isinstance(session, dict):
            session['revoked'] = True
        for src in _pool.values():
            for key, (owner, _, uri) in list(src.viewers.items()):
                if owner is session:
                    src.viewers[key] = (owner, 0, uri)


def shutdown():
    with _lock:
        sources = list(_pool.values())
        for src in sources:
            src.done.set()
    for src in sources:
        src.join(timeout=5)
