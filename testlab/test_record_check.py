"""Offline time-window and real fragmented MP4 checks against temporary data."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from nvr import common as C, record, record_check as check, storage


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

    def test_gap_and_overlap_are_reported_separately(self):
        base = self.now - 600_000
        def add(offset):
            self.db.execute("INSERT INTO segments(cam,start_ms,dur_ms) VALUES('gate',?,60000)", (base+offset,))
        add(0)
        add(72_700)
        self.assertIsNone(check.check('gate')['overlap_after_last_gap_ms'])
        add(120_000)
        add(180_000)
        result = check.check('gate')
        self.assertEqual(result['gaps']['total_ms'], 12_700)
        self.assertEqual(result['overlap_after_last_gap_ms'], 12_700)
        add(252_700)
        self.assertIsNone(check.check('gate')['overlap_after_last_gap_ms'])
        add(312_700)
        result = check.check('gate')
        self.assertEqual(result['gaps']['total_ms'], 25_400)
        self.assertEqual(result['overlap_after_last_gap_ms'], 0)

    def test_clock_selection_needs_both_a_same_writer_pair_and_bad_media_clock(self):
        base = self.now - 300_000
        for seq, (offset, duration) in enumerate([(0, 60), (48, 72), (132, 48)]):
            start = base + offset * 1000
            path = self.folder / f'{start}-12345678abcdef00-{seq:08d}.mp4'
            path.write_bytes(b'invalid')
            self.db.execute("INSERT INTO segments(cam,path,start_ms,dur_ms,size) VALUES('gate',?,?,?,7)",
                            (str(path), start, duration * 1000))
            storage.remember_file(path)
        before = self.db.total_changes
        self.assertFalse(check.needs_arrival_clock('gate'))
        report = check.check('gate')
        self.assertEqual(report['overlap_before_last_gap_ms'], 12000)
        self.assertEqual(report['gaps']['total_ms'], 12000)
        with patch.object(check, '_broken_cadence', return_value=True) as probe:
            self.assertTrue(check.needs_arrival_clock('gate'))
            self.assertFalse(check.needs_arrival_clock('other'))
            probe.assert_called_once()
            self.assertEqual(self.db.total_changes, before)
            self.db.execute("UPDATE segments SET path=replace(path,'12345678abcdef00','22345678abcdef00') "
                            "WHERE start_ms=?", (base,))
            self.assertFalse(check.needs_arrival_clock('gate'))
            probe.assert_called_once()

    def test_bad_clock_requires_both_a_hold_and_compressed_samples(self):
        def broken(samples):
            with (patch.object(check.filmstrip, '_metadata', return_value=[
                        (b'moov', 0, 8, b''), (b'moof', 8, 8, b'')]),
                  patch.object(check.filmstrip, '_tracks', return_value=((1,10000),(2,16000))),
                  patch.object(check.filmstrip, '_boxes', return_value=[(b'traf',0,b'')]),
                  patch.object(check.filmstrip, '_run', return_value=(1,0,samples))):
                return check._broken_cadence(0)
        self.assertFalse(broken([500]*500))
        self.assertFalse(broken([500]*100 + [100000] + [500]*100))
        self.assertFalse(broken([1]*200 + [500]*100))
        self.assertTrue(broken([500]*100 + [100000] + [1]*200))

    def test_clock_is_scoped_to_affected_rtsp_writer(self):
        cam = dict(self.db.execute("SELECT * FROM cameras WHERE id='gate'").fetchone())
        cam.update(url_main='rtsp://localhost/stream', video_codec='h264', audio_codec='aac')
        with patch.object(check, 'needs_arrival_clock', return_value=True) as detect:
            writer = record.Recorder(cam)
            for recording, codec, expected in [(False,'h264','0'),(True,'hevc','0'),
                                                (True,'h264','1'),(True,'h264','1')]:
                cmd = writer.build_cmd(dict(cam,video_codec=codec), recording)
                self.assertEqual(cmd[cmd.index('-use_wallclock_as_timestamps')+1], expected)
                self.assertEqual(writer.stats['arrival_clock'], expected == '1')
                self.assertEqual(cmd[cmd.index('-c:v')+1], 'copy')
                observe = recording and codec == 'h264'
                self.assertEqual(writer.stats['rtp_monitor'], observe)
                self.assertEqual(cmd[cmd.index('-loglevel')+1], 'warning' if observe else 'error')
                for flag, value in (('-thread_queue_size', '128'), ('-reorder_queue_size', '2')):
                    if observe:
                        self.assertLess(cmd.index(flag), cmd.index('-i'))
                        self.assertEqual(cmd[cmd.index(flag)+1], value)
                    else:
                        self.assertNotIn(flag, cmd)
                if recording:
                    self.assertEqual(cmd[cmd.index('-c:a')+1], 'copy')
            detect.assert_called_once_with('gate')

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


class CompareInputs(unittest.TestCase):
    def test_split_start_codes_ignore_headers_and_unfinished_tail(self):
        start = b'\0\0\1'
        raw = start + b'\x67header' + start + b'\x65first\0' + start + b'\x41second' + start + b'\x41tail'
        for step in (1, 2, 3, 7, len(raw)):
            seq = check._Slices()
            for n in range(0, len(raw), step):
                seq.feed(raw[n:n+step])
            self.assertEqual(seq.items, [(5, check.hashlib.sha256(b'\x65first').digest()),
                                         (1, check.hashlib.sha256(b'\x41second').digest())])
        with self.assertRaises(ValueError):
            seq.feed(b'x' * (4*1024**2 + 1))

    def test_overlap_skips_unshared_edges_and_reports_only_counts(self):
        stream = [(5 if n % 10 == 0 else 1, str(n)) for n in range(70)]
        self.assertEqual(check._overlap(stream[:-5], stream[4:]), dict(
            status='equal', matches=61, idrs=6, camera_only=0, recorder_only=0))
        edited = stream[:20] + [(5, 'partial')] + stream[22:]
        self.assertEqual(check._overlap(stream, edited), dict(
            status='different', matches=68, idrs=6, camera_only=2, recorder_only=1))
        for other in (stream[::-1], stream[:10], [stream[0]]*100):
            self.assertEqual(check._overlap(stream, other), {'status':'unaligned'})

    def test_compare_shorter_idr_slices_at_anchored_positions(self):
        prefix, tail = b'\x65' + b'x'*300, b'z'*300
        full = prefix + b'm'*1400 + tail
        def sample(*slices):
            s = check._Slices()
            units = [b'\x41frame%d' % n for n in range(80)]
            units[32:33] = slices
            s.feed(b'\x00\x00\x01' + b'\x00\x00\x01'.join(units))
            return s
        def compare(a, b):
            return check._overlap(a.items, b.items, edges=(a.edges, b.edges))
        direct = sample(full)
        report = compare(direct, sample(prefix + tail))
        self.assertEqual(report['recorder_shorter'], 1)
        self.assertEqual(report['same_ends'], 1)
        self.assertEqual(report['camera_shorter'], 0)
        self.assertNotIn('xxxx', json.dumps(report))
        report = compare(sample(full[:-500]), direct)
        self.assertEqual(report['camera_shorter'], 1)
        self.assertEqual(report['same_ends'], 0)
        for other in (sample(), sample(full[0:1] + b'k'*700), sample(prefix+tail, prefix),
                      sample(prefix+tail, prefix+tail), sample(prefix + b'k'*1400 + tail)):
            report = compare(direct, other)
            self.assertEqual(report['unpaired'], 1)
            self.assertEqual(report['recorder_shorter'] + report['camera_shorter'], 0)
        self.assertEqual(compare(direct, direct)['same_ends'], 0)

    def test_probe_counts_only_complete_rtp_messages(self):
        warnings = check._VideoGaps()
        warnings.feed(b'ignored'*3000 + b'\n[rtsp] RTP: mis')
        self.assertEqual(warnings.missing, 0)
        warnings.feed(b'sed 12 packets\r\nRTP: missed 1 packet\nRTP: missed 18 packets extra\n')
        self.assertEqual(warnings.missing, 13)
        self.assertEqual(warnings.partial, b'')

    def test_comparison_only_while_writer_is_healthy_and_single_reader(self):
        from nvr import record_health
        with check._compare_slot, patch.object(C, 'spawn') as spawn:
            self.assertEqual(check.compare_inputs('gate'), {'status': 'busy'})
            spawn.assert_not_called()
        with patch.object(C, 'db') as db, patch.object(record_health, 'read', return_value={'valid': False}), \
                patch.object(C, 'spawn') as spawn:
            db.return_value.execute.return_value.fetchone.return_value = {'video_codec': 'h264'}
            self.assertEqual(check.compare_inputs('gate'), {'status': 'stopped'})
            spawn.assert_not_called()

    def test_stop_and_close_both_readers_on_writer_restart(self):
        from nvr import record_health
        pipes = []
        def open_pipe(*args, **kwargs):
            import os
            from types import SimpleNamespace
            read, write = os.pipe()
            pipes.append(write)
            self.addCleanup(os.close, write)
            stderr = None
            if kwargs['stderr'] == subprocess.PIPE:
                err, writer = os.pipe()
                self.addCleanup(os.close, writer)
                stderr = os.fdopen(err, 'rb')
                self.assertIn('-allowed_media_types', args[0])
                self.assertEqual(args[0][args[0].index('-allowed_media_types')+1], 'video')
            return SimpleNamespace(stdout=os.fdopen(read,'rb'), stderr=stderr)
        with patch.object(C, 'spawn', side_effect=open_pipe), patch.object(record, 'end_process') as stop, \
                patch.object(record_health, 'read', return_value={'valid': True,'started_ms': 2}):
            self.assertEqual(check._sample_inputs('gate', '', [], {'started_ms':1}, seconds=0),
                             {'status':'stopped'})
            self.assertEqual(stop.call_count, 2)
            self.assertTrue(all(call.args[0].stdout.closed for call in stop.call_args_list))
            self.assertTrue(stop.call_args_list[0].args[0].stderr.closed)


if __name__ == '__main__':
    unittest.main()
