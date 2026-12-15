"""VeoVeo web contract tests. Uses a temporary DB and no network connections."""
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from nvr import api, common as C


class APIContract(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.root = base / "camera's recordings"
        self.root.mkdir()
        fixture = patch.multiple(C, DATA_DIR=temp.name, LIVE_DIR=str(base / 'live'),
                                 CACHE_DIR=str(base / 'cache'), DB_PATH=str(base / 'config.db'),
                                 KEY_PATH=str(base / 'test.key'), ALLOWED_ROOTS=[str(self.root)],
                                 DEFAULTS={**C.DEFAULTS, 'root': str(self.root)}, _local=threading.local())
        fixture.start()
        self.addCleanup(fixture.stop)
        db = C.init_db()
        self.addCleanup(db.close)
        self.handler = object.__new__(api.Handler)
        self.handler.send_json = lambda obj, code=200, **kwargs: (code, obj)
        self.handler.session = lambda: {'user': 'admin'}
        self.info = {'video_codec': 'h264', 'width': 640, 'height': 360, 'fps': 10, 'audio_codec': ''}
        self.form = {'name': 'Patio', 'username': 'abc@xyz', 'password': 'a/&? +#b',
                     'url_main': 'rtsps://patio.invalid:8554/camera/main?token=private',
                     'url_sub': 'rtsp://patio.invalid:8554/small'}

    def post(self, path, data):
        self.handler.path = path
        self.handler.body_json = lambda: data
        return self.handler.do_POST()

    def test_first_admin(self):
        with patch.dict(os.environ, {'NVR_PASSWORD': '', 'VEO_SETUP_DIR': ''}):
            with self.assertRaises(RuntimeError):
                api.bootstrap_user()
        with patch.dict(os.environ, {'NVR_PASSWORD': 'test-admin-value'}), patch('sys.stderr', io.StringIO()) as log:
            api.bootstrap_user()
            self.assertNotIn('test-admin-value', log.getvalue())
        with patch.dict(os.environ, {'NVR_PASSWORD': ''}):
            api.bootstrap_user()  # subsequent starts reuse the existing account
        self.assertNotIn('test-admin-value', C.db().execute('SELECT detail FROM log').fetchone()[0])

    def test_test_and_save_share_inputs(self):
        with patch.object(C, 'stream_info', return_value=self.info) as probe:
            test_response = self.post('/api/cameras/test', self.form)
            saved = self.post('/api/cameras', self.form)
        self.assertEqual((200, {'ok': True, 'info': self.info, 'sub_info': self.info}), test_response)
        self.assertEqual((200, {'ok': True, 'id': 'patio'}), saved)
        camera = C.db().execute('SELECT * FROM cameras').fetchone()
        urls = C.cam_urls(camera)
        self.assertEqual([call.args[0] for call in probe.call_args_list], list(urls) * 2)
        for url in urls:
            self.assertIn('abc%40xyz:a%2F%26%3F%20%2B%23b@patio.invalid:8554/', url)
        self.assertTrue(urls[0].startswith('rtsps://'))
        self.assertTrue(urls[0].endswith('/camera/main?token=private'))
        self.assertFalse(camera['username'])
        state = json.dumps(api.full_state())
        for needle in ('abc%40xyz', 'abc@xyz', 'private', '/camera/main', 'a/&? +#b'):
            self.assertNotIn(needle, state)

    def test_no_implicit_streams(self):
        with patch.object(C, 'stream_info', return_value=self.info) as probe:
            _, result = self.post('/api/cameras/test', {'url_main': 'rtsp://patio.invalid/main'})
            self.assertIsNone(result['sub_info'])
            self.assertEqual(self.post('/api/cameras/test', {'host': 'patio.invalid'})[0], 400)
            self.assertEqual(self.post('/api/cameras', {'url_main': 'http://patio.invalid'})[0], 400)
            probe.assert_called_once_with('rtsp://patio.invalid/main', timeout=20)

    def test_stream_errors_are_sanitized(self):
        detail = '401 at rtsp://testuser:private@patio.invalid/video'
        with patch.object(C, 'stream_info', side_effect=[self.info, RuntimeError(detail)]):
            code, result = self.post('/api/cameras/test', self.form)
        self.assertEqual(code, 200)
        self.assertEqual((result['ok'], result['code'], result['stream']), (False, 'credentials', 'sub'))
        self.assertNotIn('private', json.dumps(result))
        with patch('sys.stderr', io.StringIO()) as stderr:
            C.log('test', 'error', detail)
            self.assertNotIn('private', stderr.getvalue())
        C.set_worker_state('patio', 'recorder', 'reconnecting', detail)
        self.assertNotIn('private', C.db().execute('SELECT detail FROM worker_state').fetchone()[0])
        self.assertNotIn('private', C.db().execute('SELECT detail FROM log').fetchone()[0])

    def test_live_requires_fresh_outputs(self):
        with patch.object(C, 'stream_info', return_value=self.info):
            self.post('/api/cameras', self.form)
        C.set_worker_state('patio', 'recorder', 'recording')
        self.assertFalse(api.full_state()['cameras'][0]['recording'])
        main = Path(C.live_dir('patio', 'main')) / 'index.m3u8'
        main.parent.mkdir(parents=True)
        main.write_text('#EXTM3U\n')
        cam = api.full_state()['cameras'][0]
        self.assertEqual(cam['live'], {'main': True, 'sub': False, 'snapshot': False})
        # A live HLS playlist proves neither MP4 progress nor persistence.
        self.assertFalse(cam['recording'])
        self.assertEqual(cam['status'], 'online')
        sample = api.record_health.empty()
        sample.update(active=True, valid=True, state='recording',
                      last_write_ms=C.now_ms(), last_frame_ms=C.now_ms())
        api.record_health.publish('patio', sample)
        self.assertTrue(api.full_state()['cameras'][0]['recording'])
        sample['last_write_ms'] = 0
        api.record_health.publish('patio', sample)
        os.utime(main, (1, 1))
        cam = api.full_state()['cameras'][0]
        self.assertFalse(cam['recording'])
        self.assertNotEqual(cam['status'], 'online')
        self.post('/api/cameras/patio/reconnect', {})
        self.assertTrue(C.setting('reconnect_patio'))

    def test_playlist_timing_is_separate_from_readiness(self):
        with patch.object(C, 'stream_info', return_value=self.info):
            self.post('/api/cameras', self.form)
        self.assertEqual(api.full_state()['cameras'][0]['playlists'], {})
        for quality, age, target, duration in [('main', 17, 11, 10.125), ('sub', 2, 2, 1.75),
                                               ('p1', 1, 3, 3.5)]:
            path = Path(C.live_dir('patio', quality)) / 'index.m3u8'
            path.parent.mkdir(parents=True)
            path.write_text(f'#EXTM3U\n#EXT-X-TARGETDURATION:{target}\n#EXTINF:1.000000,\ns1.m4s\n'
                            f'#EXTINF:{duration},private title\ns2.m4s?token=private\n')
            os.utime(path, (1700000000 - age,) * 2)
        with patch.object(api.time, 'time', return_value=1700000000.25):
            cam = api.camera_states()[0]
            self.assertEqual(cam['playlists'], {
                'main': {'age_s': 17.25, 'target_s': 11, 'segment_s': 10.125},
                'sub': {'age_s': 2.25, 'target_s': 2, 'segment_s': 1.75}})
            self.assertEqual(cam['live'], {'main': False, 'sub': True, 'snapshot': False})
            self.assertEqual(self.handler.api_get('/api/ready', {'cam': ['patio']}),
                             (200, {'main': False, 'sub': True}))
        C.db().execute('UPDATE cameras SET enabled=0')
        self.assertEqual(api.camera_states()[0]['playlists'], {})

    def test_playlist_timing_is_bounded_and_tolerates_invalid_data(self):
        path = self.root / 'index.m3u8'
        self.assertIsNone(api.playlist_metrics(path))
        for body in (b'', b'not a playlist', b'#EXTM3U\n' + b'x' * 16384):
            path.write_bytes(body)
            self.assertIsNone(api.playlist_metrics(path))
        path.write_bytes(b'#EXTM3U\r\n#EXT-X-TARGETDURATION:Infinity\r\n#EXTINF:nan,\r\n\xff\r\n')
        metrics = api.playlist_metrics(path)
        self.assertIsNone(metrics['target_s'])
        self.assertIsNone(metrics['segment_s'])
        self.assertGreaterEqual(metrics['age_s'], 0)

    def test_optional_picture_hls_contract(self):
        with patch.object(C, 'stream_info', return_value=self.info):
            self.post('/api/cameras', self.form)
        folder = Path(C.live_dir('patio', 'picture'))
        folder.mkdir(parents=True)
        index = folder / 'index.m3u8'
        index.write_text('#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXTINF:1.5,\ns12345.ts\n')
        (folder / 's12345.ts').write_bytes(b'picture')
        cam = api.camera_states()[0]
        self.assertTrue(cam['live']['picture'])
        self.assertEqual(cam['playlists']['picture']['segment_s'], 1.5)
        self.assertTrue(self.handler.api_get('/api/ready', {'cam': ['patio']})[1]['picture'])
        self.handler.send_file = lambda path, mime: (Path(path), mime)
        self.handler.send_error_json = lambda code, message: code
        def get(file):
            return self.handler.api_get('/live/patio/picture/' + file, {})
        self.assertEqual(get('index.m3u8'), (index, 'application/vnd.apple.mpegurl'))
        self.assertEqual(get('s12345.ts'), (folder / 's12345.ts', 'video/mp2t'))
        self.assertEqual(get('s12345.ts.tmp'), 404)
        self.assertEqual(get('init.mp4'), 404)
        os.utime(index, (1, 1))
        self.assertFalse(api.camera_states()[0]['live']['picture'])
        self.assertFalse(self.handler.api_get('/api/ready', {'cam': ['patio']})[1]['picture'])
        self.assertEqual(get('index.m3u8'), 404)
        index.touch()
        for update in ["video_codec='hevc'", "video_codec='h264', enabled=0"]:
            C.db().execute('UPDATE cameras SET ' + update)
            self.assertNotIn('picture', api.camera_states()[0]['live'])
            self.assertNotIn('picture', self.handler.api_get('/api/ready', {'cam': ['patio']})[1])
            self.assertEqual(get('s12345.ts'), 404)

    def test_sampled_cpu(self):
        samples = iter(['cpu 100 0 10 900 10 0 0 0', 'cpu 120 0 15 970 15 0 0 0'])

        def fake_open(path):
            if path == '/proc/stat':
                return io.StringIO(next(samples))
            raise FileNotFoundError

        with patch('builtins.open', side_effect=fake_open), patch.object(api, '_cpu_sample', None):
            self.assertIsNone(api.system_stats()['cpu'])
            self.assertEqual(api.system_stats()['cpu'], 25)

    def add_segment(self, name, start, size=100):
        path = self.root / name
        C.db().execute('INSERT INTO segments(cam,path,start_ms,dur_ms,size) VALUES(?,?,?,?,?)',
                       ('patio', str(path), start, 4000, size))
        return path

    def test_failed_clip_does_not_leave_partial_cache(self):
        self.add_segment('segment.mp4', 1000).write_bytes(b'test')

        def fail(cmd, **kwargs):
            Path(cmd[-1]).write_bytes(b'unfinished')
            raise subprocess.TimeoutExpired(cmd, 120)

        with patch.object(subprocess, 'run', side_effect=fail):
            self.assertIsNone(api.build_clip('patio', 1000, 2000))
        self.assertEqual(os.listdir(C.CACHE_DIR), [])

    def test_playback_byte_ranges(self):
        clip = self.root / 'clip.mp4'
        clip.write_bytes(bytes(range(64)))
        statuses, headers = [], {}
        self.handler.send_response = statuses.append
        self.handler.send_header = headers.__setitem__
        self.handler.end_headers = lambda: None
        for method, interval, status, content, content_range in [
            ('GET', '1-4', 206, bytes(range(1, 5)), '1-4/64'),
            ('GET', '-2', 206, bytes(range(62, 64)), '62-63/64'),
            ('HEAD', '1-4', 206, b'', '1-4/64'),
            ('GET', '64-', 416, b'', '*/64'),
        ]:
            self.handler.headers = {'Range': 'bytes=' + interval}
            self.handler.wfile = io.BytesIO()
            self.handler.command = method
            self.handler.send_file(clip)
            self.assertEqual(statuses[-1], status)
            self.assertEqual(self.handler.wfile.getvalue(), content)
            self.assertEqual(headers['Content-Range'], 'bytes ' + content_range)

    @unittest.skipUnless(shutil.which(C.FFMPEG) and shutil.which(C.FFPROBE), 'requires FFmpeg and ffprobe')
    def test_real_ffmpeg_clip_stops_at_gap(self):
        first = self.add_segment('first.mp4', 1000)
        subprocess.run([C.FFMPEG, '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=10',
                        '-t', '4', '-c:v', 'libx264', '-g', '10',
                        '-movflags', '+frag_keyframe+empty_moov+default_base_moof', str(first)], check=True)
        shutil.copyfile(first, self.add_segment('next.mp4', 5000))
        shutil.copyfile(first, self.add_segment('after-gap.mp4', 17000))
        self.assertIsNone(api.build_clip('patio', 10000, 20000))
        for start in (1000, 3500):
            out = api.build_clip('patio', start, 20000)
            result = C.probe(out, rtsp=False)
            duration = float(result['format']['duration'])
            self.assertAlmostEqual(duration, (9000 - start) / 1000, delta=0.3)
            self.assertEqual(result['streams'][0]['codec_name'], 'h264')
            self.assertEqual(api.build_clip('patio', start, 20000), out)


if __name__ == '__main__':
    unittest.main()
