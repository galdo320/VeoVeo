"""Verify full-resolution H.264 transport streams without opening camera connections."""
from array import array
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from nvr import common as C, record


class PictureTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.enterContext(patch.multiple(C, DATA_DIR=temp.name, LIVE_DIR=str(self.base / 'live'),
                                         CACHE_DIR=str(self.base / 'cache'), KEY_PATH=str(self.base / 'key'),
                                         DB_PATH=str(self.base / 'test.db'), SEGMENT_SECONDS=2,
                                         _local=threading.local()))
        self.enterContext(patch.object(record, '_closed', record.queue.Queue()))
        db = C.init_db()
        self.addCleanup(db.close)
        self.root = self.base / 'recordings'
        self.root.mkdir()
        C.set_setting('root', self.root)
        self.source = self.base / 'local.mp4'
        db.execute("INSERT INTO cameras(id,name,url_main,audio,video_codec,audio_codec) "
                   "VALUES ('test','Test',?,1,'h264','aac')", (str(self.source),))
        self.cam = db.execute('SELECT * FROM cameras').fetchone()
        self.picture = Path(C.live_dir('test', 'picture'))
        self.main = Path(C.live_dir('test', 'main'))

    def test_picture_is_optional_and_uses_one_input(self):
        writer = record.Recorder(self.cam)
        for recording in (True, False):
            cmd = writer.build_cmd(self.cam, recording)
            self.assertEqual(cmd.count('-i'), 1)
            self.assertEqual(cmd[-1], str(self.main / 'index.m3u8'))
            self.assertEqual(cmd.count('-drop_pkts_on_overflow'), 1 + int(recording))
            self.assertIn(str(self.picture / 'index.m3u8'), cmd)
            self.assertEqual(cmd.count('-af'), 1)
            self.assertLess(cmd.index('-af'), cmd.index(str(self.picture / 'index.m3u8')))
        for file in ['index.m3u8', 's10001.ts', 's10002.ts.tmp', 'other.ts']:
            (self.picture / file).touch()
        cmd = writer.build_cmd(dict(self.cam, video_codec='hevc'))
        self.assertNotIn(str(self.picture / 'index.m3u8'), cmd)
        self.assertEqual(list(self.picture.iterdir()), [self.picture / 'other.ts'])
        self.picture.rename(self.base / 'old')
        self.picture.touch()
        cmd = writer.build_cmd(self.cam)
        self.assertNotIn(str(self.picture / 'index.m3u8'), cmd)
        self.assertIn('-segment_time', cmd)
        self.assertEqual(cmd[-1], str(self.main / 'index.m3u8'))

    @unittest.skipUnless(shutil.which(C.FFMPEG) and shutil.which(C.FFPROBE), 'FFmpeg required')
    def test_video_only_if_audio_disabled_unknown_or_missing(self):
        for enabled, codec, present in [(0, 'aac', True), (1, '', True), (1, 'aac', False)]:
            with self.subTest(enabled=enabled, codec=codec, present=present):
                args = [C.FFMPEG, '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                        'testsrc2=size=320x180:rate=10']
                if present:
                    args += ['-f', 'lavfi', '-i', 'sine=sample_rate=8000', '-c:a', 'aac']
                subprocess.run(args + ['-t', '3', '-c:v', 'libx264', '-preset', 'ultrafast',
                                       '-g', '10', '-y', str(self.source)], check=True, timeout=15)
                writer = record.Recorder(self.cam)
                cmd = writer.build_cmd(dict(self.cam, audio=enabled, audio_codec=codec), recording=False)
                subprocess.run(cmd, check=True, capture_output=True, timeout=15)
                chunk = next(self.picture.glob('*.ts'))
                self.assertEqual([s['codec_name'] for s in C.probe(str(chunk), rtsp=False)['streams']],
                                 ['h264'])

    @unittest.skipUnless(shutil.which(C.FFMPEG) and shutil.which(C.FFPROBE), 'FFmpeg required')
    def test_g711_audio_gap_does_not_shift_later_segments(self):
        # Model a 30 ms initial mic offset and lost packets between keyframes.
        source = self.base / 'g711.mkv'
        subprocess.run([C.FFMPEG, '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                        'testsrc2=size=640x360:rate=20', '-f', 'lavfi', '-i', 'sine=sample_rate=8000',
                        '-t', '10', '-c:v', 'libx264', '-g', '40', '-bf', '0', '-preset', 'ultrafast',
                        '-c:a', 'pcm_mulaw', '-af', "aselect='not(between(t,4.25,4.7))',asetpts=PTS+0.03/TB",
                        str(source)], check=True, timeout=15)
        cam = dict(self.cam, url_main=str(source), audio_codec='pcm_mulaw')
        cmd = record.Recorder(cam).build_cmd(cam, recording=False)
        # The preview FIFO intentionally drops packets on overflow. Feed the
        # fixture at camera speed so this checks the timestamp gap without
        # racing the HLS writer. Keep the original input timestamps and FIFO.
        cmd.insert(cmd.index('-i'), '-re')
        subprocess.run(cmd, check=True, capture_output=True, timeout=30)
        chunks = sorted(self.picture.glob('*.ts'))
        self.assertEqual(len(chunks), 5)
        for chunk in chunks:
            self.assert_picture_audio(chunk, (640, 360), 2.0)

    def assert_picture_audio(self, chunk=None, size=(2688, 1520), seconds=1.0):
        if chunk is None:
            manifest = (self.picture / 'index.m3u8').read_text()
            self.assertNotIn('EXT-X-MAP', manifest)
            chunk = self.picture / next(line for line in manifest.splitlines() if line.endswith('.ts'))
        info = C.probe(str(chunk), rtsp=False)
        self.assertEqual(info['format']['format_name'], 'mpegts')
        video, audio = info['streams']
        self.assertEqual((video['codec_name'], video['width'], video['height']), ('h264', *size))
        self.assertEqual((audio['codec_name'], audio['profile'], audio['sample_rate'], audio['channels']),
                         ('aac', 'LC', '48000', 2))
        self.assertLess(abs(float(audio['start_time']) - float(video['start_time'])), .12)
        # Decode both streams and require actual non-silent samples, even after a FIFO restart.
        result = subprocess.run([C.FFMPEG, '-nostdin', '-v', 'error', '-xerror', '-i', str(chunk),
                                 '-map', '0:v:0', '-f', 'null', '-', '-map', '0:a:0',
                                 '-ac', '1', '-f', 's16le', 'pipe:1'], check=True,
                                stdout=subprocess.PIPE, timeout=10)
        samples = array('h', result.stdout)
        self.assertAlmostEqual(len(samples) / 48000, seconds, delta=.12)
        self.assertGreater(max(samples), 1000)

    @unittest.skipUnless(shutil.which(C.FFMPEG) and shutil.which(C.FFPROBE), 'FFmpeg required')
    def test_h264_ts_normalizes_audio_and_preserves_main_and_mp4(self):
        subprocess.run([C.FFMPEG, '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                        'testsrc2=size=2688x1520:rate=20', '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=8000',
                        '-t', '6', '-c:v', 'libx264', '-threads', '2', '-preset', 'ultrafast',
                        '-g', '20', '-bf', '0', '-c:a', 'aac', '-b:a', '24k', str(self.source)],
                       check=True, timeout=30)
        self.enterContext(patch.object(C, 'input_args',
                                      side_effect=lambda url: ['-nostdin','-re','-stream_loop','-1','-i',url]))
        writer = record.Recorder(self.cam)
        writer.start()
        self.addCleanup(writer.stop)

        def wait_for(test, seconds=12):
            until = time.monotonic() + seconds
            while time.monotonic() < until:
                if test():
                    return
                time.sleep(.1)
            self.fail(f'Timed out in recorder state {writer.state}')

        wait_for(lambda: all((folder / 'index.m3u8').exists() for folder in [self.picture, self.main])
                 and any(self.root.rglob('*.mp4')))
        pid = writer.proc.pid
        self.assert_picture_audio()
        original = self.base / 'main.mp4'
        fragment = next(s for s in (self.main / 'index.m3u8').read_text().splitlines() if s.endswith('.m4s'))
        original.write_bytes((self.main / 'init.mp4').read_bytes() + (self.main / fragment).read_bytes())
        for path in (original, next(self.root.rglob('*.mp4'))):
            streams = C.probe(str(path), rtsp=False)['streams']
            self.assertEqual([s['codec_name'] for s in streams], ['h264', 'aac'])
            self.assertEqual((streams[1]['sample_rate'], streams[1]['channels']), ('8000', 1))
        # Losing only the TS folder must leave both original outputs running.
        self.picture.rename(self.base / 'offline')
        self.picture.touch()
        before = len(list(self.root.rglob('*.mp4')))
        wait_for(lambda: len(list(self.root.rglob('*.mp4'))) >= before + 2)
        self.assertEqual(writer.proc.pid, pid)
        self.assertEqual(writer.stats['reconnects'], 0)
        self.assertTrue(record.fresh_playlist('test'))
        self.picture.unlink()
        self.picture.mkdir()
        wait_for(lambda: record.fresh_playlist('test','picture'))
        self.assertEqual(writer.proc.pid, pid)
        self.assert_picture_audio()
        writer.stop()
        self.assertFalse((self.picture / 'index.m3u8').exists())
