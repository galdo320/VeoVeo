"""Verify the decoded playback frames, including seeks within a long GOP."""
import hashlib
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

from nvr import api, common as C


@unittest.skipUnless(shutil.which(C.FFMPEG) and shutil.which(C.FFPROBE), 'requires FFmpeg and ffprobe')
class PlaybackSeek(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        config = patch.multiple(C, DATA_DIR=temp.name, CACHE_DIR=str(self.root / 'cache'),
                                LIVE_DIR=str(self.root / 'live'), DB_PATH=str(self.root / 'db'),
                                DEFAULTS={**C.DEFAULTS, 'root':temp.name}, _local=threading.local())
        config.start()
        self.addCleanup(config.stop)
        self.db = C.init_db()
        self.addCleanup(self.db.close)
        self.start = 1700000000000

    def segment(self, with_audio=False):
        source = self.root / 'source.mp4'
        audio = ['-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=44100', '-c:a', 'aac']
        subprocess.run([C.FFMPEG, '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=128x72:rate=10',
                        *(audio if with_audio else []), '-t', '24', '-c:v', 'libx264', '-g', '100',
                        '-sc_threshold', '0', '-bf', '2' if with_audio else '0',
                        '-movflags', '+frag_keyframe+empty_moov+default_base_moof', str(source)],
                       check=True, timeout=20)
        self.register(source, self.start)
        return source

    def register(self, path, start):
        self.db.execute('INSERT INTO segments(cam,path,start_ms,dur_ms,size) VALUES(?,?,?,?,?)',
                        ('door', str(path), start, 24000, path.stat().st_size))

    @staticmethod
    def frames(path):
        result = subprocess.check_output([C.FFMPEG, '-v', 'error', '-copyts', '-i', str(path),
                                          '-map', '0:v:0', '-vsync', '0', '-f', 'framemd5', 'pipe:1'],
                                         text=True, timeout=20)
        # At 10 fps the timestamp column counts tenths of a second.
        return [(int(row[2]), row[-1].strip()) for line in result.splitlines() if not line.startswith('#')
                for row in [line.split(',')]]

    def test_keyframe_and_non_keyframe_positions(self):
        source = self.segment()
        frames = self.frames(source)
        self.assertEqual(len(frames), 240)
        following = self.root / 'next.mp4'
        shutil.copyfile(source, following)
        self.register(following, self.start + 24000)
        for tick in (0, 92, 100, 153, 230):
            with self.subTest(tenths=tick):
                clip = api.build_clip('door', self.start + tick * 100, 3000)
                actual = self.frames(clip)
                expected = (frames + frames)[tick:tick + 30]
                self.assertEqual(actual[0][0], 0)
                self.assertEqual([digest for _, digest in actual], [digest for _, digest in expected])

    def test_audio_and_reordered_video_keep_requested_presentation_time(self):
        frames = dict(self.frames(self.segment(with_audio=True)))
        for tick in (92, 153):
            with self.subTest(tenths=tick):
                clip = api.build_clip('door', self.start + tick * 100, 3000)
                self.assertEqual(self.frames(clip)[0], (0, frames[tick]))
                result = C.probe(clip, rtsp=False)
                self.assertEqual([s['codec_name'] for s in result['streams']], ['h264', 'aac'])
                for stream in result['streams']:
                    self.assertAlmostEqual(float(stream['start_time']), 0, delta=0.1)

    def test_old_cache_is_ignored_and_corrected_clip_is_reused(self):
        self.segment()
        start = self.start + 9300
        old_key = hashlib.sha256(f'door|{start}|3000'.encode()).hexdigest()[:20]
        old = Path(C.CACHE_DIR) / f'clip_{old_key}.mp4'
        old.write_bytes(b'old clip')
        corrected = api.build_clip('door', start, 3000)
        self.assertNotEqual(Path(corrected), old)
        with patch.object(subprocess, 'run', side_effect=AssertionError('expected cache hit')):
            self.assertEqual(api.build_clip('door', start, 3000), corrected)


if __name__ == '__main__':
    unittest.main()
