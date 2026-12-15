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
from .record import end_process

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
    cmd = [C.FFMPEG, '-hide_banner','-loglevel','error'] + C.input_args(source)
    cmd += ['-map','0:v:0','-c:v','copy']
    if row['audio'] and row['audio_codec']:
        cmd += ['-map','0:a:0?', '-c:a','libopus','-ar','48000','-ac','2','-b:a','64k',
                '-application','lowdelay','-frame_duration','20']
    else:
        cmd += ['-an']
    return cmd + ['-f','rtsp','-rtsp_transport','tcp','-muxdelay','0.05',
                  f'rtsp://127.0.0.1:{PUBLISH_PORT}/{path}']


class Source(threading.Thread):
    """One extra camera reader per watched main stream, shared by all tabs."""
    def __init__(self, row):
        super().__init__(daemon=True)
        self.cid = row['id']
        self.path = 'veo_' + secrets.token_hex(12)
        self.viewers = {}
        self.done = threading.Event()
        self.proc = C.spawn(_command(row, self.path), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def run(self):
        try:
            while not self.done.wait(.5) and self.proc.poll() is None:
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
        while time.monotonic()<deadline and not self.done.is_set() and self.proc.poll() is None:
            status, location, answer = _exchange('POST', path, offer)
            if status in (404, 503):
                self.done.wait(.18)
                continue
            if status != 201 or not answer.startswith(b'v=0') or len(answer)>65536:
                break
            # MediaMTX versions return a relative or absolute resource path.
            uri = urlsplit(location).path
            if not re.fullmatch(re.escape(path)+r'/[a-zA-Z0-9_-]{8,128}', uri):
                break
            with _lock:
                if key in self.viewers and not self.done.is_set():
                    session, _, _ = self.viewers[key]
                    self.viewers[key] = (session, time.monotonic()+LEASE, uri)
                    return {'ok': True, 'answer': answer.decode(), 'viewer': key}
            _drop(uri)
            break
        return None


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
        if not src or src.done.is_set():
            if len(_pool)>=MAX_CAMERAS:
                return 503, 'busy'
            try:
                src = Source(row)
            except (OSError, ValueError, subprocess.SubprocessError):
                return 503, 'source_unavailable'
            _pool[cid] = src
            src.start()
        src.viewers[key] = (session, time.monotonic()+LEASE, None)
    try:
        result = src.connect(key, offer)
        if result:
            return 200, result
    except (OSError, ValueError, HTTPException):
        pass
    _renew(cid, key, session, True)
    return 503, 'bridge_unavailable'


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
