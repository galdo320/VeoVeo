"""Exercise the FFmpeg outputs on temporary media, without network or camera access."""
import threading
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from nvr import common as C
from nvr import motion, record, storage


class WorkerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        overrides = {name: str(self.root / d) for name, d in [
            ('DATA_DIR', 'data'), ('LIVE_DIR', 'live'), ('DB_PATH', 'data/db.sqlite'),
            ('CACHE_DIR', 'live/cache'), ('KEY_PATH', 'data/key')]}
        patcher = patch.multiple(C, **overrides, SEGMENT_SECONDS=4)
        patcher.start()
        self.addCleanup(patcher.stop)
        db = patch.object(C, '_local', threading.local())
        db.start()
        self.addCleanup(db.stop)
        C.init_db()
        self.addCleanup(C.db().close)
        self.recordings = self.root / 'recordings'
        self.recordings.mkdir()
        C.set_setting('root', self.recordings)

    def test_storage_unavailable(self):
        path = self.recordings / 'old.mp4'
        path.write_bytes(b'old')
        C.db().executemany('INSERT INTO segments(cam,path,start_ms,dur_ms,size) VALUES (?,?,?,?,?)',
                           [('gate', str(path), 1, 50, 3), ('gate', str(self.recordings / 'new.mp4'), 51, 50, 3)])
        C.set_setting('retention_mode', 'free')
        for total in (0, 50 * storage.GB):
            with patch.object(C, 'disk_usage', return_value=(total, 0, total)):
                self.assertEqual(storage.run_once()['removed'], 0)
                self.assertTrue(path.exists())

    def test_worker_reconfiguration(self):
        C.db().execute("INSERT INTO cameras(id,name) VALUES ('gate','Gate')")
        for service, worker, starts in [(record, 'Recorder', 4), (motion, 'MotionWorker', 2)]:
            C.db().execute('UPDATE cameras SET audio=1,recording=1,enabled=1')
            C.set_setting('reconnect_gate', 0)
            edits = iter([
                "UPDATE cameras SET name='Gate 2'",
                'UPDATE cameras SET recording=0',
                'UPDATE cameras SET audio=0',
                "UPDATE settings SET v='1' WHERE k='reconnect_gate'",
                'UPDATE cameras SET enabled=0',
            ])

            def tick(_seconds):
                query = next(edits, None)
                if query is None:
                    raise KeyboardInterrupt
                C.db().execute(query)

            with patch.object(C, 'kill_stale', return_value=0), patch.object(record, 'Indexer'), \
                    patch.object(service, worker) as mock, patch.object(service, 'time') as timer:
                timer.sleep.side_effect = tick
                try:
                    if service is record:
                        stopping = threading.Event()
                        with patch.object(stopping, 'wait', side_effect=tick):
                            record.supervise(stopping)
                    else:
                        service.main()
                except KeyboardInterrupt:
                    pass
                self.assertEqual(mock.return_value.start.call_count, starts)
                self.assertEqual(mock.return_value.stop.call_count, starts)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg required')
    def test_streams(self):
        source = self.root / 'camera.mp4'
        sub = self.root / 'low.mp4'
        subprocess.run([C.FFMPEG, '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=480x270:rate=12',
                        '-f', 'lavfi', '-i', 'sine=frequency=400', '-t', '40',
                        '-c:v', 'libx264', '-g', '12', '-preset', 'ultrafast', '-c:a', 'aac', str(source)], check=True)
        subprocess.run([C.FFMPEG, '-v', 'error', '-i', str(source), '-an', '-vf', 'scale=320:180',
                        '-c:v', 'libx264', '-g', '12', '-preset', 'ultrafast', str(sub)], check=True)
        C.db().execute("INSERT INTO cameras(id,name,url_main,url_sub,audio_codec,video_codec) VALUES (?,?,?,?,?,?)",
                       ('gate', 'Gate', str(source), str(sub), 'aac', 'h264'))
        cam = C.db().execute('SELECT * FROM cameras').fetchone()
        main_hls = Path(C.live_dir('gate', 'main')) / 'index.m3u8'
        sub_hls = Path(C.live_dir('gate', 'sub')) / 'index.m3u8'
        snapshot = main_hls.parent.parent / 'snapshot.jpg'

        def check_hls(playlist, expected_tracks):
            manifest = playlist.read_text()
            self.assertIn('init.mp4', manifest)
            chunk = next(line for line in manifest.splitlines() if line.endswith('.m4s'))
            clip = self.root / 'probe.mp4'
            clip.write_bytes((playlist.parent / 'init.mp4').read_bytes() + (playlist.parent / chunk).read_bytes())
            streams = C.probe(str(clip), rtsp=False)['streams']
            self.assertEqual([s['codec_name'] for s in streams], expected_tracks)

        def wait_for(predicate, timeout=15):
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                if predicate():
                    return
                time.sleep(.25)
            self.fail('Timed out waiting for %s' % predicate)

        with patch.object(C, 'input_args', side_effect=lambda filename: ['-nostdin', '-re', '-i', filename]):
            recorder = record.Recorder(cam)
            recorder.start()
            try:
                wait_for(lambda: recorder.state == 'recording')
                check_hls(main_hls, ['h264', 'aac'])
                other = motion.MotionWorker(cam)
                other.start()
                try:
                    wait_for(lambda: sub_hls.exists() and snapshot.exists())
                    self.assertTrue(snapshot.read_bytes().startswith(b'\xff\xd8'))
                    check_hls(sub_hls, ['h264'])
                    wait_for(lambda: getattr(other, 'pending_thumb', None))
                finally:
                    other.stop()
                event = C.db().execute('SELECT * FROM events WHERE cam=?', ('gate',)).fetchone()
                self.assertIsNotNone(event)
                self.assertTrue(Path(event['thumb']).is_file())
                # REC is valid as soon as fragments advance. The first closed
                # segment is only published after the next segment boundary.
                wait_for(lambda: any(self.recordings.rglob('*.mp4')))
                indexer = record.Indexer()
                indexer.scan()
                indexer.scan()
                self.assertGreater(C.db().execute('SELECT count(*) FROM segments').fetchone()[0], 0)
            finally:
                recorder.stop()
            C.db().execute("UPDATE cameras SET recording=0, url_sub='', audio=0")
            cam = C.db().execute('SELECT * FROM cameras').fetchone()
            paused = record.Recorder(cam)
            before = sorted(self.recordings.rglob('*.mp4'))
            paused.start()
            try:
                wait_for(lambda: paused.state == 'streaming')
                check_hls(main_hls, ['h264'])
                previous = snapshot.stat().st_mtime
                local = motion.MotionWorker(cam)
                local.start()
                try:
                    wait_for(lambda: snapshot.stat().st_mtime > previous)
                    self.assertFalse(sub_hls.exists())
                    self.assertEqual(before, sorted(self.recordings.rglob('*.mp4')))
                finally:
                    local.stop()
            finally:
                paused.stop()


if __name__ == '__main__':
    unittest.main()
