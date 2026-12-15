"""Offline timeline checks against an isolated index, with real MP4 decoding."""
from collections import OrderedDict
from io import BytesIO
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from nvr import common as C, filmstrip, storage


class Response:
    command = 'GET'

    def __init__(self):
        self.wfile = BytesIO()
        self.headers = {}

    def send_response(self, code):
        self.code = code

    def send_header(self, name, value):
        self.headers[name] = value

    def end_headers(self):
        pass

    def send_error_json(self, code, message):
        self.code = code
        self.message = message


class FilmstripTests(unittest.TestCase):
    start = 1700000000350

    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        base = Path(temp)
        self.root = base / 'recordings'
        self.folder = self.root / 'gate' / '2023-11-14' / '18'
        self.folder.mkdir(parents=True)
        self.path = self.folder / '1700000000350-ffac448844564930-00000001.mp4'
        self.enterContext(patch.multiple(C, DATA_DIR=temp, LIVE_DIR=str(base/'live'),
                                         CACHE_DIR=str(base/'cache'), DB_PATH=str(base/'test.db'),
                                         KEY_PATH=str(base/'test.key'), _local=threading.local(),
                                         ALLOWED_ROOTS=[str(self.root)]))
        self.enterContext(patch.multiple(filmstrip, _cache=OrderedDict(), _next_start=0))
        self.db = C.init_db()
        self.addCleanup(C.close_db)
        C.set_setting('root', self.root)
        self.db.execute("INSERT INTO cameras(id,name) VALUES ('gate','Gate'),('door','Door')")

    def index(self, data=b'placeholder'):
        if data:
            self.path.write_bytes(data)
        self.db.execute("INSERT INTO segments(cam,path,start_ms,dur_ms,size) VALUES ('gate',?,?,4000,?)",
                        (str(self.path), self.start, self.path.stat().st_size))
        storage.remember_file(self.path)

    def request(self, offset=0, cam='gate', extra=None):
        response = Response()
        filmstrip.serve(response, {'cam': [cam], 'at': [str(self.start + offset)], **(extra or {})})
        return response

    @unittest.skipUnless(shutil.which(C.FFMPEG), 'FFmpeg required')
    def test_seek_decodes_actual_frames_from_fragmented_mp4(self):
        subprocess.run([C.FFMPEG, '-v', 'error', '-nostdin', '-f', 'lavfi', '-i',
                        "color=c=red:s=640x360:r=12,drawbox=color=blue:t=fill:enable='gte(t,2)'",
                        '-t', '4', '-c:v', 'libx264', '-preset', 'ultrafast', '-g', '12',
                        '-movflags', '+frag_keyframe+empty_moov+default_base_moof', str(self.path)],
                       check=True, timeout=15)
        self.index(data=None)
        with patch.object(filmstrip, '_INTERVAL', 0):
            for offset, dominant, at in [(100, 0, self.start), (3050, 2, self.start+2650)]:
                result = self.request(offset)
                self.assertEqual(result.code, 200)
                self.assertEqual(result.headers['Content-Type'], 'image/jpeg')
                self.assertEqual(result.headers['X-Frame-Time'], str(at))
                self.assertIn('no-store', result.headers['Cache-Control'])
                raw = result.wfile.getvalue()
                self.assertLessEqual(len(raw), filmstrip._MAX_BYTES)
                self.assertEqual(str(len(raw)), result.headers['Content-Length'])
                rgb = subprocess.run([C.FFMPEG, '-v', 'error', '-i', 'pipe:0', '-pix_fmt', 'rgb24',
                                      '-f', 'rawvideo', 'pipe:1'], input=raw, stdout=subprocess.PIPE,
                                     check=True, timeout=10).stdout
                self.assertEqual(len(rgb), 320*180*3)
                self.assertGreater(rgb[dominant], 220)
                self.assertLess(rgb[2-dominant], 35)
        self.assertEqual(list((Path(C.CACHE_DIR)).iterdir()), [])

    def test_only_indexed_time_on_configured_camera(self):
        self.index()
        with patch.object(filmstrip, '_decode') as decode:
            for invalid in ({'path': [str(self.path)]}, {'at': ['0.1']}, {'at': ['0'*20]},
                            {'at': ['123', '456']}, {'cam': ['../gate']}):
                self.assertEqual(self.request(extra=invalid).code, 400)
            for offset in (-1, 4000, 5000):
                self.assertEqual(self.request(offset).code, 404)
            self.assertEqual(self.request(cam='door').code, 404)
            self.db.execute("DELETE FROM cameras WHERE id='gate'")
            self.assertEqual(self.request().code, 404)
            decode.assert_not_called()

    def test_gaps_and_boundary_rounding(self):
        self.index()
        self.db.execute("INSERT INTO gaps(cam,start_ms,end_ms) VALUES ('gate',?,?)",
                        (self.start, self.start+3000))
        with patch.object(filmstrip, '_decode', return_value=b'x') as decode:
            self.assertEqual(self.request(2900).code, 404)
            decode.assert_not_called()
            self.assertEqual(self.request(3010).code, 200)
            self.assertEqual(decode.call_args.args[1], 3000)
            self.db.execute("UPDATE gaps SET end_ms=NULL")
            self.assertEqual(self.request(3010).code, 404)

    def test_no_other_folder_symlinks_or_changed_files(self):
        self.index()
        with patch.object(filmstrip, '_decode') as decode:
            for wrong in (str(self.path).replace('/gate/', '/door/'), str(self.path)+'.part',
                          str(self.root.parent/'other.mp4'), 'rtsp://example.invalid/secret'):
                self.db.execute('UPDATE segments SET path=?', (wrong,))
                self.assertEqual(self.request().code, 404)
            self.db.execute('UPDATE segments SET path=?', (str(self.path),))
            moved = self.folder.with_name('moved')
            self.folder.rename(moved)
            self.folder.symlink_to(moved, target_is_directory=True)
            self.assertNotEqual(self.request().code, 200)
            self.folder.unlink()
            moved.rename(self.folder)
            os.link(self.path, self.folder / 'second.mp4')
            self.assertEqual(self.request().code, 404)
            self.path.unlink()
            self.path.write_bytes(b'new contents')
            self.assertEqual(self.request().code, 404)
            decode.assert_not_called()

    def test_cached_hits_still_verify_index_and_file(self):
        self.index()
        with patch.object(filmstrip, '_decode', return_value=b'jpeg') as decode:
            self.assertEqual(self.request(100).code, 200)
            self.assertEqual(self.request(200).code, 200)
            decode.assert_called_once()
            self.path.unlink()
            self.assertEqual(self.request(200).code, 404)
            self.db.execute('DELETE FROM segments')
            self.assertEqual(self.request(200).code, 404)
            decode.assert_called_once()

    def test_one_decoder_rate_limit_cache_bounds_and_timeout(self):
        self.index()
        with patch.object(filmstrip, '_decode', return_value=b'x') as decode, \
                patch.object(filmstrip, '_FRAMES', 1), patch.object(filmstrip.time, 'monotonic') as clock:
            clock.return_value = 100
            with filmstrip._decoder:
                self.assertEqual(self.request().code, 429)
            self.assertEqual(self.request().code, 200)
            self.assertEqual(self.request(1200).code, 429)
            clock.return_value += 1
            self.assertEqual(self.request(1200).code, 200)
            self.assertEqual(len(filmstrip._cache), 1)
            clock.return_value += 140
            decode.side_effect = subprocess.TimeoutExpired('private/path.mp4', 4)
            result = self.request(1200)
            self.assertEqual(result.code, 503)
            self.assertNotIn('private', result.message)
            self.assertFalse(filmstrip._decoder.locked())


if __name__ == '__main__':
    unittest.main()
