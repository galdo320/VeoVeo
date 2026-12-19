"""Authenticated playback against an isolated index, without a server or cameras."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
import os
from pathlib import Path
import secrets
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from nvr import api, common as C, storage


class PlaybackTests(unittest.TestCase):
    start = 1700000000350
    empty = {'start_ms': None, 'end_ms': None}

    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        base = Path(temp)
        self.root = base / 'recordings'
        self.root.mkdir()
        self.enterContext(patch.multiple(C, DATA_DIR=temp, LIVE_DIR=str(base/'live'),
                                         CACHE_DIR=str(base/'cache'), DB_PATH=str(base/'index.db'),
                                         ALLOWED_ROOTS=[str(self.root)], _local=threading.local()))
        self.db = C.init_db()
        self.addCleanup(C.close_db)
        C.set_setting('root', self.root)
        self.cams = ('east', 'west', 'north', 'south')
        self.db.executemany('INSERT INTO cameras(id,name) VALUES(?,?)', [(c, c) for c in self.cams])
        sid = secrets.token_urlsafe(18)
        self.cookie = 'nvrsid=' + sid
        self.enterContext(patch.object(api, 'SESSIONS', {sid: {'user': 'viewer', 'expires': time.time()+60}}))

    def index(self, cam='east', offset=0, duration=60000, data=b'0123456789', legacy=False):
        stamp = self.start + offset
        # Local date/hour need not coincide with the UTC day of the request.
        folder = self.root / cam / '2023-11-15' / '02'
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / ('0000.mp4' if legacy else f'{stamp}-ffac448844564930-00000001.mp4')
        path.write_bytes(data)
        self.db.execute('INSERT INTO segments(cam,path,start_ms,dur_ms,size) VALUES (?,?,?,?,?)',
                        (cam, str(path), stamp, duration, len(data)))
        if not legacy:
            storage.remember_file(path)
        return path

    def request(self, cam='east', offset=0, *, media=False, query=None, auth=True, rng=None, head=False):
        handler = object.__new__(api.Handler)
        if query is None:
            query = f'cam={cam}&start={self.start + offset}'
        handler.path = ('/api/playback.mp4?' if media else '/api/playback?') + query
        handler.command = 'HEAD' if head else 'GET'
        handler.headers = {'Cookie': self.cookie} if auth else {}
        if rng:
            handler.headers['Range'] = rng
        handler.wfile = BytesIO()
        headers = {}
        handler.send_response = lambda code: setattr(handler, 'code', code)
        handler.send_header = headers.__setitem__
        handler.end_headers = lambda: None
        handler.do_GET()
        data = handler.wfile.getvalue()
        if data and headers.get('Content-Type') == 'application/json':
            data = json.loads(data)
        return handler.code, data, headers

    def test_four_cameras_seek_and_stream_while_export_busy(self):
        barrier = threading.Barrier(4, timeout=5)
        for cam in self.cams:
            self.index(cam, data=cam.encode() + b'-video')

        def read(cam):
            try:
                barrier.wait()
                self.assertEqual(self.request(cam, 34567)[:2],
                                 (200, {'start_ms': self.start, 'end_ms': self.start+60000}))
                barrier.wait()
                code, data, headers = self.request(cam, media=True, rng='bytes=0-3')
                self.assertEqual((code, data), (206, cam[:4].encode()))
                self.assertEqual(headers['Content-Range'], f'bytes 0-3/{len(cam)+6}')
                self.assertEqual(headers['Content-Type'], 'video/mp4')
                self.assertEqual(headers['Accept-Ranges'], 'bytes')
                self.assertIn('no-store', headers['Cache-Control'])
            finally:
                C.close_db()

        with patch.object(api, 'build_clip', side_effect=AssertionError('unexpected remux')), \
                ThreadPoolExecutor(max_workers=4) as pool, api._clip_lock:
            tasks = [pool.submit(read, cam) for cam in self.cams]
            for task in tasks:
                task.result(timeout=10)
        self.assertEqual(list(Path(C.CACHE_DIR).iterdir()), [])

    def test_utc_midnight_legacy_and_exact_range_identity(self):
        midnight = self.start // 86400000 * 86400000
        offset = midnight - 30000 - self.start
        self.index(offset=offset, legacy=True)
        self.assertEqual(self.request(offset=offset+59999)[:2],
                         (200, {'start_ms': midnight-30000, 'end_ms': midnight+30000}))
        self.assertEqual(self.request(offset=offset+60000)[:2], (200, self.empty))
        self.assertEqual(self.request(offset=offset+1, media=True)[0], 404)
        self.assertEqual(self.request(offset=offset, media=True, rng='bytes=0-1')[:2], (206, b'01'))
        self.assertEqual(self.request(offset=offset, media=True, rng='bytes=-3')[:2], (206, b'789'))
        self.assertEqual(self.request(offset=offset, media=True, rng='bytes=10-')[0], 416)
        code, data, headers = self.request(offset=offset, media=True, head=True)
        self.assertEqual((code, data, headers['Content-Length']), (200, b'', '10'))

    def test_gaps_and_overlaps_report_true_segment_bounds(self):
        self.index()
        self.index(offset=62500)
        self.index(offset=63000, duration=1000)
        second = {'start_ms': self.start+62500, 'end_ms': self.start+122500}
        self.assertEqual(self.request(offset=60000)[:2], (200, second))
        self.assertEqual(self.request(offset=60000, media=True)[0], 404)
        self.assertEqual(self.request(offset=63000)[1]['start_ms'], self.start+63000)
        self.assertEqual(self.request(offset=64000)[:2], (200, second))
        self.assertEqual(self.request(offset=-2501)[:2], (200, self.empty))
        self.assertEqual(self.request(offset=122500)[:2], (200, self.empty))
        self.assertEqual(self.request('west')[:2], (200, self.empty))

    def test_authentication_and_invalid_input(self):
        self.index()
        for media in (False, True):
            self.assertEqual(self.request(media=media, auth=False)[0], 401)
            self.assertEqual(self.request(media=media, auth=False, head=True)[0], 401)
            for query in ('cam=east', 'start=1', 'cam=../east&start=1', 'cam=east&start=0',
                          'cam=east&start=1.2', 'cam=east&start=' + '9'*100,
                          'cam=east&start=1&start=2', 'cam=east&start=1&path=ignored',
                          f'cam=east&start={C.now_ms()+60000}'):
                with self.subTest(query=query, media=media):
                    self.assertEqual(self.request(query=query, media=media)[0], 400)
        self.db.execute("DELETE FROM cameras WHERE id='east'")
        self.assertEqual(self.request(media=True)[0], 404)

    def test_revoking_session_stops_the_open_stream(self):
        self.index()
        stream = api.Handler.stream_file

        def revoke(handler, *args):
            with patch.object(api, '_session_epoch', api._session_epoch+1):
                stream(handler, *args)
                self.assertTrue(handler.close_connection)

        with patch.object(api.Handler, 'stream_file', revoke):
            self.assertEqual(self.request(media=True)[1], b'')

    def test_unsafe_or_missing_storage_is_not_a_gap(self):
        path = self.index()

        def unavailable():
            for media in (False, True):
                code, body, headers = self.request(media=media)
                self.assertEqual(code, 503)
                self.assertNotIn(str(self.root), str((body, headers)))

        for wrong in (str(path).replace('/east/', '/west/'), str(path)+'.part', str(self.root.parent/'outside.mp4')):
            self.db.execute('UPDATE segments SET path=?', (wrong,))
            unavailable()
        self.db.execute('UPDATE segments SET path=?', (str(path),))
        moved = path.parent.with_name('moved')
        path.parent.rename(moved)
        path.parent.symlink_to(moved, target_is_directory=True)
        unavailable()
        path.parent.unlink()
        moved.rename(path.parent)
        link = path.with_suffix('.link')
        os.link(path, link)
        unavailable()
        link.unlink()
        path.rename(link)
        path.symlink_to(link)
        unavailable()
        path.unlink()
        unavailable()
        path.write_bytes(b'short')
        unavailable()
        path.write_bytes(b'0123456789')
        unavailable()  # Same size, replaced inode.
        self.root.rename(self.root.with_name('offline'))
        self.assertEqual(self.request('west')[0], 503)

    def test_open_descriptor_survives_retention_without_serving_replacement(self):
        path = self.index()
        stream = api.Handler.stream_file

        def evict(handler, *args):
            path.unlink()
            self.db.execute('DELETE FROM segments')
            self.index(offset=500, data=b'other video')
            return stream(handler, *args)

        with patch.object(api.Handler, 'stream_file', evict):
            self.assertEqual(self.request(media=True)[:2], (200, b'0123456789'))
        self.assertEqual(self.request(media=True)[0], 404)


if __name__ == '__main__':
    unittest.main()
