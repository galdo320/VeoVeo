"""Recover thumbnails from the recorder's alternate HLS output without a camera."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from nvr import common as C, motion


class MotionFallbackTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(C, 'LIVE_DIR', root))
        self.cam = dict(id='test', name='Test', enabled=True, video_codec='h264', secret=None,
                        url_main='unused', url_sub='', zones='[]', sensitivity=50, motion_enabled=False)
        self.worker = motion.MotionWorker(self.cam)
        self.main = Path(C.live_dir('test', 'main')) / 'index.m3u8'
        self.picture = Path(C.live_dir('test', 'picture')) / 'index.m3u8'
        for path in (self.main, self.picture):
            path.parent.mkdir(parents=True)

    def test_only_fresh_compatible_playlists(self):
        self.assertIsNone(self.worker.local_playlist(self.cam))
        self.picture.touch()
        self.assertEqual(self.worker.local_playlist(self.cam), 'picture')
        self.assertIsNone(self.worker.local_playlist(dict(self.cam, video_codec='hevc')))
        self.main.touch()
        self.assertEqual(self.worker.local_playlist(self.cam), 'main')
        self.assertEqual(self.worker.local_playlist(self.cam, failed='main'), 'picture')
        os.utime(self.picture, (1, 1))
        self.assertEqual(self.worker.local_playlist(self.cam, failed='main'), 'main')
        os.utime(self.main, (1, 1))
        self.assertIsNone(self.worker.local_playlist(self.cam))

    def test_reconnecting_main_takes_priority_over_new_substream_despite_recent_playlist(self):
        self.main.touch()
        self.cam['url_sub'] = 'unused-sub'
        self.enterContext(patch.object(self.worker, 'cam', return_value=self.cam))
        self.enterContext(patch.object(C, 'set_worker_state'))
        state = dict(active=True, valid=False, state='reconnecting', last_frame_ms=0, started_ms=1)
        self.enterContext(patch.object(motion.record_health, 'read', return_value=state))
        self.enterContext(patch.object(self.worker.stop_flag, 'wait', side_effect=lambda _:self.worker.stop_flag.set()))
        spawn = self.enterContext(patch.object(C, 'spawn'))
        self.worker.supervise()
        spawn.assert_not_called()

    @unittest.skipUnless(shutil.which(C.FFMPEG), 'FFmpeg required')
    def test_broken_main_retries_local_picture_and_writes_snapshot(self):
        subprocess.run([C.FFMPEG, '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                        'testsrc2=size=320x180:rate=10', '-t', '4', '-c:v', 'libx264',
                        '-preset', 'ultrafast', '-g', '20', '-f', 'hls', str(self.picture)],
                       check=True, timeout=15)
        # A new manifest alone does not guarantee decodable fMP4 fragments.
        self.main.write_text('broken manifest')
        snapshot = self.main.parent.parent / 'snapshot.jpg'
        self.enterContext(patch.object(self.worker, 'cam', return_value=self.cam))
        self.enterContext(patch.object(C, 'set_worker_state'))
        connection = self.enterContext(patch.object(C, 'input_args'))
        spawn = self.enterContext(patch.object(C, 'spawn', wraps=C.spawn))
        self.worker.start()
        self.addCleanup(self.worker.stop)
        deadline = time.monotonic() + 10
        while not snapshot.exists() and time.monotonic() < deadline:
            time.sleep(.1)
        self.assertTrue(snapshot.is_file())
        self.assertTrue(snapshot.read_bytes().startswith(b'\xff\xd8'))
        connection.assert_not_called()
        commands = [call.args[0] for call in spawn.call_args_list]
        self.assertEqual([Path(cmd[cmd.index('-i') + 1]) for cmd in commands], [self.main, self.picture])
        for cmd in commands:
            self.assertEqual(cmd[cmd.index('-protocol_whitelist') + 1], 'file')


if __name__ == '__main__':
    unittest.main()
