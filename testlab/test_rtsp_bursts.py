"""Loopback checks for both optional recording helpers. No camera or credentials.

VEO_TEST_WRITER=/path/to/ffmpeg python3 -m unittest -v testlab.test_rtsp_bursts
The fixture encoder and independent reader use the system FFmpeg with x264.
"""
import hashlib
import os
from pathlib import Path
import re
import socket
import struct
import subprocess
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch

from testlab import fakecam


def interleave(channel, packet):
    return struct.pack('!BBH', 36, channel, len(packet)) + packet


# Each case covers a clock displacement of 80 s. Some devices keep
# their source identifier, some change it without resetting the counter.
CLOCKS = ('forward', 'back', 'same-forward', 'same-back', 'marked-forward',
          'marked-back', 'same-marked-forward', 'same-marked-back',
          'slow-forward', 'same-slow-back', 'same-slow-marked-forward',
          'predicted-forward', 'predicted-back', 'same-predicted-forward',
          'same-predicted-back', 'same-predicted-marked-back', 'predicted-marked-forward',
          'same-slow-predicted-marked-forward', 'ext-predicted-forward',
          'same-ext-predicted-marked-back', 'same-ext-back', 'ext-marked-forward')


def cut_frame(mode):
    return 21 if 'predicted' in mode else 20


class Camera(fakecam.Handler):
    """Send the same encoded video in every run, varying only RTP delivery."""
    audio = False

    def reply(self, code, cseq, extra='', body=''):
        if body and self.server.scenario == 'audio':
            body += ('m=audio 0 RTP/AVP 0\r\na=rtpmap:0 PCMU/8000\r\n'
                     'a=control:streamid=1\r\n')
        if 'interleaved=' in extra:
            if self.audio:
                extra = extra.replace('interleaved=0-1', 'interleaved=2-3')
            self.audio = True
        super().reply(code, cseq, extra, body)

    @staticmethod
    def extended(packet):
        # One CSRC, one RTP extension word and four octets of padding.
        return (b'\xb1' + packet[1:12] +
                struct.pack('!IHHI', 6789, 0xabcd, 1, 0x5a5a5a5a) +
                packet[12:] + b'\0\0\0\x04')

    def pump(self):
        self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        mode = self.server.scenario
        seq = 65530
        for frame, unit in enumerate(self.stream.aus):
            if frame == 20 and mode in ('renumber', 'new-counter', 'marked-counter'):
                seq -= 16000
            src = 12345
            stamp = frame * self.stream.tick
            if mode == 'wrap-clock':
                stamp -= 20 * self.stream.tick
            if frame >= cut_frame(mode):
                if mode == 'new-counter' or (mode in CLOCKS and not mode.startswith('same-')):
                    src = 45678
                if mode in CLOCKS:
                    stamp += (80 if mode.endswith('forward') else -80) * 90000
                if frame == 20 and 'marked' in mode:
                    # Parameter sets are already available from the SDP.
                    # One valid IDR fits entirely in the marked packet.
                    nal = unit['nals'][-1]
                    assert nal[0] & 31 == 5 and 3 <= len(nal) <= fakecam.MTU
                    unit = dict(unit, nals=[nal])
            packets, seq = fakecam.rtp_packets(unit, seq, stamp, src)
            data = [interleave(0, p) for p, _ in packets]
            if frame == cut_frame(mode):
                if mode in CLOCKS:
                    # The sender keeps writing after the new keyframe. Even
                    # if the parser drains a delayed picture after EOF, this
                    # connection must never expose a new-epoch timestamp.
                    self.server.finished.set()
                    for i in range(frame, frame + 4):
                        if i > frame:
                            packets, seq = fakecam.rtp_packets(
                                self.stream.aus[i], seq, stamp + (i - frame) * self.stream.tick, src)
                        try:
                            if 'ext-' in mode:
                                packets = [(self.extended(p), last) for p, last in packets]
                            if i == frame and 'slow' in mode:
                                self.connection.sendall(interleave(0, packets[0][0]))
                                packets = packets[1:]
                                time.sleep(.18)
                            if packets:
                                self.connection.sendall(b''.join(interleave(0, p) for p, _ in packets))
                        except (BrokenPipeError, ConnectionResetError):
                            return
                    break
                if mode == 'stray-clock':
                    # Delayed parameter sets with an old timestamp are not
                    # evidence of a reboot when their sequence is also old.
                    stale, _ = fakecam.rtp_packets(unit, seq - 16000, stamp-4*90000, src)
                    data[:0] = [interleave(0,p) for p,_ in stale[:2]]
                if mode == 'stray':
                    # A single unrelated SPS cannot trigger a restart.
                    stale, _ = fakecam.rtp_packets(unit, seq - 16000, stamp, 54321)
                    data.insert(0, interleave(0, stale[0][0]))
            if frame == 0:
                # Wrap through zero, including when a hole straddles it.
                if mode == 'delayed':
                    data.insert(13, data.pop(5))
                if mode == 'repeat':
                    data.insert(5, data[4])
                if mode == 'queued':
                    later = data.pop(5)
                    data.insert(6, data[5])
                    data.insert(12, later)
                if mode == 'missing':
                    data.pop(5)
                if mode == 'too_late':
                    data.insert(24, data.pop(5))
                if mode == 'tail':
                    data.pop()
            if mode == 'audio' and frame != 8:
                audio = struct.pack('!BBHII', 128, 0, frame + 1, frame * 400, 45678)
                data.insert(0, interleave(2, audio + bytes([255]) * 400))
            chunk = b''.join(data)
            # TCP boundaries are independent of interleaving headers.
            if frame in (0, 1, 2):
                self.connection.sendall(chunk[:frame+1])
                chunk = chunk[frame+1:]
            self.connection.sendall(chunk)
            # Ensure a second reception report and a clean group after a loss.
            if frame == 16:
                time.sleep(1.05)
        self.server.finished.set()
        self.connection.shutdown(socket.SHUT_WR)


class StopCamera(fakecam.Handler):
    """Pause inside an IDR or predicted picture until the recorder receives TERM."""

    def pump(self):
        self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        seq = 65000
        for frame, unit in enumerate(self.stream.aus):
            packets, seq = fakecam.rtp_packets(unit, seq, frame * self.stream.tick, 12345)
            data = [interleave(0, p) for p, _ in packets]
            if frame == self.server.cut:
                split = len(data) // 2
                if split < 2 or packets[split][0][12] & 31 != 28:
                    return
                self.connection.sendall(b''.join(data[:split]))
                self.server.open_slice.set()
                if not self.server.terminate.wait(5):
                    return
                if self.server.finish:
                    time.sleep(.04)
                    try:
                        self.connection.sendall(b''.join(data[split:]))
                    except OSError:
                        return
                # Model an input that stays connected, even if its video stops.
                self.server.closed.wait(5)
                return
            self.connection.sendall(b''.join(data))
            time.sleep(.018)


def fingerprints(stream):
    return [hashlib.sha256(unit['nals'][-1]).digest() for unit in stream.aus]


@unittest.skipUnless(os.environ.get('VEO_TEST_WRITER'), 'Set VEO_TEST_WRITER to a recording helper')
class BurstTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(cls.enterClassContext(TemporaryDirectory()))
        path = cls.root / 'source.h264'
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                        'testsrc2=size=1280x720:rate=20', '-frames:v', '40', '-c:v',
                        'libx264', '-threads', '1', '-pix_fmt', 'yuv420p', '-g', '10',
                        '-bf', '0', '-preset', 'ultrafast', '-f', 'h264', str(path)], check=True)
        cls.stream = fakecam.Stream(path, 20)
        cls.expected = fingerprints(cls.stream)
        assert len(cls.expected) == 40 and len(cls.stream.aus[0]['nals'][-1]) > 25 * 1438

        path = cls.root / 'small.h264'
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                        'color=black:size=320x180:rate=20', '-frames:v', '40', '-c:v',
                        'libx264', '-threads', '1', '-g', '10', '-bf', '0', '-preset', 'ultrafast',
                        '-f', 'h264', str(path)], check=True)
        cls.small = fakecam.Stream(path, 20)
        assert len(cls.small.aus) == 40 and len(cls.small.aus[20]['nals'][-1]) < 1440

    def capture(self, mode, enabled=True):
        writer = os.environ['VEO_TEST_WRITER']
        dest = self.root / (mode + str(enabled) + '.mp4')
        with patch.object(fakecam, 'MTU', 1440), fakecam.Server(('127.0.0.1', 0), Camera) as server:
            stream = self.small if 'marked' in mode else self.stream
            server.cam = fakecam.Cam({'main': stream}, 1)
            server.finished = threading.Event()
            server.scenario = mode
            thread = threading.Thread(target=server.serve_forever, args=(.03,), daemon=True)
            thread.start()
            try:
                url = 'rtsp://127.0.0.1:%d/main' % server.server_address[1]
                result = subprocess.run([writer, '-nostdin', '-hide_banner', '-loglevel', 'warning',
                    '-thread_queue_size', '128', '-reorder_queue_size', '2', '-analyzeduration',
                    '600000', '-probesize', '512000', '-rtsp_transport', 'tcp', '-timeout', '3000000',
                    '-i', url, '-map', '0:v:0', '-c:v', 'copy', '-f', 'mp4', str(dest)],
                    env=dict(os.environ, VEOVEO_RTSP_BURST=str(int(enabled)),
                             VEOVEO_PICTURE_CLOCK=str(int(mode=='input-stamps'))),
                    stderr=subprocess.PIPE, text=True, timeout=12)
                self.assertTrue(server.finished.is_set(), result.stderr[-500:])
                self.assertEqual(result.returncode, 0, result.stderr[-500:])
            finally:
                server.shutdown()
                thread.join(2)
        restored = dest.with_suffix('.h264')
        subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-i', str(dest), '-map', '0:v',
                        '-c', 'copy', '-bsf:v', 'h264_mp4toannexb', str(restored)],
                       check=True, stderr=subprocess.PIPE, timeout=10)
        actual = fingerprints(fakecam.Stream(restored, 20))
        reports = re.findall(r'VeoVeo RX ([AV])((?: [0-9]+){7})$', result.stderr, re.M)
        counters = {kind: list(map(int, data.split())) for kind, data in reports}
        self.assertEqual('V' in counters, enabled, result.stderr[-500:])
        expected = fingerprints(stream)[:cut_frame(mode)] if mode in CLOCKS else fingerprints(stream)
        self.assertEqual(len(actual), len(expected), result.stderr[-500:])
        self.assertEqual(actual[1:], expected[1:])
        return actual[0] == expected[0], counters, result.stderr

    def test_input_timestamps_are_opt_in_and_match_the_original_idrs(self):
        before = int(time.time()*1000)
        ok, _, messages = self.capture('input-stamps')
        after = int(time.time()*1000)
        self.assertTrue(ok)
        stamps = re.findall(r'VeoVeo picture (\d{13}) ([0-9a-f]{64})$', messages, re.M)
        expected = {hashlib.sha256(nal[:512]).hexdigest()
                    for au in self.stream.aus for nal in au['nals']
                    if len(nal)>=512 and nal[0] & 31 == 5}
        self.assertGreaterEqual(len(stamps),2)
        for wall, key in stamps:
            self.assertIn(key,expected)
            self.assertTrue(before <= int(wall) <= after)
        ok, _, messages = self.capture('stamps-disabled')
        self.assertTrue(ok)
        self.assertNotIn('VeoVeo picture',messages)

    def test_counter_restarts_at_a_clean_keyframe(self):
        for mode in ('new-counter', 'renumber', 'marked-counter'):
            with self.subTest(scenario=mode):
                ok, _, err = self.capture(mode)
                self.assertTrue(ok)
                self.assertEqual(err.count('VeoVeo resync V'), 1, err[-500:])
                self.assertNotIn('VeoVeo gap', err)
                self.assertNotIn('VeoVeo clock change', err)

    def test_new_sender_clock_does_not_stretch_the_old_file(self):
        for mode in CLOCKS:
            with self.subTest(scenario=mode):
                ok, _, err = self.capture(mode)
                self.assertTrue(ok)
                self.assertEqual(err.count('VeoVeo clock change V'), 1, err[-500:])
                path = self.root / (mode + 'True.mp4')
                duration = subprocess.check_output(['ffprobe', '-v', 'error',
                    '-show_entries', 'format=duration', '-of', 'csv=p=0', str(path)], timeout=10)
                self.assertAlmostEqual(float(duration), cut_frame(mode) / 20, delta=.051)

    def test_wrap_and_unconfirmed_counter_restart_leave_video_intact(self):
        for mode in ('wrap-clock', 'stray', 'stray-clock'):
            with self.subTest(scenario=mode):
                ok, _, err = self.capture(mode)
                self.assertTrue(ok)
                self.assertNotIn('VeoVeo resync', err)
                self.assertNotIn('VeoVeo clock change', err)

    def test_valid_displaced_and_repeated_fragments(self):
        for mode in ('normal', 'delayed', 'repeat', 'queued'):
            with self.subTest(scenario=mode):
                ok, counts, err = self.capture(mode)
                self.assertTrue(ok, err[-500:])
                _, jumps, missing, restored, repeated, late, broken = counts['V']
                self.assertEqual((missing, late, broken), (0, 0, 0))
                self.assertEqual(restored, int(mode in ('delayed', 'queued')))
                self.assertEqual(repeated, int(mode in ('repeat', 'queued')))
                self.assertNotIn('VeoVeo gap', err)
                if restored:
                    self.assertGreater(jumps, 0)

    def test_original_queue_cannot_heal_the_same_burst(self):
        ok, _, _ = self.capture('delayed', enabled=False)
        self.assertFalse(ok)

    def test_permanent_gap_and_excessive_delay_are_visible(self):
        for mode in ('missing', 'tail', 'too_late'):
            with self.subTest(scenario=mode):
                ok, counts, err = self.capture(mode)
                self.assertFalse(ok)
                self.assertIn('VeoVeo gap V 1', err)
                _, _, missing, restored, _, late, broken = counts['V']
                self.assertEqual((missing, restored, broken), (1, 0, 1))
                self.assertEqual(late, int(mode == 'too_late'))

    def test_audio_loss_is_not_reported_as_video_loss(self):
        ok, counts, err = self.capture('audio')
        self.assertTrue(ok)
        self.assertIn('VeoVeo gap A 1', err)
        self.assertNotIn('VeoVeo gap V', err)
        self.assertEqual(counts['A'][2], 1)
        self.assertEqual(counts['V'][2], 0)

    def check_stop(self, frame, finish):
        writer = os.environ['VEO_TEST_WRITER']
        name = 'stop-%d-%s' % (frame, finish)
        dest = self.root / (name + '.mp4')
        with patch.object(fakecam, 'MTU', 1440), fakecam.Server(('127.0.0.1', 0), StopCamera) as server:
            server.cam = fakecam.Cam({'main': self.stream}, 1)
            server.cut, server.finish = frame, finish
            server.open_slice = threading.Event()
            server.terminate = threading.Event()
            server.closed = threading.Event()
            thread = threading.Thread(target=server.serve_forever, args=(.03,), daemon=True)
            thread.start()
            try:
                url = 'rtsp://127.0.0.1:%d/main' % server.server_address[1]
                cmd = [writer, '-nostdin', '-hide_banner', '-loglevel', 'warning', '-thread_queue_size',
                       '128', '-reorder_queue_size', '2', '-analyzeduration', '300000', '-probesize',
                       '300000', '-rtsp_transport', 'tcp', '-timeout', '3000000', '-i', url,
                       '-map', '0:v:0', '-c:v', 'copy', '-f', 'mp4', str(dest)]
                with subprocess.Popen(cmd, stderr=subprocess.PIPE, text=True,
                                      env=dict(os.environ, VEOVEO_RTSP_BURST='1', VEOVEO_RTSP_DRAIN='1')) as proc:
                    try:
                        self.assertTrue(server.open_slice.wait(6))
                        time.sleep(.12)
                        proc.terminate()
                        server.terminate.set()
                        errors = proc.communicate(timeout=2)[1]
                        self.assertIn(proc.returncode, (0, 255), errors[-500:])
                    finally:
                        if proc.poll() is None:
                            proc.kill()
            finally:
                server.terminate.set()
                server.closed.set()
                server.shutdown()
                thread.join(2)
        self.assertEqual('VeoVeo incomplete final H264 fragment' in errors, not finish)
        annex = dest.with_suffix('.h264')
        subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-i', str(dest), '-map', '0:v',
                        '-c', 'copy', '-bsf:v', 'h264_mp4toannexb', str(annex)],
                       check=True, stderr=subprocess.PIPE, timeout=10)
        self.assertEqual(fingerprints(fakecam.Stream(annex, 20)), self.expected[:frame + int(finish)])
        subprocess.run(['ffmpeg', '-v', 'error', '-xerror', '-nostdin', '-threads', '1', '-i',
                        str(dest), '-map', '0:v', '-f', 'null', '-'],
                       check=True, stderr=subprocess.PIPE, timeout=10)

    def test_stop_waits_for_the_end_of_the_current_picture(self):
        for frame in (30, 31):
            with self.subTest(frame=frame):
                self.check_stop(frame, True)

    def test_stop_preserves_the_complete_prefix_if_the_camera_stalls_mid_slice(self):
        for frame in (30, 31):
            with self.subTest(frame=frame):
                self.check_stop(frame, False)
