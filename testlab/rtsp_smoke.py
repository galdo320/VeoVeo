"""Loopback RTSP → FFmpeg → recorder, motion worker and authenticated web API.

Run from the project root with `python3 -m testlab.rtsp_smoke` (POSIX, FFmpeg
with x264, NumPy). Add --serve to keep the disposable lab open for a browser.
The simulator and the HTTP server bind IPv4 loopback only. No external camera,
NAS credentials, pre-existing database, fixed port or system service is used.
"""
import argparse
from contextlib import contextmanager, ExitStack
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
from unittest.mock import patch

from nvr import api, common as C
from testlab import fakecam


HOST = '127.0.0.1'
PROJECT = Path(__file__).resolve().parents[1]


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def source(root, width, fps):
    """A box appears for three seconds in each nine-second cycle."""
    path = root / f'{width}.h264'
    graph = (f'color=c=0x284362:s=640x360:r={fps},drawgrid=w=40:h=40:t=2:c=0x32506B,'
             "drawbox=x=220:y=100:w=200:h=160:c=0xF5AD44:t=fill:enable='between(t,2,5)',"
             f'scale={width}:{1520 if width == 2688 else -2},setsar=1')
    subprocess.run([C.FFMPEG, '-v', 'error', '-nostdin', '-f', 'lavfi', '-i', graph, '-t', '9',
                    '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p',
                    '-threads', '1', '-g', str(fps), '-bf', '0', '-f', 'h264', str(path)], check=True)
    return fakecam.Stream(path, fps)


def start_server(stack, server):
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    stack.callback(server.server_close)
    stack.callback(thread.join)
    stack.callback(server.shutdown)
    return server.server_address[1]


def stop_worker(proc):
    # Only the private process group created for this test, including FFmpeg
    # children on macOS, where Linux parent-death notifications are unavailable.
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=5)
    except ProcessLookupError:
        proc.wait()
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()


class Lab:
    def __init__(self, port, password):
        self.port = port
        self.password = password
        self.url = f'http://{HOST}:{port}'
        self.cookie = ''

    def request(self, path, body=None, method=None, raw=False, headers=None):
        conn = HTTPConnection(HOST, self.port, timeout=45)
        try:
            conn.request(method or ('POST' if body is not None else 'GET'), path,
                         json.dumps(body) if body is not None else None,
                         {'Cookie': self.cookie, 'Content-Type': 'application/json', **(headers or {})})
            res = conn.getresponse()
            payload = res.read()
            if res.status not in (200, 206):
                raise AssertionError(f'{path}: HTTP {res.status} {payload[:240]!r}')
            if res.getheader('Set-Cookie'):
                self.cookie = res.getheader('Set-Cookie').split(';')[0]
            return payload if raw else json.loads(payload)
        finally:
            conn.close()

    def check(self, root, widths):
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            state = self.request('/api/state')
            cam = state['cameras'][0]
            events = self.request('/api/events')
            tl = self.request(f"/api/timeline?cam=gate&start=1&end={state['now']}")
            recorded = [event for event in events if event['thumb'] and
                        any(a <= event['start_ms'] < b - 1000 for a, b in tl['segments'])]
            if cam['recording'] and all(cam['live'].values()) and recorded:
                break
            time.sleep(.5)
        else:
            raise AssertionError(f'Media timeout. Camera {cam}, events {events}, timeline {tl}')
        for name, width in widths.items():
            base = f'/live/gate/{name}/'
            playlist = self.request(base + 'index.m3u8', raw=True).decode()
            chunk = [line for line in playlist.splitlines() if line.endswith('.m4s')][-1]
            part = root / f'{name}.mp4'
            part.write_bytes(self.request(base + 'init.mp4', raw=True) + self.request(base + chunk, raw=True))
            require(C.stream_info(str(part))['width'] == width, f'Incorrect {name} stream width')
        event = recorded[0]
        require(self.request('/api/snapshot/gate.jpg', raw=True).startswith(b'\xff\xd8'), 'Invalid snapshot JPEG')
        require(self.request(f"/api/thumb/{event['id']}.jpg", raw=True).startswith(b'\xff\xd8'), 'Invalid motion JPEG')
        path = f"/api/clip.mp4?cam=gate&start={event['start_ms']}&dur=3000"
        clip = root / 'event.mp4'
        clip.write_bytes(self.request(path, raw=True))
        require(self.request(path, raw=True, headers={'Range': 'bytes=4-7'}) == b'ftyp', 'Invalid MP4 byte range')
        require(C.stream_info(str(clip))['width'] == widths['main'], 'Invalid clip resolution')
        subprocess.run([C.FFMPEG, '-v', 'error', '-xerror', '-i', str(clip), '-f', 'null', '-'], check=True)
        print(f"PASS · HLS main and secondary widths {list(widths.values())}, snapshot, motion JPEG, timeline, decoded MP4 and byte range. "
              f"Indexed segments: {state['storage']['segments']}, events: {len(events)}.", flush=True)


@contextmanager
def camera_lab(port=0, *, full_size=False):
    """Yield a ready lab with .url, .password and authenticated .request()."""
    with ExitStack() as stack:
        root = Path(stack.enter_context(TemporaryDirectory(prefix='veoveo-test-')))
        recordings = root / 'recordings'
        recordings.mkdir()
        live = root / 'live'
        widths = dict(main=2688, sub=640) if full_size else dict(main=640, sub=320)
        streams = {name:source(root, width, 20 if full_size else 15 if name=='main' else 8)
                   for name, width in widths.items()}
        server = fakecam.Server((HOST, 0), fakecam.Handler)
        server.cam = fakecam.Cam(streams, 4)
        server.epoch = time.time()
        rtsp = f'rtsp://{HOST}:{start_server(stack, server)}'
        data = root / 'config'
        stack.enter_context(patch.multiple(C, DATA_DIR=str(data), LIVE_DIR=str(live), CACHE_DIR=str(live / 'cache'),
                                           DB_PATH=str(data / 'veoveo.db'), KEY_PATH=str(data / 'secret.key'),
                                           SEGMENT_SECONDS=4, ALLOWED_ROOTS=[str(recordings)], _local=threading.local(),
                                           DEFAULTS={**C.DEFAULTS, 'root': str(recordings)}))
        stack.enter_context(patch.multiple(api, SESSIONS={}, WEB_DIR=str(PROJECT / 'web')))
        db = C.init_db()
        stack.callback(db.close)
        password = secrets.token_urlsafe(15)
        with patch.dict(os.environ, NVR_PASSWORD=password):
            api.bootstrap_user()
        http = start_server(stack, ThreadingHTTPServer((HOST, port), api.Handler))
        lab = Lab(http, password)
        lab.rtsp = rtsp
        lab.request('/api/login', {'user': 'admin', 'password': password})
        form = {'name': 'Gate', 'url_main': rtsp + '/main', 'url_sub': rtsp + '/sub'}
        result = lab.request('/api/cameras/test', form)
        if not result.get('ok'):
            raise AssertionError(f'RTSP test failed: {result}')
        require(lab.request('/api/cameras', form)['id'] == 'gate', 'Could not add test camera')
        lab.request('/api/cameras/gate', {'min_duration': 1, 'cooldown': 0}, method='PATCH')
        env = {k: v for k, v in os.environ.items() if not k.startswith('NVR_')}
        env.update(NVR_DATA=str(data), NVR_LIVE=str(live), NVR_ROOTS=str(recordings), NVR_SEGMENT_SECONDS='4',
                   NVR_FFMPEG=C.FFMPEG, NVR_FFPROBE=C.FFPROBE)
        for role in ('recorder', 'motion'):
            proc = subprocess.Popen([sys.executable, '-m', 'nvr.main', role], cwd=PROJECT, env=env,
                                    start_new_session=True)
            stack.callback(stop_worker, proc)
        lab.check(root, widths)
        yield lab


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', default=0, type=int)
    parser.add_argument('--serve', action='store_true')
    args = parser.parse_args()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        with camera_lab(args.port) as lab:
            if args.serve:
                print(f'{lab.url} · admin · temporary test password {lab.password} · Ctrl+C to stop', flush=True)
                threading.Event().wait()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
