"""Authenticated playback against an isolated index, without a server or cameras."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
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

    def request(self, cam='east', offset=0, *, media=False, query=None, auth=True, rng=None, head=False,
                extra=None, resource=None):
        handler = object.__new__(api.Handler)
        if query is None:
            query = f'cam={cam}&start={self.start + offset}'
        handler.path = resource or ('/api/playback.mp4?' if media else '/api/playback?') + query
        handler.command = 'HEAD' if head else 'GET'
        handler.headers = {'Cookie': self.cookie} if auth else {}
        handler.headers.update(extra or {})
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

    def flat(self, cam='east', at=0, **options):
        return self.request(media=True, query=f'cam={cam}&start={self.start}&format=flat&at={self.start+at}',
                            **options)

    def test_recovery_pictures_require_current_identity_and_exact_range(self):
        from nvr import live_recovery
        path = self.index()
        def request(rate='1', start=0, offset=200, site='same-origin', marker='1', **opts):
            query = f'cam=east&start={self.start+start}&format=pictures&at={self.start+offset}&rate={rate}'
            return self.request(media=True, query=query,
                                extra={'Sec-Fetch-Site':site,'X-VeoVeo-Playback':marker}, **opts)[0]
        def serve(handler, cam, fd, offset, duration, rate, *, lead_ms):
            self.assertEqual(os.fstat(fd).st_ino,path.stat().st_ino)
            self.assertEqual((cam,offset,duration,rate),('east',200,60000,1.5))
            self.assertIn(lead_ms,(0,1617))
            handler.send_response(200)
        with patch.object(live_recovery, 'recorded', side_effect=serve) as send:
            self.assertEqual(request(auth=False),401)
            self.assertEqual(request(site='cross-site'),403)
            self.assertEqual(request(marker=''),403)
            self.assertEqual(request(head=True),403)
            self.assertEqual(request(start=5),404)
            self.assertEqual(request(offset=60000),409)
            self.assertEqual(request(offset=-1),400)
            for rate in ('0','4.1','nan','1&at=42','2&start=100','1e4'):
                self.assertEqual(request(rate=rate),400)
            send.assert_not_called()
            self.assertEqual(request(rate='1.5'),200)
            send.assert_called_once()
            self.assertEqual(send.call_args.kwargs['lead_ms'],0)
            send.reset_mock()
            short = api.filmstrip.TimingFix(60000,(),1617,verified_lead=True)
            with patch.object(api,'_timing',return_value=short) as clock:
                for fix in [short._replace(rebuilt=True),short._replace(shift_ms=0),
                            short._replace(shift_ms=6001)]:
                    clock.return_value = fix
                    self.assertEqual(request(rate='1.5'),409)
                send.assert_not_called()
                clock.return_value = short
                self.assertEqual(request(rate='1.5'),200)
                self.assertEqual(send.call_args.kwargs['lead_ms'],1617)
            path.write_bytes(b'replaced')
            self.assertEqual(request(),503)
            send.assert_called_once()

    def test_recovery_requires_a_damaged_keyframe_and_a_verified_successor(self):
        header = b'stream,h264\npacket,2.900000,K_\nframe,1,2.900000\n'
        bad = b'packet,4.900000,K__\npacket,4.920000,___\npacket,6.900000,K__\n'
        good = b'packet,8.900012,K__\nframe,1,8.900012\n'
        probe = api._resume_after_damage
        self.assertEqual(probe(header+bad+good, 4300, 12000), 8901)
        for sample in [header+good, header+bad, bad+good, header+bad+good+good,
                       header+bad+good+b'frame,1,9.000000\n']:
            self.assertIsNone(probe(sample, 4300, 12000))
        for offset, duration in [(300,12000),(13000,16000),(4300,8900)]:
            self.assertIsNone(probe(header+bad+good, offset, duration))

    def test_recovery_scoped_to_authenticated_exact_file_and_bounded_probe(self):
        source = self.index()
        query = f'cam=east&start={self.start}&failed={self.start+4200}'
        with patch.object(api.subprocess, 'run') as run:
            self.assertEqual(self.request(query=query, auth=False)[0], 401)
            self.assertEqual(self.request(media=True, query=query)[0], 400)
            for extra in ('&failed=1234', '&format=flat', '&file=1'):
                self.assertEqual(self.request(query=query+extra)[0], 400)
            self.assertEqual(self.request(query=query.replace(str(self.start),str(self.start+1)))[1],
                             {'resume_ms': None})
            with patch.object(api._resume_slot, 'acquire', return_value=False):
                self.assertEqual(self.request(query=query)[1], {'resume_ms': None})
            run.assert_not_called()
        def timed_out(cmd, **options):
            self.assertEqual(options['timeout'], 5)
            self.assertIn('1.200%+#320', cmd)
            self.assertNotIn(str(source), cmd)
            fd, = options['pass_fds']
            self.assertEqual(os.fstat(fd).st_ino, source.stat().st_ino)
            raise subprocess.TimeoutExpired(cmd, 5)
        with patch.object(api.subprocess, 'run', side_effect=timed_out) as run:
            for _ in range(2):
                self.assertEqual(self.request(query=query)[1], {'resume_ms': None})
            self.assertEqual(run.call_count, 2)

    @unittest.skipUnless(shutil.which(C.FFMPEG) and shutil.which(C.FFPROBE), 'requires FFmpeg and ffprobe')
    def test_resume_beyond_corrupt_avc_group_without_rewriting_file(self):
        source = self.root / 'input.mp4'
        subprocess.run([C.FFMPEG, '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                        'testsrc2=size=320x180:rate=20:duration=10', '-c:v', 'libx264', '-threads', '1',
                        '-bf', '0', '-g', '40', '-sc_threshold', '0', '-movflags',
                        '+frag_keyframe+empty_moov+default_base_moof', source], check=True, timeout=15)
        packets = json.loads(subprocess.check_output([C.FFPROBE, '-v', 'error', '-of', 'json',
                             '-show_entries', 'packet=pts_time,pos,size,flags', source], timeout=10))['packets']
        frame = next(t for t in packets if 'K' in t['flags'] and float(t['pts_time']) == 4)
        data = bytearray(source.read_bytes())
        start, size = int(frame['pos']), int(frame['size'])
        data[start+size//2:start+size] = bytes(size-size//2)
        path = self.index(duration=10000, data=data)
        self.index('west', duration=10000, data=source.read_bytes())
        def resume(cam):
            return self.request(query=f'cam={cam}&start={self.start}&failed={self.start+3650}')[1]['resume_ms']
        self.assertIsNone(resume('west'))
        self.assertEqual(resume('east'), self.start+6000)
        self.assertEqual(self.flat(at=6000)[0], 200)
        self.assertEqual(path.read_bytes(), data)

    @unittest.skipUnless(shutil.which(C.FFMPEG) and shutil.which(C.FFPROBE), 'requires FFmpeg and ffprobe')
    def test_flat_mp4_first_frame_at_non_keyframe_with_audio(self):
        source = self.root / 'synthetic.mp4'
        subprocess.run([C.FFMPEG, '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                        'testsrc2=size=128x72:rate=10', '-f', 'lavfi', '-i',
                        'sine=frequency=440:sample_rate=44100', '-c:a', 'aac', '-t', '30',
                        '-c:v', 'libx264', '-g', '100', '-sc_threshold', '0', '-bf', '2',
                        '-movflags', '+frag_keyframe+empty_moov+default_base_moof', str(source)],
                       check=True, timeout=20)
        self.index(data=source.read_bytes(), duration=30000)

        def frames(path):
            text = subprocess.check_output([C.FFMPEG, '-v', 'error', '-copyts', '-i', str(path),
                                            '-map', '0:v:0', '-vsync', '0', '-f', 'framemd5', 'pipe:1'],
                                           text=True, timeout=15)
            return {int(row[2]): row[-1].strip() for line in text.splitlines()
                    if line and not line.startswith('#') for row in [line.split(',')]}

        expected = frames(source)
        with api._clip_lock:
            code, data, headers = self.flat(at=15300)
        self.assertEqual(code, 200)
        self.assertEqual(headers['Content-Type'], 'video/mp4')
        self.assertLess(data.index(b'moov'), data.index(b'mdat'))
        self.assertNotIn(b'moof', data)
        output = self.root / 'result.mp4'
        output.write_bytes(data)
        self.assertEqual(frames(output)[0], expected[153])
        info = C.probe(output, rtsp=False)
        self.assertEqual([s['codec_name'] for s in info['streams']], ['h264', 'aac'])
        for stream in info['streams']:
            self.assertAlmostEqual(float(stream['start_time']), 0, delta=.1)
            # B-frame reordering and AAC packet boundaries can extend -t.
            self.assertAlmostEqual(float(stream['duration']), 12, delta=.5)
        self.assertEqual(self.flat(at=15300, rng='bytes=0-15')[:2], (206, data[:16]))
        # Scanning may fetch more source time, but must seek to the exact
        # same picture and return both original tracks in a bounded file.
        query=f'cam=east&start={self.start}&format=scan&at={self.start+3300}'
        code, data, _ = self.request(media=True, query=query)
        self.assertEqual(code, 200)
        self.assertLess(len(data), api._FLAT_LIMIT)
        output.write_bytes(data)
        self.assertEqual(frames(output)[0], expected[33])
        streams = C.probe(output, rtsp=False)['streams']
        self.assertEqual([s['codec_name'] for s in streams], ['h264','aac'])
        for stream in streams:
            self.assertAlmostEqual(float(stream['duration']), 22, delta=.5)
        for extra in ('&at=123', '&format=flat', '&size=99999'):
            self.assertEqual(self.request(media=True, query=query+extra)[0], 400)
        self.assertEqual(source.read_bytes(), self.request(media=True)[1])
        self.assertEqual(list(Path(C.CACHE_DIR).iterdir()), [])

    def test_flat_requires_valid_indexed_time_and_session(self):
        path = self.index()
        base = f'cam=east&start={self.start}'
        with patch.object(api.subprocess, 'run') as run:
            self.assertEqual(self.flat(auth=False)[0], 401)
            self.assertEqual(self.flat(at=-1)[0], 400)
            self.assertEqual(self.flat(at=60000)[0], 400)
            self.assertEqual(self.flat(cam='west')[0], 404)
            self.assertEqual(self.request(query=base+f'&format=flat&at={self.start}')[0], 400)
            for arg in ('&format=flat', '&at=1', '&format=bad&at=1', '&format=flat&at=x',
                        '&format=flat&at=1&at=2', '&format=flat&at=1&path=test'):
                self.assertEqual(self.request(media=True, query=base+arg)[0], 400)
            path.unlink()
            self.assertEqual(self.flat()[0], 503)
            run.assert_not_called()

    @unittest.skipUnless(shutil.which(C.FFMPEG) and shutil.which(C.FFPROBE), 'requires FFmpeg and ffprobe')
    def test_stretched_first_frame_old_index_ranges_and_export(self):
        from testlab.browser_past_grid import minute_pair, inflate_first_duration
        from nvr import filmstrip, record
        first, second = minute_pair(self.root / 'lab', self.start)
        inflated = inflate_first_duration(first)
        original = first.read_bytes()
        path = self.index(data=original, duration=inflated)
        self.assertEqual(record.movie_duration(path), 60000)
        self.assertEqual(self.request(offset=37250)[1]['end_ms'], self.start+60000)
        self.assertEqual(self.request(offset=62000)[1], self.empty)
        self.assertEqual(self.flat(at=61000)[0], 400)
        with path.open('rb') as src:
            fix = filmstrip.timing_fix(src.fileno(), inflated)
        code, media, _ = self.request(media=True)
        self.assertEqual(code, 200)
        self.assertEqual(len(media), len(original))
        self.assertNotEqual(media, original)
        for pos, data in fix.patches[::7]:
            self.assertEqual(media[pos:pos+len(data)], data)
            for a, b in ((pos-2,pos+1), (pos+1,pos+len(data)+1)):
                self.assertEqual(self.request(media=True, rng=f'bytes={a}-{b}')[:2], (206, media[a:b+1]))
        window = self.root / 'window.mp4'
        code, blob, _ = self.flat(at=32000)
        self.assertEqual(code, 200)
        window.write_bytes(blob)
        self.index(offset=60000, data=second.read_bytes())
        self.assertEqual(self.request(offset=62000)[1]['start_ms'], self.start+60000)
        for clip, duration in ((window, 12), (api.build_clip('east', self.start+55000, 10000), 10),
                               (api.build_clip('east', self.start+63500, 10000), 10)):
            streams = C.probe(str(clip), rtsp=False)['streams']
            self.assertEqual([s['codec_type'] for s in streams], ['video', 'audio'])
            for track in streams:
                self.assertAlmostEqual(float(track['duration']), duration, delta=.25)
        self.assertEqual(path.read_bytes(), original)

    @unittest.skipUnless(shutil.which(C.FFMPEG) and shutil.which(C.FFPROBE), 'requires FFmpeg and ffprobe')
    def test_export_respects_the_index_at_each_camera_boundary(self):
        # Three independent origins exercise a real gap, a slight overlap
        # and an ordinary join. Never slide later images by the duration
        # of a missing section, or play a duplicated tail twice.
        spans = (0, 3650, 6350, 9350)
        for i, ms in enumerate(spans):
            item = self.root/f'part{i}.mp4'
            subprocess.run([C.FFMPEG, '-nostdin', '-v', 'error', '-filter_threads', '1', '-f', 'lavfi',
                            '-i', 'color=0x%02x%02x%02x:size=160x90:rate=20' % ((20+60*i,)*3),
                            '-f', 'lavfi', '-i', 'sine=frequency=600:sample_rate=16000',
                            '-t', '3', '-c:v', 'libx264', '-threads:v', '1', '-bf', '0', '-g', '20',
                            '-sc_threshold', '0', '-c:a', 'aac', '-movflags',
                            '+frag_keyframe+empty_moov+default_base_moof', str(item)], check=True, timeout=15)
            self.index(offset=ms, duration=3064, data=item.read_bytes())
        for offset in (0,1150):
            clip = api.build_clip('east', self.start+offset, 12000-offset)
            self.assertTrue(clip)
            frames = json.loads(subprocess.check_output([
                C.FFPROBE, '-v', 'error', '-select_streams', 'v', '-show_frames',
                '-show_entries', 'frame=best_effort_timestamp_time', '-of', 'json', clip], timeout=15))
            pts = [round(float(f['best_effort_timestamp_time'])*1000) for f in frames['frames']]
            data = subprocess.check_output([
                C.FFMPEG, '-nostdin', '-v', 'error', '-filter_threads', '1', '-i', clip,
                '-vf', 'scale=1:1:flags=neighbor,format=gray', '-an', '-vsync', '0',
                '-f', 'rawvideo', 'pipe:1'], timeout=20)
            self.assertEqual(len(data), len(pts))
            self.assertTrue(all(a<b for a,b in zip(pts,pts[1:])))
            colors = [round((x-20)/60) for x in data]
            self.assertEqual(colors,sorted(colors))
            for i, ms in enumerate(spans):
                at = pts[colors.index(i)] + offset
                expected = ms if i else offset
                self.assertAlmostEqual(at,expected,delta=110,msg=(offset,i,at,expected))
                if i and i+1<len(spans):
                    self.assertLessEqual(pts[colors.index(i+1)-1]+offset,spans[i+1]+60)

    @unittest.skipUnless(shutil.which(C.FFMPEG) and shutil.which(C.FFPROBE), 'requires FFmpeg and ffprobe')
    def test_export_can_reach_past_a_nested_file(self):
        for offset, seconds in ((0, 5), (1000, 1)):
            item = self.root/f'fixture{offset}.mp4'
            subprocess.run([C.FFMPEG, '-nostdin', '-v', 'error', '-filter_threads', '1',
                            '-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=20',
                            '-f', 'lavfi', '-i', 'sine=frequency=600:sample_rate=16000',
                            '-t', str(seconds), '-c:v', 'libx264', '-threads:v', '1',
                            '-bf', '0', '-g', '20', '-c:a', 'aac', str(item)], check=True, timeout=15)
            self.index(offset=offset, duration=seconds*1000, data=item.read_bytes())
        for offset in (0, 1250, 2250):
            with self.subTest(offset=offset):
                clip = api.build_clip('east', self.start+offset, 4500-offset)
                self.assertTrue(clip)
                streams = json.loads(subprocess.check_output([
                    C.FFPROBE, '-v', 'error', '-show_entries', 'stream=codec_type,duration',
                    '-of', 'json', clip], timeout=15))['streams']
                self.assertEqual({s['codec_type'] for s in streams}, {'audio', 'video'})
                for stream in streams:
                    self.assertAlmostEqual(float(stream['duration']), (4500-offset)/1000, delta=.12)

    @unittest.skipUnless(shutil.which(C.FFMPEG), 'requires FFmpeg')
    def test_damaged_activity_pictures_recover_only_from_the_same_event(self):
        from nvr import event_video
        import numpy as np
        rng = np.random.default_rng(100)
        scene = rng.integers(15, 235, size=(360, 640), dtype=np.uint8)

        def photo(pixels):
            height, width = pixels.shape
            return subprocess.run([
                C.FFMPEG, '-nostdin', '-v', 'error', '-filter_threads', '1',
                '-f', 'rawvideo', '-pix_fmt', 'gray', '-s', f'{width}x{height}', '-i', 'pipe:0',
                '-frames:v', '1', '-c:v', 'mjpeg', '-q:v', '6', '-threads', '1',
                '-f', 'image2pipe', 'pipe:1'], input=pixels.tobytes(), stdout=subprocess.PIPE,
                check=True, timeout=10).stdout

        original = photo(scene)
        self.assertTrue(event_video._intact(original))
        # A 1520p camera produces a 362-row preview. Its final JPEG
        # block straddles the edge of an eight-row dropout.
        for height in (270, 362, 480):
            frame = rng.integers(15, 235, size=(height, 640), dtype=np.uint8)
            self.assertTrue(event_video._intact(photo(frame)), height)
            frame[-8:] = frame[-9]
            self.assertFalse(event_video._intact(photo(frame)), height)
        # Recovery downsizes a 1520p frame to 318 x 180. A 32-line loss
        # then spans only four lines and must not be sampled down again.
        recovery = scene[:180, :318].copy()
        self.assertTrue(event_video._intact(photo(recovery)))
        recovery[-4:] = recovery[-5]
        self.assertFalse(event_video._intact(photo(recovery)))
        recovery[-40:] = 22
        self.assertTrue(event_video._intact(photo(recovery)))
        # Include damage limited to the final JPEG block. The last case
        # also exercises the authenticated recovery path below.
        for cut in (84, 175, 320, 340, 344, 348, 352):
            damaged = scene.copy()
            damaged[cut:] = scene[cut-1]
            broken = photo(damaged)
            self.assertFalse(event_video._intact(broken), cut)
        scene[95:] = 30
        self.assertTrue(event_video._intact(photo(scene)))
        scene[95:, 310:325] = 180
        self.assertTrue(event_video._intact(photo(scene)))
        # A uniform, regularly spaced fence has repeated verticals too.
        scene[95:] = 120
        scene[95:, ::12] = 30
        self.assertTrue(event_video._intact(photo(scene)))
        self.assertFalse(event_video._intact(original[:-120]))
        thumb = self.root/C.THUMB_DIRNAME/'east'/f'{self.start}.jpg'
        thumb.parent.mkdir(parents=True)
        thumb.write_bytes(broken)
        self.db.execute("INSERT INTO events(id,cam,start_ms,end_ms,thumb) VALUES(100,'east',?,?,?)",
                        (self.start, self.start+2500, str(thumb)))
        url = '/api/thumb/100.jpg'
        self.assertEqual(self.request(resource=url, auth=False)[0], 401)
        self.assertEqual(self.request(resource=url)[0], 404)
        item = self.root/'scene.mp4'
        subprocess.run([C.FFMPEG, '-nostdin', '-v', 'error', '-filter_threads', '1',
                        '-f', 'lavfi', '-i', 'testsrc2=size=640x360:rate=20',
                        '-t', '3', '-c:v', 'libx264', '-threads:v', '1', '-bf', '0',
                        '-g', '20', str(item)], check=True, timeout=15)
        self.index(duration=3000, data=item.read_bytes())
        self.db.execute('INSERT INTO event_frame(event_id,seen_ms,region) VALUES(100,?,?)',
                        (self.start+1510, '[]'))
        with patch.object(api.filmstrip, '_frame', wraps=api.filmstrip._frame) as read:
            code, data, headers = self.request(resource=url)
            self.assertEqual(code, 200)
            self.assertTrue(event_video._intact(data))
            self.assertNotEqual(data, broken)
            self.assertEqual(read.call_args.args[1], self.start+1510)
            self.assertEqual(headers['Cache-Control'], 'private, no-store')
        self.assertEqual(thumb.read_bytes(), broken)
        bound = url + f'?v={self.start+1510}&cam=east&start={self.start}'
        self.assertEqual(self.request(resource=bound)[:2], (200, data))
        for stale in [bound.replace('east', 'west'), bound + '&cam=east',
                      bound.replace(str(self.start+1510), str(self.start)),
                      bound + '1', url + '?cam=east']:
            self.assertEqual(self.request(resource=stale)[0], 404)
        self.assertEqual(self.request(resource=url + '?v=older-client')[:2], (200, data))
        self.assertEqual(self.request(resource=url, rng='bytes=0-9')[:2], (206, data[:10]))
        self.db.execute("INSERT INTO gaps(cam,start_ms,end_ms) VALUES('east',?,?)",
                        (self.start+1500, self.start+1600))
        self.assertEqual(self.request(resource=url)[0], 404)
        thumb.write_bytes(original)
        self.assertEqual(self.request(resource=url)[:2], (200, original))

    @unittest.skipUnless(shutil.which(C.FFMPEG), 'requires FFmpeg')
    def test_activity_never_decodes_past_event_or_gap_even_after_scrubbing(self):
        from nvr import event_video
        movie = self.root/'boundary.mp4'
        subprocess.run([C.FFMPEG, '-nostdin', '-v', 'error', '-f', 'lavfi',
                        '-i', 'color=red:s=128x72:r=10:d=0.5', '-f', 'lavfi',
                        '-i', 'color=blue:s=128x72:r=10:d=0.5', '-filter_complex',
                        '[0:v][1:v]concat=n=2:v=1:a=0', '-threads', '1', '-bf', '0',
                        '-g', '5', '-c:v', 'libx264', str(movie)], check=True, timeout=10)
        self.index(duration=1000, data=movie.read_bytes())
        self.db.execute("INSERT INTO events(id,cam,start_ms,end_ms) VALUES(100,'east',?,?)",
                        (self.start, self.start+500))
        self.db.execute("INSERT INTO event_frame(event_id,seen_ms,region) VALUES(100,?,?)",
                        (self.start+499, '[]'))
        url = '/api/thumb/100.jpg'
        self.assertEqual(self.request(resource=url, auth=False)[0], 401)

        def color(jpeg):
            return subprocess.run([C.FFMPEG, '-nostdin', '-v', 'error', '-filter_threads', '1',
                                   '-f', 'mjpeg', '-i', 'pipe:0', '-vf', 'scale=1:1',
                                   '-frames:v', '1', '-pix_fmt', 'rgb24', '-threads', '1',
                                   '-f', 'rawvideo', 'pipe:1'], input=jpeg, stdout=subprocess.PIPE,
                                  check=True, timeout=5).stdout

        # A regular filmstrip sample at 499 ms lands on blue at 500 ms.
        row = api.filmstrip._segment('east', self.start+499)[0]
        with patch.object(api.filmstrip, '_next_start', 0):
            later = api.filmstrip._frame(row, self.start+499)
        self.assertGreater(color(later)[2], 220)
        code, before, _ = self.request(resource=url)
        self.assertEqual(code, 200)
        self.assertGreater(color(before)[0], 220)
        self.db.execute("UPDATE events SET end_ms=? WHERE id=100", (self.start+980,))
        self.assertGreater(color(self.request(resource=url)[1])[2], 220)
        self.db.execute("INSERT INTO gaps(cam,start_ms,end_ms) VALUES('east',?,?)",
                        (self.start+500, self.start+610))
        self.assertGreater(color(self.request(resource=url)[1])[0], 220)
        self.db.execute('UPDATE events SET start_ms=? WHERE id=100', (self.start+491,))
        self.assertEqual(self.request(resource=url)[0], 404)
        self.db.execute('UPDATE event_frame SET seen_ms=? WHERE event_id=100', (self.start+505,))
        self.assertEqual(self.request(resource=url)[0], 404)
        self.assertFalse((self.root/C.THUMB_DIRNAME).exists())

    @unittest.skipUnless(shutil.which(C.FFMPEG), 'requires FFmpeg')
    def test_motion_snapshot_age_and_cached_read_during_repair(self):
        from nvr import event_video, motion
        feed = Path(C.LIVE_DIR)/'live'/'east'
        feed.mkdir(parents=True, exist_ok=True)
        source = feed/'snapshot.jpg'
        good = subprocess.check_output([C.FFMPEG, '-nostdin', '-v', 'error', '-filter_threads', '1',
            '-f', 'lavfi', '-i', 'testsrc2=size=320x180', '-frames:v', '1',
            '-threads', '1', '-c:v', 'mjpeg', '-f', 'image2pipe', 'pipe:1'], timeout=5)
        worker = motion.MotionWorker({'id':'east'})
        now = int(time.time()*1000)
        source.write_bytes(good)
        os.utime(source, ((now-3100)/1000,)*2)
        worker.save_thumb(now-1000)
        self.assertIsNone(worker.pending_thumb)
        os.utime(source, ((now-150)/1000,)*2)
        worker.save_thumb(now-1000)
        target = Path(worker.pending_thumb)
        self.assertEqual(target.read_bytes(), good)
        self.assertTrue(event_video._intact(good))
        with event_video._repair_slot, event_video._preview_slots, event_video._preview_slots:
            self.assertEqual(event_video.preview(target), good)
        source.write_bytes(good[:-2])
        worker.save_thumb(now-500)
        self.assertIsNone(worker.pending_thumb)
        self.assertEqual(target.read_bytes(), good)

    def test_motion_retains_short_bands_and_respects_repeating_structures(self):
        import numpy as np
        from nvr import ai_vision
        pixels = np.random.default_rng(61).integers(20, 232, size=(180,320), dtype=np.uint8)
        self.assertFalse(ai_vision.smeared(pixels[:, ::2], thumbnail=True))
        pixels[-8:] = pixels[-9]
        self.assertTrue(ai_vision.smeared(pixels[:, ::2], thumbnail=True))
        pixels[-8:] = np.arange(320) % 12 * 20
        self.assertFalse(ai_vision.smeared(pixels[:, ::2], thumbnail=True))

    def test_flat_window_limits_and_cleanup(self):
        path = self.index()
        with patch.object(api.subprocess, 'run') as run:
            with patch.object(C, 'disk_usage', return_value=(0, 96*1024**2, 0)):
                self.assertEqual(self.flat()[0], 503)
            with patch.object(api._flat_slots, 'acquire', return_value=False):
                self.assertEqual(self.flat()[0], 503)
            run.assert_not_called()

        def remux(cmd, **kwargs):
            self.assertEqual(kwargs['timeout'], 10)
            self.assertEqual(cmd[cmd.index('-fs')+1], str(24 * 1024**2))
            self.assertEqual(cmd[cmd.index('-t')+1], '0.750')
            self.assertEqual(cmd[cmd.index('-ss')+1], '59.250')
            self.assertLess(cmd.index('-ss'), cmd.index('-i'))
            self.assertNotIn(str(path), cmd)
            fd, = kwargs['pass_fds']
            self.assertEqual(os.fstat(fd).st_ino, path.stat().st_ino)
            self.assertEqual(cmd[cmd.index('-i')+1], C.media_fd(fd))
            self.assertEqual(Path(cmd[-1]).parent.parent, Path(C.CACHE_DIR))
            with open(cmd[-1], 'wb') as partial:
                partial.truncate(api._FLAT_LIMIT)
            if fail:
                raise subprocess.TimeoutExpired(cmd, 10)

        with patch.object(api.subprocess, 'run', remux):
            for fail in (True, False) * 2:
                code, data, _ = self.flat(at=59250)
                self.assertEqual(code, 503)
                self.assertNotIn(str(self.root), str(data))
                self.assertEqual(list(Path(C.CACHE_DIR).iterdir()), [])
        self.assertEqual(self.request(media=True)[0], 200)

    def test_flat_disconnected_client_releases_descriptor_and_permit(self):
        self.index()
        slots = threading.BoundedSemaphore(1)
        outputs = []

        def remux(cmd, **kwargs):
            Path(cmd[-1]).write_bytes(b'window')

        def disconnected(handler, file, *args):
            outputs.append(file)
            self.assertEqual(list(Path(C.CACHE_DIR).iterdir()), [])
            self.assertEqual(file.read(), b'window')
            raise BrokenPipeError

        with patch.object(api, '_flat_slots', slots), patch.object(api.subprocess, 'run', remux), \
                patch.object(api.Handler, 'stream_file', disconnected):
            with self.assertRaises(BrokenPipeError):
                self.flat()
        self.assertTrue(outputs[0].closed)
        self.assertTrue(slots.acquire(blocking=False))
        self.assertEqual(list(Path(C.CACHE_DIR).iterdir()), [])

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
