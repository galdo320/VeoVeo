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

    def _motion_events(self, frames, zones='[]'):
        worker = motion.MotionWorker(self.cam)
        cam = dict(self.cam, motion_enabled=True, min_duration=1, cooldown=0, zones=zones)
        source = iter([f.tobytes() for f in frames] + [None])
        with patch.object(worker, 'cam', return_value=cam), patch.object(C, 'set_worker_state'), \
                patch.object(worker, 'read_exact', side_effect=source), \
                patch.object(worker, 'analysis_marker'), patch.object(worker, 'save_thumb'), \
                patch.object(worker, 'close_event') as close, patch.object(motion, 'time') as timer:
            timer.monotonic.return_value = 20
            timer.time.side_effect = [1000+i/4 for i in range(len(frames))]
            worker.detect_loop()
            return [call.args[1:3] for call in close.call_args_list]

    def test_textured_lower_edge_does_not_hide_an_object_above_it(self):
        import numpy as np
        y,x = np.indices((motion.H,motion.W))
        background = (30+195*((y//2)%2)).astype(np.uint8)
        background[-4:] = (40+(37*(x//2))%161+2*(179-y))[-4:]
        self.assertTrue(motion.ai_vision.smeared(background[:,::2], thumbnail=True))
        subject = background.copy()
        subject[50:110,90:230] = 125
        frames = [background]*4 + [subject]*8 + [background]*12
        self.assertEqual(self._motion_events(frames), [(1001000, 1002750)])
        self.assertFalse(self._motion_events(frames, '[{"x":0.2,"y":0.2,"w":0.6,"h":0.6}]'))

    def test_changing_damage_and_restored_rows_do_not_trigger_motion(self):
        import numpy as np
        rng = np.random.default_rng(36)
        original = rng.integers(20,232,size=(motion.H,motion.W),dtype=np.uint8)
        restored = original.copy()
        restored[-80:] = 255 - restored[-80:]
        strips = []
        for height in (8, 80, 32, 80, 80, 80, 80, 80, 80, 80):
            frame = original.copy()
            frame[-height:] = rng.integers(20,232,size=motion.W,dtype=np.uint8)
            self.assertTrue(motion.ai_vision.smeared(frame[:,::2], thumbnail=True))
            strips.append(frame)
        self.assertFalse(self._motion_events([original]*4 + strips + [restored]*12))
        subject = strips[-1].copy()
        subject[20:84,90:230] = 20
        self.assertEqual(self._motion_events([original]*4 + [subject]*8 + strips),
                         [(1001000, 1002750)])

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
