"""Offline time-window and real fragmented MP4 checks against temporary data."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from nvr import common as C, record_check as check, storage


class RecordCheck(unittest.TestCase):
    now = 1_700_000_000_000

    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        base = Path(temp)
        self.root = base / 'recordings'
        self.folder = self.root / 'gate/2023-11-14/18'
        self.folder.mkdir(parents=True)
        self.enterContext(patch.multiple(C, DATA_DIR=temp, LIVE_DIR=str(base/'live'), CACHE_DIR=str(base/'cache'),
            DB_PATH=str(base/'test.db'), ALLOWED_ROOTS=[str(self.root)], _local=threading.local(),
            now_ms=lambda: self.now))
        self.db = C.init_db()
        self.addCleanup(C.close_db)
        C.set_setting('root', self.root)
        self.db.execute("INSERT INTO cameras(id,name) VALUES ('gate','Gate'),('other','Other')")
        self.path = self.folder / '1700000000000-ffac448844564930-00000001.mp4'

    def index(self):
        self.db.execute("INSERT INTO segments(cam,path,start_ms,dur_ms,size) VALUES('gate',?,?,2000,?)",
                        (str(self.path), self.now - 5000, self.path.stat().st_size))
        storage.remember_file(self.path)

    def test_gaps_overlap_clock_skew_and_no_writes(self):
        self.db.executemany("INSERT INTO segments(cam,start_ms,dur_ms) VALUES('gate',?,?)",
            [(self.now + t, d) for t, d in [(-86_500_000, 3000), (-28_000, 7000),
                (-26_000, 1000), (-18_001, 1001), (-14_000, 2000), (-7000, 9000)]])
        self.db.execute("INSERT INTO segments(cam,start_ms,dur_ms) VALUES('other',?,4000)", (self.now,))
        self.db.executemany("INSERT INTO gaps(cam,start_ms,end_ms) VALUES('gate',?,?)",
                            [(self.now - 14_000, self.now - 8000), (self.now - 1000, None)])
        changes = self.db.total_changes
        result = check.check('gate')
        self.assertEqual(self.db.total_changes, changes)
        self.assertEqual(result['segments'], 5)
        self.assertEqual(result['start_ms'], self.now - 28000)
        self.assertEqual(result['ahead_ms'], 2000)
        self.assertEqual(result['gaps'], dict(count=2, total_ms=8000,
             last_start_ms=self.now-12000, last_duration_ms=5000, open=False))
        self.assertEqual(result['recorder_gaps'], dict(count=2, total_ms=7000,
             last_start_ms=self.now-1000, last_duration_ms=1000, open=True))

    def test_empty_and_window_boundary(self):
        self.assertEqual(check.check('gate')['sample']['status'], 'empty')
        cutoff = self.now - 86_400_000
        self.db.execute("INSERT INTO segments(cam,start_ms,dur_ms) VALUES('gate',?,5000)", (cutoff-1000,))
        result = check.check('gate')
        self.assertEqual(result['start_ms'], cutoff)
        self.assertEqual(result['end_ms'], cutoff+4000)
        self.assertFalse(result['gaps']['count'])

    def test_replacement_links_and_changed_mount(self):
        self.path.write_bytes(b'test')
        self.index()
        target = self.folder / 'other.mp4'
        self.path.replace(target)
        self.path.symlink_to(target)
        with patch.object(check, '_probe') as probe:
            for operation in ['link', 'size', 'root']:
                if operation == 'size':
                    self.path.unlink()
                    self.path.write_bytes(b'changed')
                elif operation == 'root':
                    C.set_setting('root', self.folder)
                result = check.check('gate')
                self.assertEqual(result['sample']['status'], 'unavailable')
                self.assertNotIn(str(self.root), json.dumps(result))
            probe.assert_not_called()
        with self.assertRaises(ValueError):
            check.check('../gate')

    def test_bounded_errors(self):
        self.path.write_bytes(b'test')
        self.index()
        with check._probe_slot:
            self.assertEqual(check.check('gate')['sample']['status'], 'busy')
        for error, code in [(subprocess.TimeoutExpired('ffprobe', 5), 'timeout'), (ValueError(), 'invalid')]:
            with patch.object(check, '_probe', side_effect=error):
                self.assertEqual(check.check('gate')['sample']['status'], code)

    @unittest.skipUnless(shutil.which(C.FFMPEG) and shutil.which(C.FFPROBE), 'FFmpeg required')
    def test_real_fragmented_mp4(self):
        subprocess.run([C.FFMPEG, '-v', 'error', '-nostdin', '-f', 'lavfi', '-i',
                        'color=c=red:s=640x360:r=12', '-f', 'lavfi', '-i', 'sine=frequency=1000',
                        '-t', '2', '-c:v', 'libx264', '-preset', 'ultrafast', '-g', '12',
                        '-c:a', 'aac', '-movflags', '+frag_keyframe+empty_moov+default_base_moof',
                        str(self.path)], check=True, timeout=15)
        self.index()
        sample = check.check('gate')['sample']
        self.assertEqual(sample['status'], 'ok', sample)
        self.assertEqual((sample['width'],sample['height']), (640,360))
        self.assertEqual((sample['video_codec'],sample['audio_codec']), ('h264','aac'))
        self.assertGreater(sample['video_frames'], 1)
        self.assertGreater(sample['audio_packets'], 1)


if __name__ == '__main__':
    unittest.main()
