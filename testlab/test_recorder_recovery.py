"""Deterministic writer recovery tests with no camera or network required."""
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from nvr import common as C, record, record_health


class ClosedFileTiming(unittest.TestCase):
    """Pass real CSV records through a single read, without using a camera."""
    epoch = 1700000000000

    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(record_health, 'read', return_value=record_health.empty()))
        self.enterContext(patch.object(record, '_closed', record.queue.Queue()))
        self.writer = w = record.Recorder(dict(id='gate', recording=True))
        w.stats['started_ms'] = w.epoch = self.epoch
        w.last_start = 0
        w.prefix = f'{self.epoch}-12345678abcdef00-'
        w.pending = folder / (w.prefix + '00000000.part')
        w.note_write = Mock()
        self.starts = []

        def finish(cam, path, start):
            self.starts.append(start - self.epoch)
            return path

        self.enterContext(patch.object(record, 'finish_segment', side_effect=finish))

    def report(self, at_ms, *writes_ms):
        w = self.writer
        lines = []
        for i, stamp in enumerate(writes_ms, len(self.starts)):
            path = w.pending.with_name(w.prefix + f'{i:08d}.part')
            path.write_bytes(b'sample')
            when = (self.epoch + stamp) * 1000000
            os.utime(path, ns=(when, when))
            lines.append(f'{path.name},{i*60},{(i+1)*60}\n')
        w.proc = Mock(stdout=io.BytesIO(''.join(lines).encode()), stderr=io.BytesIO())
        w.buffers = {w.proc.stdout: b'', w.proc.stderr: b''}
        with patch.object(C, 'now_ms', return_value=self.epoch + at_ms):
            w.drain_reports()

    def test_prompt_and_early_reports_keep_the_existing_clock_rules(self):
        with patch.object(Path, 'lstat', side_effect=AssertionError('unexpected metadata check')):
            self.report(60200, 60000)
            self.report(125000, 120000)
            self.report(173000, 173000)
        self.assertEqual(self.starts, [0, 60000, 113000])

    def test_deferred_report_preserves_both_adjacent_segment_boundaries(self):
        self.report(60000, 60000)
        self.report(132700, 120000)
        self.report(180000, 180000)
        self.assertEqual(self.starts, [0, 60000, 120000])

    def test_buffered_reports_use_each_closed_file(self):
        self.report(185500, 60000, 119200, 180500)
        self.assertEqual(self.starts, [0, 60000, 120000])

    def test_real_late_write_and_subsequent_files_preserve_the_gap(self):
        self.report(60000, 60000)
        self.report(132700, 132700)
        self.report(192700, 192700)
        self.assertEqual(self.starts, [0, 72700, 132700])

    def test_unrelated_or_unavailable_mtime_cannot_override_drift(self):
        self.report(60000, 60000)
        self.report(132700, 108000)
        with patch.object(Path, 'lstat', side_effect=OSError):
            self.report(206000, 192700)
        self.assertEqual(self.starts, [0, 72700, 146000])


class WriterRecovery(unittest.TestCase):
    def test_input_rtp_gaps_are_diagnostic_only(self):
        w = self.writer
        w.progress('RTP: missed 15 packets')
        self.assertNotIn('rtp_missing', w.stats)
        w.stats['rtp_monitor'] = True
        w.proc = Mock(stdout=io.BytesIO())
        w.proc.stderr.read.side_effect = [
            b'[rtsp @ address] RTP: missed 28 pack',
            b'ets\n[rtsp @ address] RTP: missed 1 packets\n']
        w.buffers = {w.proc.stdout: b'', w.proc.stderr: b''}
        w.drain_reports()
        self.assertNotIn('rtp_missing', w.stats)
        with patch.object(C, 'now_ms', return_value=12345):
            w.drain_reports()
        for invalid in ['-2', '0', '100000', '1 additional']:
            w.progress('RTP: missed ' + invalid + ' packets')
        self.assertEqual(w.stats['rtp_missing'], 29)
        self.assertEqual(w.stats['rtp_last_missing_ms'], 12345)
        with patch.object(C, 'now_ms', return_value=15345):
            w.progress('Thread message queue blocking; consider raising the thread_queue_size option')
        self.assertEqual(w.stats['input_blocked_ms'], 15345)
        self.assertNotIn('address', repr(w.stats))
        self.assertEqual(w.stats['reconnects'], 0)
        self.assertEqual(w.input_issue, '')
        self.assertEqual(w.stats['last_frame_ms'], 0)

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

    def test_slow_segment_sync_rechecks_queued_video_before_restarting(self):
        w = self.writer
        for fresh in (True, False):
            with self.subTest(fresh=fresh):
                w.proc = Mock()
                w.proc.poll.side_effect = [None, 0]
                w.proc.stderr.read.side_effect = [
                    b'frame=40\nout_time_us=2000000\n',
                    b'frame=280\nout_time_us=14000000\n' if fresh else b'frame=40\nout_time_us=14000000\n',
                ]
                w.proc.stdout.read.return_value = b'closed.part,0,2\n'
                w.stop_flag.wait = lambda delay: setattr(self, 'now', self.now + 1)

                def delayed_close(line):
                    self.now += 12  # Video can still be flowing during fsync.
                    w.verified = True
                    w.last_write = self.now

                w.complete = delayed_close
                with patch.object(record.os, 'set_blocking'):
                    reason = w.watchdog(True, False)
                if fresh:
                    self.assertEqual(reason, 'Video connection ended')
                    self.assertEqual(w.frames, 280)
                    self.assertEqual(w.state, 'recording')
                else:
                    self.assertEqual(reason, 'Camera timestamps or video frames stopped advancing')
                    self.assertFalse(w.stats['valid'])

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

    def test_specific_input_failure_survives_generic_ffmpeg_summary(self):
        w = self.writer
        w.input_issue = ''
        w.progress('[tcp] Connection timed out')
        self.now += .1
        w.progress('Error opening input file [redacted]')
        self.assertEqual(w.input_issue, 'Camera connection timed out')
        self.assertEqual(w.issue_at, 100)
        self.now += 6
        w.progress('Error during demuxing')
        self.assertEqual(w.input_issue, 'Camera input failed')

    def retry_delays(self, failure, attempts=7, *, previously_recording=True):
        w = self.writer
        w.cam = lambda: self.camera
        w.build_cmd = Mock(return_value=[])
        waits = []

        def wait(delay):
            waits.append(delay)
            self.now += delay
            if len(waits) == attempts:
                w.stop_flag.set()

        def watch(*args):
            if previously_recording and not waits:
                self.now += 60
                w.frames = 1200
                w.verified = True
                w.publish('recording')
            elif failure:
                w.progress(failure)
                w.progress('Error opening input file [redacted]')
            return 'Video connection ended'

        w.watchdog = watch
        w.stop_flag.wait = wait
        with patch.object(record.LiveTap, 'open', return_value=None), \
             patch.object(record, 'clear_playlist'), patch.object(C, 'log'), \
             patch.object(C, 'spawn', return_value=Mock(returncode=0)):
            w.supervise()
        self.assertEqual(w.stats['reconnects'], attempts)
        self.assertFalse(w.stats['valid'])
        self.assertIsNotNone(w.gap_start)
        return waits

    def test_clean_eof_after_active_session_restarts_without_extra_sleep(self):
        waits = self.retry_delays('', attempts=23)
        self.assertEqual(waits[:6], [0, .5, 1, 1, 1, 1])
        self.assertEqual(waits[-1], 30)  # Sustained outages back off again.

    def test_transient_resets_do_not_delay_a_recently_working_camera_for_30_seconds(self):
        waits = self.retry_delays('[tcp] Connection reset by peer')
        self.assertEqual(waits, [0, .5, 1, 1, 1, 1, 1])
        self.assertEqual(self.writer.stats['last_error'], 'Camera connection reset')

    def test_camera_closing_during_rtsp_handshake_has_a_bounded_retry_window(self):
        # Reported by FFmpeg if the camera closes TCP before replying to OPTIONS.
        waits = self.retry_delays('Error opening input: Invalid data found when processing input', attempts=20)
        self.assertEqual(waits, [0, .5] + [1] * 15 + [2, 4, 8])
        self.assertEqual(self.writer.stats['last_error'], 'Camera input failed')

    def test_cold_start_failure_keeps_backoff(self):
        self.assertEqual(self.retry_delays('', previously_recording=False), [1, 2, 4, 8, 16, 30, 30])

    def test_access_denial_keeps_backoff_even_after_recent_recording(self):
        waits = self.retry_delays('[rtsp] 401 Unauthorized')
        self.assertEqual(waits, [0, .5, 1, 2, 4, 8, 16])
        self.assertEqual(self.writer.stats['last_error'], 'Camera rejected access')

    def test_one_silent_disconnect_keeps_shared_video_but_repeated_failure_prioritizes_recording(self):
        writer = self.writer
        writer.cam = lambda: self.camera
        writer.build_cmd = Mock(return_value=[])
        def watch(*args):
            writer.buffers = {writer.proc.stdout: b'', writer.proc.stderr: b''}
            if writer.build_cmd.call_count == 3:
                writer.stop_flag.set()
            return 'Video connection ended'
        writer.watchdog = watch
        writer.stop_flag.wait = lambda delay: None
        def spawn(*args, **kwargs):
            return Mock(stdout=io.BytesIO(), stderr=io.BytesIO(), returncode=1)
        with patch.object(record.LiveTap, 'open', return_value=Mock(write_fd=7)), \
             patch.object(record, 'clear_playlist'), patch.object(C, 'spawn', side_effect=spawn), \
             patch.object(C, 'log'):
            writer.supervise()
        self.assertEqual([call.kwargs['tap_fd'] for call in writer.build_cmd.call_args_list], [7, 7, None])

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
