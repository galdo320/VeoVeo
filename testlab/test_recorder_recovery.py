"""Deterministic writer recovery tests with no camera or network required."""
import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch, call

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

    def test_delayed_final_flush_does_not_move_the_whole_clip(self):
        self.report(60000, 60000)
        w = self.writer
        w.stalled_tail = (w.pending, w.epoch, self.epoch + 120600)
        self.report(130800, 130800)
        self.assertEqual(self.starts, [0, 60000])
        self.report(190800, 190800)
        self.assertEqual(self.starts[-1], 130800)

    def test_late_flush_after_drift_keeps_the_observed_outage(self):
        self.report(60000, 60000)
        w = self.writer
        # The media clock fell behind by four seconds. Seven seconds later
        # the muxer closed the last file. A restart follows in one second.
        last = self.epoch + 124000
        w.stalled_tail = (w.pending, w.epoch, last)
        self.report(131000, 131000)
        self.assertEqual(self.starts, [0, 71000])  # existing drift safeguard
        self.assertEqual(w.stalled_end_ms, last)
        w.open_gap(w.stalled_end_ms or self.epoch + 131000)
        w.close_gap(self.epoch + 132000)
        self.assertEqual(w.gap_end - w.gap_start, 8000)
        self.report(191000, 191000)
        self.assertIsNone(w.stalled_end_ms)

    def test_early_progress_does_not_move_a_drifting_file(self):
        w = self.writer
        last = self.epoch + 56000
        w.stalled_tail = (w.pending, w.epoch, last)
        self.report(63000, 63000)
        self.assertEqual(self.starts, [0])
        self.assertEqual(w.stalled_end_ms, last)

    def test_an_unrelated_tail_cannot_create_a_silent_period(self):
        w = self.writer
        w.stalled_tail = (w.pending.with_name('other.part'), w.epoch, self.epoch + 64000)
        self.report(71000, 71000)
        self.assertIsNone(w.stalled_end_ms)
        w.stalled_tail = (w.pending, w.epoch, self.epoch + 98000)
        self.report(134000, 134000)
        self.assertIsNone(w.stalled_end_ms)

    def test_fast_silence_preserves_final_file_before_audio_drains(self):
        self.report(60000, 60000)
        w = self.writer
        # Last picture reached the monitor 587 ms after its media timestamp.
        # Audio kept arriving for the full timeout while video was silent.
        w.stalled_tail = (w.pending, w.epoch, self.epoch + 120587)
        self.report(125470, 125470)
        self.assertEqual(self.starts, [0, 60000])
        self.assertEqual(w.epoch, self.epoch)
        # An unrelated close must still use its own evidence.
        self.report(185470, 185470)
        self.assertEqual(self.starts[-1], 125470)

    def test_fast_silence_requires_a_complete_timeout_in_the_same_session(self):
        w = self.writer
        end = self.epoch + 60000
        last = end + 611
        w.stalled_tail = (w.pending, w.epoch, last)
        for age in (4800, 4941, 4999, 5000, 7200, 10000, 15000):
            self.assertTrue(w._tail_clock_matches(end, last + age))
        for age in (-500, 0, 4799, 15001):
            self.assertFalse(w._tail_clock_matches(end, last + age))

    def test_unrelated_or_stale_tail_cannot_adjust_the_clock(self):
        w = self.writer
        for path, epoch, progress, reported in (
                (w.pending.with_name('other.part'), w.epoch, 60000, 70000),
                (w.pending, w.epoch - 20, 60000, 70000),
                (w.pending, w.epoch, 56000, 70000),
                (w.pending, w.epoch, 64000, 70000),
                (w.pending, w.epoch, 60000, 90000),
                (w.pending, w.epoch, -1, 70000)):
            w.stalled_tail = path, epoch, self.epoch + progress
            self.assertFalse(w._tail_clock_matches(self.epoch + 60000, self.epoch + reported))

    def test_matching_input_cannot_excuse_an_end_in_the_future(self):
        w = self.writer
        w.stalled_tail = w.pending, w.epoch, self.epoch + 60000
        self.report(52000, 52000)
        self.assertEqual(self.starts, [-8000])

    def test_unrelated_or_unavailable_mtime_cannot_override_drift(self):
        self.report(60000, 60000)
        self.report(132700, 108000)
        with patch.object(Path, 'lstat', side_effect=OSError):
            self.report(206000, 192700)
        self.assertEqual(self.starts, [0, 72700, 146000])


class WriterShutdown(unittest.TestCase):
    def child(self, waits):
        child = Mock()
        child.poll.return_value = None
        child.wait.side_effect = waits
        return child

    def test_group_signal_leaves_time_for_one_final_picture(self):
        child = self.child([0])
        record.end_process(child, group_stop=True)
        child.wait.assert_called_once_with(timeout=.4)
        child.terminate.assert_not_called()
        child.kill.assert_not_called()

    def test_group_signal_cannot_extend_the_shutdown_deadline(self):
        child = self.child([subprocess.TimeoutExpired('ffmpeg', .4), 0])
        record.end_process(child, group_stop=True)
        self.assertEqual(child.wait.call_args_list, [call(timeout=.4), call(timeout=3.6)])
        child.terminate.assert_called_once_with()
        child.kill.assert_not_called()

    def test_normal_exit_keeps_one_termination_and_full_grace(self):
        child = self.child([0])
        record.end_process(child)
        child.terminate.assert_called_once_with()
        child.wait.assert_called_once_with(timeout=4)
        child.kill.assert_not_called()

    def test_finished_writer_is_not_signaled(self):
        child = self.child([])
        child.poll.return_value = 0
        record.end_process(child, stalled_input=True)
        child.terminate.assert_not_called()
        child.kill.assert_not_called()

    def test_delayed_but_responsive_input_needs_only_one_request(self):
        child = self.child([255])
        record.end_process(child, stalled_input=True)
        child.terminate.assert_called_once_with()
        child.wait.assert_called_once_with(timeout=.5)
        child.kill.assert_not_called()

    def test_writer_exiting_at_boundary_is_not_signaled_twice(self):
        child = self.child([subprocess.TimeoutExpired('ffmpeg', .5)])
        child.poll.side_effect = [None, 0]
        record.end_process(child, stalled_input=True)
        child.terminate.assert_called_once_with()
        child.kill.assert_not_called()

    def test_blocked_read_can_exit_without_a_forced_kill(self):
        child = self.child([subprocess.TimeoutExpired('ffmpeg', .5), 255])
        record.end_process(child, stalled_input=True)
        self.assertEqual(child.terminate.call_count, 2)
        self.assertEqual(child.wait.call_args_list, [call(timeout=.5), call(timeout=3.5)])
        child.kill.assert_not_called()

    def test_unresponsive_input_keeps_the_original_bound_and_is_reaped(self):
        for stalled in (True, False):
            durations = [.5, 3.5] if stalled else [4]
            child = self.child([subprocess.TimeoutExpired('ffmpeg', t) for t in durations] + [-9])
            record.end_process(child, stalled_input=stalled)
            self.assertEqual(child.terminate.call_count, len(durations))
            child.kill.assert_called_once_with()
            self.assertEqual(child.wait.call_args_list, [call(timeout=t) for t in durations] + [call()])


class WriterRecovery(unittest.TestCase):
    def test_gap_uses_the_last_confirmed_picture_before_a_delayed_flush(self):
        w = self.writer
        w.cam = lambda: self.camera
        w.build_cmd = Mock(return_value=[])
        proc = Mock(stdout=io.BytesIO(), stderr=io.BytesIO(), returncode=255)
        epoch = 1700000000000
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(record, '_closed', record.queue.Queue()))

        def watch(*args):
            w.verified = True
            w.state = 'recording'
            w.epoch = epoch
            w.prefix = f'{epoch}-12345678abcdef00-'
            w.pending = base / (w.prefix + '00000000.part')
            w.pending.write_bytes(b'closed')
            w.last_start = w.fragment = w.byte_count = 0
            w.frame_report = w.last_progress = w.rate_start = self.now
            proc.stdout.write(f'{w.pending.name},0,60\n'.encode())
            proc.stdout.seek(0)
            w.buffers = {proc.stdout: b'', proc.stderr: b''}
            w.stats.update(rtp_monitor=True, last_frame_ms=epoch+59950, last_write_ms=epoch+58000)
            self.now += 68
            return record.SILENT_INPUT

        w.watchdog = watch
        w.stop_flag.wait = lambda delay: w.stop_flag.set()
        with patch.object(record.LiveTap, 'open', return_value=None), \
             patch.object(record, 'clear_playlist'), patch.object(C, 'spawn', return_value=proc), \
             patch.object(record, 'finish_segment', side_effect=lambda cam, path, start: path), \
             patch.object(C, 'now_ms', side_effect=lambda: epoch + int((self.now-100)*1000)), \
             patch.object(C, 'log'), patch.object(record, 'end_process'):
            w.supervise()
        self.assertEqual(w.stats['last_write_ms'], epoch + 68000)
        self.assertEqual(w.gap_start, epoch + 60000)
        self.assertIsNone(w.stalled_tail)
        w.close_gap(epoch + 69000)
        self.assertEqual(w.gap_end - w.gap_start, 9000)

    def test_only_established_monitored_stalls_expedite_shutdown(self):
        stall = 'Camera timestamps or video frames stopped advancing'
        for verified, monitor, reason, quitting, expected in (
                (True, True, stall, False, True),
                (False, True, stall, False, False),
                (True, False, stall, False, False),
                (True, True, 'Video connection ended', False, False),
                (True, True, 'Recording file stopped advancing', False, False),
                (True, True, stall, True, False),
                (True, True, stall, 'drain', False)):
            w = record.Recorder(self.camera)
            w.cam = lambda: self.camera
            w.flush_gap = Mock()
            w.build_cmd = Mock(return_value=[])
            proc = Mock(stdout=io.BytesIO(), stderr=io.BytesIO(), returncode=255)

            def watch(*args):
                w.verified = verified
                w.stats['rtp_monitor'] = monitor
                w.stats['drain_writer'] = quitting == 'drain'
                if quitting:
                    w.service_stop.set()
                return reason

            w.watchdog = watch
            w.stop_flag.wait = lambda delay: w.stop_flag.set()
            with patch.object(record.LiveTap, 'open', return_value=None), \
                 patch.object(record, 'clear_playlist'), patch.object(C, 'spawn', return_value=proc), \
                 patch.object(record.native, 'BUNDLED', False), patch.object(C, 'log'), \
                 patch.object(record, 'end_process') as end:
                w.supervise()
            if quitting == 'drain':
                end.assert_called_once_with(proc, group_stop=True)
            else:
                self.assertEqual(end.call_args_list, [call(proc, stalled_input=True) if expected else call(proc)])

    def test_unfinished_last_picture_is_a_close_not_a_packet_count(self):
        w = self.writer
        line = '[rtsp @ 0xdecaf] VeoVeo incomplete final H264 fragment'
        w.stats['rtp_monitor'] = False
        w.progress(line)
        w.stats['rtp_monitor'] = True
        w.progress(line + ' ignored')
        self.assertNotIn('incomplete_tails', w.stats)
        w.progress(line)
        w.progress(line)
        self.assertEqual(w.stats['incomplete_tails'], 1)
        w.reset_reception()
        w.progress(line)
        self.assertEqual(w.stats['incomplete_tails'], 2)
        self.assertNotIn('rtp_missing', w.stats)
        self.assertNotIn('decaf', repr(w.stats))
        self.assertFalse(w.stats['valid'])

    def test_signal_changes_never_count_as_missing_packets_or_new_video(self):
        w = self.writer
        prefix = '[in#0/rtsp @ 0xdecaf] VeoVeo '
        w.stats['rtp_monitor'] = False
        w.progress('VeoVeo resync V')
        w.stats['rtp_monitor'] = True
        for ignored in ('resync A', 'clock change', 'clock change V extra', 'resync V 5'):
            w.progress(prefix + ignored)
        self.assertNotIn('video_clock_changes', w.stats)
        self.assertNotIn('video_resyncs', w.stats)
        w.progress(prefix + 'resync V')
        w.progress('VeoVeo clock change V')
        w.reset_reception()
        w.progress('VeoVeo resync V')
        self.assertEqual(w.stats['video_clock_changes'], 1)
        self.assertEqual(w.stats['video_resyncs'], 2)
        self.assertNotIn('rtp_missing', w.stats)
        self.assertNotIn('decaf', repr(w.stats))
        self.assertFalse(w.stats['valid'])

    def test_per_track_reports_never_substitute_for_written_frames(self):
        w = self.writer
        w.stats['rtp_monitor'] = True
        w.tap = Mock()
        w.progress('[rtsp @ 0xdecaf] VeoVeo gap A 3')
        w.tap.discontinuity.assert_not_called()
        w.progress('[in#0/rtsp @ 0xdecaf] VeoVeo gap V 1')
        w.tap.discontinuity.assert_called_once_with()
        for invalid in ('X 10', 'V 0', 'A -1', 'A 5 more', 'A 100000', 'A 1.2'):
            w.progress('VeoVeo gap ' + invalid)
        self.assertEqual(w.stats['rtp_missing'], 4)
        w.progress('[rtsp @ 0xdecaf] VeoVeo RX V 550 2 1 3 2 0 1')
        w.progress('VeoVeo RX A 203 1 3 0 0 0 0')
        self.assertEqual(w.stats['rtp_video'], dict(
            packets=550, jumps=2, missing=1, reordered=3, duplicates=2, late=0, incomplete_idr=1))
        self.assertEqual(w.stats['rtp_audio']['missing'], 3)
        self.assertNotIn('decaf', repr(w.stats))
        self.assertEqual(w.stats['last_frame_ms'], 0)
        self.assertFalse(w.stats['valid'])
        self.assertEqual(w.stats['rtp_missing'], 4)  # No double counting.
        last = w.last_video_input
        self.now += 1
        for invalid in ('550 2 1 3 2 0 1', '560 0 0 0 0 0 0', '2', '1234 2 1 3 2 0 -1',
                        '10000000000000000000 2 1 3 2 0 18446744073709551616',
                        '1234 2 1 3 2 0 1 and more'):
            w.progress('VeoVeo RX V ' + invalid)
        self.assertEqual(w.last_video_input, last)
        self.assertEqual(w.stats['rtp_video']['packets'], 550)
        w.reset_reception()
        self.assertNotIn('rtp_audio', w.stats)
        self.assertNotIn('rtp_video', w.stats)
        self.assertIsNone(w.last_video_input)
        self.assertEqual(w.stats['rtp_missing'], 4)

    def test_audio_interruption_is_visible_without_stopping_video(self):
        w = self.writer
        w.stats['rtp_monitor'] = True
        for i in range(1, 17):
            self.now += 1
            w.progress(f'VeoVeo RX V {i*100} 0 0 0 0 0 0')
        self.assertNotIn('rtp_audio_idle_ms', w.stats)
        w.progress('VeoVeo RX A 5 0 0 0 0 0 0')
        for i in range(17, 30):
            self.now += 1
            w.progress(f'VeoVeo RX V {i*100} 0 0 0 0 0 0')
            w.progress('VeoVeo RX A 5 0 0 0 0 0 0')  # Stale report.
        self.assertEqual(w.stats['rtp_audio_idle_ms'], 13000)
        self.assertEqual(w.stats['reconnects'], 0)
        self.assertFalse(w.stop_flag.is_set())
        w.progress('VeoVeo RX A 6 0 0 0 0 0 0')
        self.assertEqual(w.stats['rtp_audio_idle_ms'], 0)
        w.reset_reception()
        self.now += 20
        w.progress('VeoVeo RX V 8 0 0 0 0 0 0')
        self.assertNotIn('rtp_audio_idle_ms', w.stats)

    def test_audio_gap_allows_a_long_keyframe_interval_only_with_fresh_video(self):
        w = self.writer
        w.stats.update(rtp_monitor=True, fps=20)
        w.verified = True
        w.last_write = w.last_progress = self.now
        w.last_pts = w.last_frames = -1
        w.epoch = 0
        w.progress('VeoVeo RX A 2 0 0 0 0 0 0')
        w.progress('frame=40')
        w.progress('out_time_us=2000000')
        for i in range(1, 13):
            self.now += 1
            w.progress(f'VeoVeo RX V {i*100} 0 0 0 0 0 0')
            w.progress(f'frame={40+i*20}')
            w.progress('out_time_us=2000000')
            w.check_video_during_audio_gap(self.now)
            self.assertEqual(w.last_progress, self.now if i >= 3 else 100)
        # Neither arriving video packets alone, nor buffered output alone
        # after receiving the last packets can keep the recorder alive.
        self.now += 1
        w.progress('VeoVeo RX V 1300 0 0 0 0 0 0')
        w.check_video_during_audio_gap(self.now)
        self.assertEqual(w.last_progress, 112)
        self.now += 2
        w.last_write = self.now
        w.progress('frame=340')
        w.check_video_during_audio_gap(self.now)
        self.assertEqual(w.last_progress, 112)
        w.progress('VeoVeo RX V 1500 0 0 0 0 0 0')
        w.verified = False
        w.check_video_during_audio_gap(self.now)
        self.assertEqual(w.last_progress, 112)
        w.verified = True
        w.last_write -= 15
        w.check_video_during_audio_gap(self.now)
        self.assertEqual(w.last_progress, 112)
        w.last_write = self.now
        w.progress('VeoVeo RX A 3 0 0 0 0 0 0')
        w.check_video_during_audio_gap(self.now)
        self.assertEqual(w.last_progress, 112)

    def test_shorter_restart_requires_both_inputs_to_stall(self):
        w = self.writer
        w.stats.update(rtp_monitor=True, fps=20)
        w.verified = True
        w.regular_reports = 8
        for i in range(1, 8):
            self.now += 1
            w.progress(f'VeoVeo RX V {i*100} 0 0 0 0 0 0')
        w.frame_report = self.now
        self.now += 4.3
        self.assertEqual(w.silence_limit(), 7.2)
        self.now += .6
        w.progress('VeoVeo RX A 1200 0 0 0 0 0 0')
        self.assertEqual(w.silence_limit(), 4.8)
        w.stats['fps'] = 3
        self.assertEqual(w.silence_limit(), 7.2)
        w.stats['fps'] = 20
        w.progress('Thread message queue blocking')
        self.assertEqual(w.silence_limit(), 7.2)
        w.last_input_block = None
        self.assertEqual(w.silence_limit(), 4.8)
        w.progress('VeoVeo RX V 900 2 1 0 0 0 1')
        self.assertEqual(w.silence_limit(), 7.2)
        self.now += 5
        self.assertEqual(w.silence_limit(), 7.2)  # Require a regular stream again.
        w.reset_reception()
        self.assertEqual(w.silence_limit(), 7.2)

    def test_stable_connection_fast_retry_keeps_access_backoff(self):
        w = self.writer
        w.cam = lambda: self.camera
        w.build_cmd = Mock(return_value=[])
        waits = []

        def wait(delay):
            waits.append(delay)
            self.now += delay
            if len(waits) == 5:
                w.stop_flag.set()

        def watch(*args):
            if not waits:
                self.now += 60
                w.frames, w.regular_input, w.verified = 1200, 8, True
                w.publish('recording')
                return record.SILENT_INPUT
            self.assertEqual(w.regular_input, 0)
            w.progress('[rtsp] 401 Unauthorized')
            return 'Video connection ended'

        w.watchdog = watch
        w.stop_flag.wait = wait
        with patch.object(record.LiveTap, 'open', return_value=None), \
             patch.object(record, 'clear_playlist'), patch.object(C, 'log'), \
             patch.object(C, 'spawn', return_value=Mock(returncode=1)):
            w.supervise()
        self.assertEqual(waits, [0, .5, 1, 2, 4])
        self.assertEqual(w.stats['last_error'], 'Camera rejected access')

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

    def test_busy_database_cannot_hide_a_disconnect_from_the_watchdog(self):
        w = self.writer
        w.publish('recording')
        w.flush_gap.side_effect = record.sqlite3.OperationalError('busy')
        w.open_gap(60000)
        w.publish('reconnecting')
        self.assertEqual(w.state, 'reconnecting')
        self.assertFalse(w.stats['valid'])
        self.assertEqual(w.saved_state, 'recording')
        w.flush_gap.side_effect = None
        w.publish('reconnecting')
        w.publish('reconnecting')
        self.assertEqual(C.set_worker_state.call_args_list,
                         [call(w.cam_id, w.role, phase, '') for phase in ('recording', 'reconnecting')])

    def test_last_picture_times_are_bounded_and_private_to_one_writer(self):
        with patch.object(record, '_recent_arrivals', {}), patch.object(record, '_arrivals', {}):
            samples = [('a' * 32, i) for i in range(130)]
            for writer in range(129):
                key = ('gate', str(writer))
                with record._writers_lock:
                    record._arrivals[key] = samples
                    record._retire_arrivals(key)
            self.assertFalse(record._arrivals)
            self.assertEqual(len(record._recent_arrivals), 128)
            self.assertFalse(record._arrival_samples(('gate', '0')))
            self.assertFalse(record._arrival_samples(('east', '128')))
            self.assertEqual(record._arrival_samples(key), samples[2:])
            samples.clear()
            record._arrival_samples(key).clear()
            self.assertEqual(len(record._arrival_samples(key)), 128)
            self.now += 120
            self.assertFalse(record._arrival_samples(key))
            self.assertNotIn(key, record._recent_arrivals)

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

    def test_only_regular_verified_camera_progress_shortens_silence_limit(self):
        w = self.writer
        w.verified = False
        w.stats['rtp_monitor'] = True
        w.last_frames = w.frames = 0
        w.last_pts = -1
        w.epoch = w.last_progress = self.now
        for i in range(1,7):
            self.now += 1
            w.progress(f'frame={i*20}')
            w.progress(f'out_time_us={i*1000000}')
        self.assertEqual(w.silence_limit(), 15)
        w.verified = True
        self.assertEqual(w.silence_limit(), 7.2)
        w.stats['rtp_monitor'] = False
        self.assertEqual(w.silence_limit(), 10)
        w.stats['rtp_monitor'] = True
        self.now += 5
        w.progress('frame=121')
        w.progress('out_time_us=11000000')
        self.assertEqual(w.silence_limit(), 10)
        self.assertEqual(w.last_progress, self.now)
        self.assertGreater(w.stats['last_frame_ms'], 0)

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

    def retry_delays(self, failure, attempts=7, *, previously_recording=True, handshake=0):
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
                self.now += handshake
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
        waits = self.retry_delays('', attempts=34)
        self.assertEqual(waits[:6], [0, .5, 1, 1, 1, 1])
        self.assertEqual(waits[-1], 30)  # Sustained outages back off again.

    def test_transient_resets_do_not_delay_a_recently_working_camera_for_30_seconds(self):
        waits = self.retry_delays('[tcp] Connection reset by peer')
        self.assertEqual(waits, [0, .5, 1, 1, 1, 1, 1])
        self.assertEqual(self.writer.stats['last_error'], 'Camera connection reset')

    def test_camera_closing_during_rtsp_handshake_has_a_bounded_retry_window(self):
        # Reported by FFmpeg if the camera closes TCP before replying to OPTIONS.
        waits = self.retry_delays('Error opening input: Invalid data found when processing input', attempts=35)
        self.assertEqual(waits, [0, .5] + [1] * 5 + [2, 3] + [4] * 9 + [6] * 13 + [12, 24, 30, 30])
        self.assertEqual(self.writer.stats['last_error'], 'Camera input failed')

    def test_slow_failures_consume_the_reconnect_window(self):
        # A refusal after 3.1 seconds is still a failure. Counting attempts
        # instead of elapsed time would keep this camera retrying too fast.
        waits = self.retry_delays('[tcp] Connection refused', attempts=21, handshake=3.1)
        self.assertEqual(waits, [0, .5, 1, 2] + [4] * 5 + [6] * 8 + [12, 24, 30, 30])
        self.assertEqual(self.writer.stats['last_error'], 'Camera connection refused')

    def test_storage_loss_does_not_enable_rapid_retries(self):
        with patch.object(record, 'storage_ready', side_effect=lambda: self.now < 160):
            waits = self.retry_delays('[tcp] Connection reset by peer')
        self.assertEqual(waits, [0, .5, 1, 2, 4, 8, 16])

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
