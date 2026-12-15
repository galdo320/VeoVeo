"""On-demand WebRTC for the configured main camera feed, via loopback WHEP."""
from contextlib import closing
from http.client import HTTPConnection, HTTPException
import os
import re
import secrets
import subprocess
import threading
import time
from urllib.parse import urlsplit

from . import common as C
from .record import end_process, fresh_playlist

SIGNAL_PORT = 18889
PUBLISH_PORT = 18554
LEASE = 25
MAX_CAMERAS = 9
MAX_VIEWERS = 32
_pool = {}
_lock = threading.Lock()


def enabled():
    return os.environ.get('VEO_WEBRTC') == '1'


def _exchange(method, path, sdp=None):
    # No redirects, proxies, or network destinations from the browser.
    with closing(HTTPConnection('127.0.0.1', SIGNAL_PORT, timeout=3)) as client:
        client.request(method, path, sdp, {'Content-Type': 'application/sdp'})
        res = client.getresponse()
        return res.status, res.getheader('Location', ''), res.read(65537)


def _drop(path):
    if path:
        try:
            _exchange('DELETE', path)
        except (HTTPException, OSError):
            pass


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


def _preview_input(cid):
    # The recorder atomically publishes this rolling playlist and its TS
    # fragments in RAM. Never read an archive or an address from the viewer.
    if not C.SAFE_ID.fullmatch(cid) or not fresh_playlist(cid, 'picture'):
        return None
    path = os.path.join(C.live_dir(cid, 'picture'), 'index.m3u8')
    return ['-nostdin', '-protocol_whitelist', 'file', '-analyzeduration', '2500000',
            '-probesize', '4096000', '-live_start_index', '-1', '-re', '-f', 'hls', '-i', path]


def _publish(args, path, audio):
    cmd = [C.FFMPEG, '-hide_banner', '-loglevel', 'error'] + args
    cmd += ['-map','0:v:0','-c:v','copy']
    if audio:
        cmd += ['-map','0:a:0?', '-c:a','libopus','-ar','48000','-ac','2','-b:a','64k',
                '-application','lowdelay','-frame_duration','20']
    else:
        cmd += ['-an']
    return cmd + ['-f','rtsp','-rtsp_transport','tcp','-muxdelay','0.05',
                  f'rtsp://127.0.0.1:{PUBLISH_PORT}/{path}']


class Source(threading.Thread):
    """Share a publisher and allow one startup recovery from the live preview."""
    def __init__(self, row, preview=None):
        super().__init__(daemon=True)
        self.cid = row['id']
        self.path = 'veo_' + secrets.token_hex(12)
        self.viewers = {}
        self.audio = bool(row['audio'] and row['audio_codec'])
        self.origin = 'recorder' if preview else 'camera'
        self.established = False
        self.done = threading.Event()
        cmd = _publish(preview, self.path, self.audio) if preview else _command(row, self.path)
        self.proc = C.spawn(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def publishing(self):
        # Called by the reaper and any concurrent viewers. Never replace a
        # working publisher, or restart one after it has served a viewer.
        with _lock:
            if self.done.is_set() or not self.viewers or _pool.get(self.cid) is not self:
                return False
            if self.proc.poll() is None:
                return True
            if self.established or self.origin != 'camera':
                return False
            args = _preview_input(self.cid)
            if not args:
                return False
            self.origin = 'recorder'
            try:
                self.proc = C.spawn(_publish(args, self.path, self.audio),
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except (OSError, ValueError, subprocess.SubprocessError):
                return False
            return self.proc.poll() is None

    def run(self):
        try:
            while not self.done.wait(.5) and self.publishing():
                old = []
                with _lock:
                    for key, (_, end, uri) in list(self.viewers.items()):
                        if time.monotonic() >= end:
                            old.append(uri)
                            del self.viewers[key]
                    if not self.viewers:
                        self.done.set()
                for uri in old:
                    _drop(uri)
        finally:
            with _lock:
                self.done.set()
                if _pool.get(self.cid) is self:
                    del _pool[self.cid]
                paths = [uri for _, _, uri in self.viewers.values()]
                self.viewers.clear()
            end_process(self.proc)
            for uri in paths:
                _drop(uri)

    def connect(self, key, offer):
        path = '/' + self.path + '/whep'
        deadline = time.monotonic()+5
        while time.monotonic()<deadline:
            if not self.publishing():
                return 'publisher_unavailable'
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
                if key in self.viewers and not self.done.is_set():
                    session, _, _ = self.viewers[key]
                    self.viewers[key] = (session, time.monotonic()+LEASE, uri)
                    self.established = True
                    return {'ok': True, 'answer': answer.decode(), 'viewer': key, 'source': self.origin}
            _drop(uri)
            break
        return 'media_unavailable'


def _renew(cid, key, session, release):
    if not isinstance(key, str):
        return False
    with _lock:
        src = _pool.get(cid)
        viewer = src and src.viewers.get(key)
        if not viewer or viewer[0] is not session or src.done.is_set():
            return False
        if not release and viewer[1]>time.monotonic():
            src.viewers[key] = (session, time.monotonic()+LEASE, viewer[2])
            return True
        del src.viewers[key]
    _drop(viewer[2])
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
        row = C.db().execute('SELECT * FROM cameras WHERE id=? AND enabled=1', (cid,)).fetchone()
        if not row or (row['video_codec'] or '').lower() not in ('h264','avc'):
            return 409, 'unsupported'
        if sum(len(s.viewers) for s in _pool.values()) >= MAX_VIEWERS:
            return 503, 'busy'
        src = _pool.get(cid)
        # A browser can retry a direct feed immediately after closing its
        # last viewer. Do not reuse that idle source for a recorder request.
        if src and data.get('source') == 'recorder' and src.origin == 'camera' and not src.viewers:
            src.done.set()
        if not src or src.done.is_set():
            if len(_pool)>=MAX_CAMERAS:
                return 503, 'busy'
            try:
                preview = None
                if data.get('source') == 'recorder':
                    preview = _preview_input(cid)
                    if not preview:
                        return 503, 'media_unavailable'
                src = Source(row, preview)
            except (OSError, ValueError, subprocess.SubprocessError):
                return 503, 'source_unavailable'
            _pool[cid] = src
            src.start()
        src.viewers[key] = (session, time.monotonic()+LEASE, None)
    try:
        result = src.connect(key, offer)
        if isinstance(result, dict):
            return 200, result
    except (OSError, ValueError, HTTPException):
        result = 'bridge_unavailable'
    _renew(cid, key, session, True)
    return 503, result


def stop_camera(cid):
    with _lock:
        if cid in _pool:
            _pool[cid].done.set()


def logout(session):
    with _lock:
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
