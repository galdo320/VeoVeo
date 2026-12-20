"""Real local stream-copy and interruption tests. No external camera access."""
import fcntl
import json
import os
from pathlib import Path
import shutil
import signal
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from nvr import common as C, record, record_health


class Continuity(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / 'video'
        self.root.mkdir()
        overrides = dict(DATA_DIR=str(self.base), LIVE_DIR=str(self.base / 'live'),
                         CACHE_DIR=str(self.base / 'cache'), KEY_PATH=str(self.base / 'key'),
                         DB_PATH=str(self.base / 'state.db'), SEGMENT_SECONDS=4,
                         _local=threading.local())
        self.enterContext(patch.multiple(C, **overrides))
        self.db = C.init_db()
        self.addCleanup(self.db.close)
        C.set_setting('root', self.root)
        self.source = self.base / 'test.mp4'
        self.db.execute("INSERT INTO cameras(id,name,url_main,video_codec) VALUES('north','North',?,'h264')",
                        (str(self.source),))
        self.cam = self.db.execute('SELECT * FROM cameras').fetchone()
        self.enterContext(patch.object(record, '_closed', record.queue.Queue(maxsize=256)))

    def generate(self):
        if not (shutil.which(C.FFMPEG) and shutil.which(C.FFPROBE)):
            self.skipTest('FFmpeg and FFprobe needed')
        subprocess.run([C.FFMPEG, '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                        'testsrc2=size=320x180:rate=10', '-t', '6', '-c:v', 'libx264',
                        '-threads', '1', '-g', '10', '-preset', 'ultrafast',
                        '-movflags', '+frag_keyframe+empty_moov+default_base_moof',
                        str(self.source)], check=True)

    def launch(self):
        self.generate()
        self.enterContext(patch.object(C, 'input_args',
                                       side_effect=lambda name: ['-nostdin', '-re', '-stream_loop', '-1', '-i', name]))
        self.rec = record.Recorder(self.cam)
        self.rec.start()
        self.addCleanup(self.rec.stop)

    def wait_for(self, predicate, timeout=12):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            sample = record_health.read('north')
            if predicate(sample):
                return sample
            time.sleep(.2)
        self.fail('Latest recorder sample: %s' % sample)

    def test_stale_writes_and_stale_worker(self):
        for stale in ['heartbeat_ms', 'last_frame_ms', 'last_write_ms']:
            sample = dict.fromkeys(['heartbeat_ms', 'last_frame_ms', 'last_write_ms'], C.now_ms())
            sample.update(state='recording', valid=True, active=True)
            record_health.publish('north', sample)
            self.assertTrue(record_health.read('north')['valid'])
            sample[stale] -= 40000
            C.set_setting('recorder_health_north', json.dumps(sample))
            self.assertFalse(record_health.read('north')['valid'])

    def test_duplicate_recorder_rejected_before_cleanup(self):
        with open(self.base / 'recorder.lock', 'a') as lease, patch.object(C, 'kill_stale') as stop:
            fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(SystemExit):
                record.main()
            stop.assert_not_called()

    def test_database_contention_defers_gap_without_failing_writer(self):
        rec = record.Recorder(self.cam)
        rec.open_gap(C.now_ms() - 12000)
        self.db.execute('PRAGMA busy_timeout=10')
        other = sqlite3.connect(C.DB_PATH)
        try:
            other.execute('BEGIN IMMEDIATE')
            rec.publish('interrupted')
            self.assertIsNotNone(rec.gap_start)
        finally:
            other.close()
        rec.close_gap(C.now_ms())
        rec.publish('recording')
        self.assertGreaterEqual(self.db.execute('SELECT end_ms - start_ms FROM gaps').fetchone()[0], 12000)

    def test_symlink_protection(self):
        (self.root / 'north').symlink_to(self.base)
        with self.assertRaises(OSError):
            record.Recorder(self.cam).build_cmd(self.cam)
        self.assertFalse((self.base / '.incoming').exists())

    def test_legacy_and_repeated_wall_hour(self):
        legacy = record.segment_start_ms('2026-12-10/03/1200.mp4')
        self.assertEqual(time.strftime('%Y-%m-%d %H:%M', time.localtime(legacy / 1000)), '2026-12-10 03:12')
        for epoch in (1793511000000, 1793514600000):
            self.assertEqual(record.segment_start_ms('2026-11-01/01/%d-12345678ab12efcd-00000002.mp4' % epoch), epoch)

    def test_recover_complete_prefix_after_power_loss_and_never_index_open_or_foreign_data(self):
        self.generate()
        folder = self.root / 'north' / '.incoming'
        folder.mkdir(parents=True)
        prefix = '1700000000000-12345678ab12efcd-'
        interrupted = folder / (prefix + '00000001.part')
        contents = self.source.read_bytes()
        interrupted.write_bytes(contents[:contents.rindex(b'mdat') + 1024])
        foreign = folder / 'user.part'
        foreign.write_bytes(contents)
        bad = folder / '1700000000000-22345678ab12efcd-00000000.part'
        bad.write_bytes(b'corrupt')
        indexer = record.Indexer()
        with patch.object(record, '_writers', {prefix}):
            indexer.scan()
            self.assertTrue(interrupted.exists())
            self.assertEqual(self.db.execute('SELECT count(*) FROM segments').fetchone()[0], 0)
        indexer.scan()
        indexer.scan()
        records = self.db.execute('SELECT path,dur_ms,size FROM segments').fetchall()
        self.assertEqual(len(records), 1)
        path, duration, size = records[0]
        self.assertGreater(duration, 3000)
        self.assertLess(duration, 6000)
        self.assertEqual(size, os.stat(path).st_size)
        self.assertEqual(self.db.execute('SELECT inode FROM recording_identity WHERE path=?', (path,)).fetchone()[0],
                         os.stat(path).st_ino)
        subprocess.run([C.FFMPEG, '-v', 'error', '-xerror', '-i', path, '-f', 'null', '-'], check=True)
        self.assertTrue(bad.exists())
        self.assertFalse(interrupted.exists())
        self.assertEqual(foreign.read_bytes(), contents)

    def test_rebuild_old_hour_in_batches_and_disambiguate_timestamp_collisions(self):
        self.generate()
        folder = self.root / 'north' / '2024-03-18' / '05'
        folder.mkdir(parents=True)
        for i in range(17):
            shutil.copyfile(self.source, folder / ('%02d00.mp4' % i))
        for token in ('a', 'b'):
            shutil.copyfile(self.source, folder / ('1710755000000-' + token * 16 + '-00000000.mp4'))
        shutil.copyfile(self.source, folder / 'personal.mp4')
        indexer = record.Indexer()
        for _ in range(5):
            indexer.scan()
        self.assertEqual(tuple(self.db.execute(
            'SELECT count(*),count(DISTINCT start_ms) FROM segments').fetchone()), (19, 19))
        self.assertEqual(self.db.execute('SELECT count(*) FROM recording_identity').fetchone()[0], 19)

    def test_fresh_recording_before_minute_closes_and_timestamped_live_output(self):
        self.enterContext(patch.object(C, 'SEGMENT_SECONDS', 60))
        self.launch()
        self.wait_for(lambda s: s['valid'] and s['last_validated_ms'] >= s['started_ms'] > 0)
        self.assertTrue(self.rec.pending.exists())
        self.assertFalse(list(self.root.rglob('*.mp4')))
        manifest = Path(C.live_dir('north', 'main')) / 'index.m3u8'
        self.wait_for(lambda s: manifest.exists())
        self.assertIn('#EXT-X-PROGRAM-DATE-TIME:', manifest.read_text())
        self.rec.stop()
        record.Indexer().scan()
        self.assertGreater(self.db.execute('SELECT COUNT(*) FROM segments').fetchone()[0], 0)

    def test_slow_media_clock_after_segment_timeout_still_closes_playable_files(self):
        self.generate()
        # No camera connection. Pace a local file at half speed so a 4 s
        # media-clock cut would otherwise take 8 s of wall time.
        self.enterContext(patch.object(C, 'input_args', side_effect=lambda _:
            ['-nostdin', '-readrate', '0.5', '-stream_loop', '-1', '-i', str(self.source)]))
        self.db.execute("UPDATE cameras SET url_main='rtsp://camera.invalid/main'")
        record_health.publish('north', dict(record_health.empty(), last_error=record.SEGMENT_STALL))
        self.rec = record.Recorder(self.cam)
        self.rec.start()
        self.addCleanup(self.rec.stop)
        self.wait_for(lambda s: s['valid'] and len(list(self.root.rglob('*.mp4'))) >= 2, timeout=14)
        self.assertEqual(self.rec.stats['reconnects'], 0)
        self.rec.stop()
        indexer = record.Indexer()
        for file in self.root.rglob('*.mp4'):
            indexer.index_one(self.cam, file)
        rows = self.db.execute('SELECT start_ms,dur_ms,path FROM segments ORDER BY start_ms').fetchall()
        self.assertGreaterEqual(len(rows), 2)
        self.assertLess(rows[0][1] + rows[1][1], 8000)
        for previous, current in zip(rows, rows[1:]):
            self.assertLessEqual(previous[0] + previous[1], current[0])
        for _, duration, path in rows:
            self.assertGreater(duration, 0)
            subprocess.run([C.FFMPEG, '-v', 'error', '-xerror', '-i', path, '-f', 'null', '-'], check=True)

    @unittest.skipUnless(shutil.which(C.FFMPEG) and shutil.which(C.FFPROBE), 'FFmpeg required')
    def test_fourteen_second_audio_dropout_does_not_restart_advancing_video(self):
        # Dropping only encoded audio reproduces a frozen aggregate out_time_us
        # and two layers of interleaving delays despite continuous video.
        source = self.base / 'audio-loss.mkv'
        subprocess.run([C.FFMPEG, '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                        'testsrc2=size=320x180:rate=20', '-f', 'lavfi', '-i', 'sine=sample_rate=8000',
                        '-t', '26', '-c:v', 'libx264', '-threads', '1', '-g', '40', '-bf', '0',
                        '-preset', 'ultrafast', '-c:a', 'aac', '-bsf:a', "noise=drop='between(pts*tb,3,17)'",
                        str(source)], check=True, timeout=15)
        self.enterContext(patch.object(C, 'SEGMENT_SECONDS', 60))
        self.enterContext(patch.object(C, 'input_args', side_effect=lambda url: ['-nostdin', '-re', '-i', url]))
        self.db.execute("UPDATE cameras SET url_main=?,audio=1,audio_codec='aac'", (str(source),))
        self.rec = record.Recorder(self.cam)
        self.rec.start()
        self.addCleanup(self.rec.stop)
        self.wait_for(lambda s: s['valid'])
        self.wait_for(lambda s: self.rec.frames >= 380 or s['reconnects'], timeout=24)
        self.assertEqual(self.rec.stats['reconnects'], 0)
        self.rec.stop()
        self.assertEqual(self.db.execute('SELECT count(*) FROM gaps').fetchone()[0], 0)
        record.Indexer().scan()
        path, = self.root.rglob('*.mp4')
        packets = json.loads(subprocess.check_output(
            [C.FFPROBE, '-v', 'error', '-show_entries', 'packet=stream_index,pts_time',
             '-of', 'json', str(path)], timeout=10))['packets']
        video, audio = ([float(p['pts_time']) for p in packets if p['stream_index'] == i] for i in (0, 1))
        self.assertGreaterEqual(len(video), 380)
        # The first frame includes the 128 ms AAC encoder priming period.
        self.assertLess(video[1] - video[0], .21)
        self.assertLess(max(b-a for a, b in zip(video[1:], video[2:])), .06)
        self.assertLess(audio[0], 1)
        self.assertGreater(audio[-1], 17)
        self.assertGreater(max(b-a for a, b in zip(audio, audio[1:])), 12)

    def test_broken_preview_does_not_restart_writer(self):
        dest = Path(C.live_dir('north', 'main'))
        dest.parent.mkdir(parents=True)
        dest.write_text('Not a writable HLS folder')
        self.launch()
        self.wait_for(lambda s: s['valid'] and s['pending_bytes'] > 0)
        first = self.rec.proc.pid
        self.wait_for(lambda s: len(list(self.root.rglob('*.mp4'))) >= 2)
        self.assertEqual(first, self.rec.proc.pid)
        self.assertFalse(record.fresh_playlist('north'))
        dest.unlink()
        self.wait_for(lambda s: record.fresh_playlist('north') and s['valid'])
        self.assertEqual(first, self.rec.proc.pid)
        self.assertEqual(record_health.read('north')['reconnects'], 0)
        for path in self.root.rglob('*.mp4'):
            self.assertEqual(record.movie_duration(path), 4000)

    def test_detached_storage_and_recovery(self):
        self.launch()
        self.wait_for(lambda s: s['valid'])
        self.root.rename(self.base / 'detached')
        self.wait_for(lambda s: s['state'] == 'blocked' and not s['valid'])
        self.assertFalse(self.root.exists())
        (self.base / 'detached').rename(self.root)
        self.wait_for(lambda s: s['valid'] and s['reconnects'] >= 1, timeout=18)
        self.assertEqual(self.db.execute('SELECT count(*) FROM gaps WHERE end_ms IS NULL').fetchone()[0], 0)

    @unittest.skipUnless(hasattr(signal, 'SIGSTOP'), 'POSIX signal unavailable')
    def test_stalled_input_is_reaped_and_gap_is_closed(self):
        self.launch()
        self.wait_for(lambda s: s['valid'])
        first = self.rec.proc
        first.send_signal(signal.SIGSTOP)
        self.wait_for(lambda s: not s['valid'] and s['state'] == 'interrupted')
        self.wait_for(lambda s: s['valid'] and s['reconnects'] == 1, timeout=25)
        self.assertIsNotNone(first.poll())
        self.assertNotEqual(first.pid, self.rec.proc.pid)
        gap = self.db.execute('SELECT end_ms - start_ms FROM gaps WHERE cam=?', ('north',)).fetchone()
        self.assertGreater(gap[0], 10000)


if __name__ == '__main__':
    unittest.main()
