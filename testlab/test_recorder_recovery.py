"""Deterministic writer recovery tests with no camera or network required."""
import io
import unittest
from unittest.mock import Mock, patch

from nvr import common as C, record, record_health


class WriterRecovery(unittest.TestCase):
    def setUp(self):
        self.camera = dict(id='gate', name='Gate', recording=True, enabled=True, video_codec='h264')
        self.enterContext(patch.object(record_health, 'read', return_value=record_health.empty()))
        self.writer = record.Recorder(self.camera)
        self.writer.flush_gap = Mock()
        self.enterContext(patch.object(C, 'set_worker_state'))
        self.enterContext(patch.object(record_health, 'publish'))
        self.enterContext(patch.object(record, 'storage_ready', return_value=True))
        self.now = 100.
        self.enterContext(patch.object(record.time, 'monotonic', side_effect=lambda: self.now))

    def run_reports(self, reports):
        """One second per poll, via the actual FFmpeg progress parser."""
        w = self.writer
        w.proc = Mock()
        w.proc.poll.side_effect = [None] * len(reports) + [0]
        w.proc.stdout.read.return_value = b''
        w.proc.stderr.read.side_effect = reports

        def tick(delay):
            self.now += 1

        w.stop_flag.wait = tick
        with patch.object(record.os, 'set_blocking'):
            return w.watchdog(True, False)

    def test_first_frame_survives_zero_frames_and_early_audio_time(self):
        for initial in (b'frame=0\nout_time_us=0\n', b'frame=0\nout_time_us=64000\n',
                        b'out_time_us=64000\n'):
            with self.subTest(initial=initial):
                start = self.now
                reason = self.run_reports([initial, b'frame=1\nout_time_us=0\n'])
                self.assertEqual(reason, 'Video connection ended')
                self.assertEqual(self.writer.last_progress, start + 2)
                self.assertEqual(self.writer.last_frames, 1)
                self.assertEqual(self.writer.last_pts, 0)
                self.assertGreater(self.writer.stats['last_frame_ms'], 0)

    def test_zero_frames_cannot_advance_or_shorten_startup_timeout(self):
        reason = self.run_reports([f'frame=0\nout_time_us={i*1000000}\n'.encode() for i in range(20)])
        self.assertEqual(reason, 'Camera timestamps or video frames stopped advancing')
        self.assertEqual(self.now, 116)
        self.assertEqual(self.writer.last_progress, 100)
        self.assertEqual(self.writer.stats['last_frame_ms'], 0)
        self.assertEqual(self.writer.epoch, 0)

    def test_one_frame_and_continued_audio_still_time_out(self):
        reason = self.run_reports([f'frame=1\nout_time_us={i*1000000}\n'.encode() for i in range(20)])
        self.assertEqual(reason, 'Camera timestamps or video frames stopped advancing')
        self.assertEqual(self.now, 117)
        self.assertEqual(self.writer.last_progress, 101)

    def test_camera_clock_reset_requires_fresh_frames_and_a_new_advancing_timestamp(self):
        writer = self.writer
        writer.last_pts = writer.last_frames = -1
        writer.epoch = 0

        def report(frame, stamp):
            self.now += 1
            writer.progress(f'frame={frame}')
            writer.progress(f'out_time_us={stamp}')
            return writer.last_progress

        first = report(100, 300000000)
        self.assertEqual(report(120, 1000000), first)
        self.assertEqual(report(120, 2000000), first)
        self.assertEqual(report(140, 1000000), first)
        self.assertGreater(report(140, 2000000), first)
        self.assertEqual(writer.stats['fps'], 20)

    def test_delayed_poll_reads_newly_completed_fragment_before_declaring_stall(self):
        writer = self.writer
        writer.proc = Mock()
        writer.proc.poll.side_effect = [None, 0]
        writer.pending = Mock()
        writer.pending.stat.return_value.st_size = 128
        writer.stop_flag.wait = Mock(return_value=False)

        def late_poll():
            self.now += 25
            writer.frames = 500
            writer.last_progress = self.now
            writer.verified = True

        writer.drain_reports = late_poll
        with patch.object(record.os, 'set_blocking'), patch.object(record, 'complete_prefix', return_value=128):
            writer.watchdog(True, False)
        self.assertEqual(writer.state, 'recording')
        self.assertEqual(writer.fragment, 128)

    def test_frozen_audio_clock_needs_both_new_frames_and_a_verified_fragment(self):
        w = self.writer
        w.verified = True
        w.last_progress = w.rate_start = self.now
        w.last_pts = w.last_frames = -1
        w.epoch = w.fragment = w.byte_count = 0
        w.progress('frame=40')
        w.progress('out_time_us=2000000')
        self.now += 2
        w.progress('frame=80')
        w.progress('out_time_us=2000000')
        self.assertEqual(w.last_progress, 100)
        self.now += 1
        w.note_write(500, None)
        self.assertEqual(w.last_progress, 102)
        self.now += 5
        w.progress('frame=80')
        w.progress('out_time_us=2000000')
        w.note_write(600, None)
        self.assertEqual(w.last_progress, 102)
        # Late audio catches up. It cannot claim a new video frame.
        w.progress('out_time_us=8000000')
        self.assertEqual(w.last_progress, 102)
        w.progress('frame=81')
        w.note_write(600, None)
        self.assertEqual(w.last_progress, 102)

    def test_slow_connection_timeouts_do_not_add_30_seconds_to_retries(self):
        w = self.writer
        w.cam = lambda: self.camera
        w.build_cmd = Mock(return_value=[])
        delays = []

        def wait(delay):
            delays.append(delay)
            if len(delays) == 8:
                w.stop_flag.set()

        def watch(*args):
            self.now += 10
            return 'Camera connection timed out'

        w.watchdog = watch
        w.stop_flag.wait = wait
        with patch.object(record.LiveTap, 'open', return_value=None), \
             patch.object(record, 'clear_playlist'), patch.object(C, 'spawn'), patch.object(C, 'log'):
            w.supervise()
        self.assertEqual(delays, [.5]*8)
        self.assertFalse(w.stats['valid'])
        self.assertEqual(w.stats['reconnects'], 8)

    def test_offline_input_retries_with_tap_and_measures_full_recovery(self):
        writer = self.writer
        writer.cam = lambda: self.camera
        writer.build_cmd = Mock(return_value=[])
        writer.stats['reconnects'] = 5
        delays, samples = [], []

        def wait(delay):
            delays.append(delay)
            self.now += delay
            if len(delays) > 3:
                writer.stop_flag.set()

        def spawn(*args, **kwargs):
            error = b'Error opening input: Connection refused\n' if delays else b''
            return Mock(stdout=io.BytesIO(), stderr=io.BytesIO(error), returncode=1)

        def watch(*args):
            writer.buffers = {writer.proc.stdout: b'', writer.proc.stderr: b''}
            if not delays or len(delays) == 3:
                writer.frames = 40
                writer.verified = True
                self.now += 2
                writer.publish('recording')
                if delays:
                    writer.stop_flag.set()
            return 'Video connection ended'

        writer.watchdog = watch
        writer.stop_flag.wait = wait
        record_health.publish.side_effect = lambda cid, sample: samples.append(sample.copy())
        with patch.object(record.LiveTap, 'open', return_value=Mock(write_fd=7)), \
             patch.object(record, 'clear_playlist'), patch.object(C, 'spawn', side_effect=spawn), \
             patch.object(C, 'log'):
            writer.supervise()
        self.assertEqual(delays, [.25, .5, 1])
        self.assertEqual([call.kwargs['tap_fd'] for call in writer.build_cmd.call_args_list], [7] * 4)
        self.assertEqual(samples[-2]['last_recovery_ms'], 0)
        self.assertEqual(samples[-1]['last_recovery_ms'], 3750)
        self.assertGreater(samples[-1]['last_reconnect_ms'], 0)
        self.assertEqual(samples[-1]['reconnects'], 8)
        self.assertEqual(samples[-1]['last_error'], 'Camera connection refused')

    def test_diagnostics_never_include_raw_input_messages(self):
        for suffix, expected in [('401 Unauthorized', 'Camera rejected access'),
                                 ('Connection reset by peer', 'Camera connection reset'),
                                 ('Connection timed out', 'Camera connection timed out'),
                                 ('Network is unreachable', 'Camera network unreachable'),
                                 ('Unrecognized option', '')]:
            self.assertEqual(record.input_failure('private address and arguments: ' + suffix), expected)

    def test_startup_failure_never_reads_a_blocking_descriptor_during_cleanup(self):
        writer = self.writer
        writer.proc = Mock()
        writer.proc.stderr.read.return_value = b''
        with patch.object(record.os, 'set_blocking', side_effect=[None, OSError()]):
            with self.assertRaises(OSError):
                writer.watchdog(True, False)
        writer.drain_reports()
        writer.proc.stderr.read.assert_called_once()
        writer.proc.stdout.read.assert_not_called()
