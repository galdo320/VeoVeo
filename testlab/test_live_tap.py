"""Recorder-to-publisher IPC tests with local synthetic media only."""
import json
import os
from pathlib import Path
import queue
import select
import shutil
import socket
import stat
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from nvr import common as C, live_tap as tap, record


def ts(header):
    return bytes.fromhex(header).ljust(tap.TS, b'\xff')


TABLES = ts('47 40 00 10') + ts('47 50 00 10')
IDR = TABLES + ts('47 41 00 30 07 50')
DELTA = TABLES + ts('47 41 00 30 07 10')


class TapTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = root = Path(tmp.name)
        video = root / 'recordings'
        video.mkdir()
        self.enterContext(patch.multiple(C, LIVE_DIR=str(root), DATA_DIR=str(root),
                                         CACHE_DIR=str(root / 'cache'), DB_PATH=str(root / 'state.db'),
                                         KEY_PATH=str(root / 'key'), _local=threading.local(),
                                         ALLOWED_ROOTS=[str(video)], SEGMENT_SECONDS=2,
                                         DEFAULTS={**C.DEFAULTS, 'root': str(video)}))
        self.enterContext(patch.object(record, '_closed', queue.Queue()))
        self.path = Path(tap.tap_path('gate'))

    def wait_for(self, check, timeout=4):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if check():
                return
            time.sleep(.02)
        self.fail('Timed out waiting for recorder tap')

    def launch(self):
        feed = tap.LiveTap.open('gate')
        self.assertIsNotNone(feed)
        self.addCleanup(feed.close)
        return feed

    def connect(self):
        client = self.enterContext(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))
        client.settimeout(2)
        client.connect(str(self.path))
        return client

    def test_failure_is_optional_and_unrelated_files_are_untouched(self):
        with self.assertRaises(ValueError):
            tap.tap_path('../other')
        with patch.object(os, 'pipe', side_effect=OSError('Unavailable')):
            self.assertIsNone(tap.LiveTap.open('gate'))
        self.assertFalse(self.path.exists())
        self.path.touch()
        self.assertIsNone(tap.LiveTap.open('gate'))
        self.assertTrue(self.path.is_file())
        self.path.unlink()
        feed = self.launch()
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.path.unlink()
        self.path.touch()
        feed.close()
        self.assertTrue(self.path.is_file())

    def test_late_join_uses_next_keyframe_across_partial_reads(self):
        feed = self.launch()
        client = self.connect()
        self.wait_for(lambda: len(feed.clients) == 1)
        os.write(feed.write_fd, DELTA + IDR[:-80])
        self.wait_for(lambda: bool(feed.tail))
        os.write(feed.write_fd, IDR[-80:] + DELTA)
        with client.makefile('rb') as stream:
            self.assertEqual(stream.read(len(IDR + DELTA)), IDR + DELTA)
        feed.close()
        self.assertFalse(feed.thread.is_alive())
        self.assertFalse(self.path.exists())

    def test_gap_keeps_live_reader_and_withholds_damaged_join(self):
        feed = self.launch()
        live = self.connect()
        self.wait_for(lambda: len(feed.clients) == 1)
        os.write(feed.write_fd, IDR)
        with live.makefile('rb') as reader:
            self.assertEqual(reader.read(len(IDR)), IDR)
            feed.discontinuity()
            new = self.connect()
            self.wait_for(lambda: len(feed.clients) == 2)
            os.write(feed.write_fd, IDR + DELTA)
            self.assertEqual(reader.read(len(IDR + DELTA)), IDR + DELTA)
            self.assertFalse(feed.gop)
            self.assertFalse(select.select([new], [], [], .05)[0])
            self.wait_for(lambda: time.monotonic() >= feed.unsafe_until)
            os.write(feed.write_fd, DELTA + IDR)
            with new.makefile('rb') as joined:
                self.assertEqual(joined.read(len(IDR)), IDR)

    def test_join_replays_latest_gop_then_follows_live_without_repeats(self):
        feed = self.launch()
        os.write(feed.write_fd, DELTA + IDR[:-80])
        self.wait_for(lambda: bool(feed.tail))
        os.write(feed.write_fd, IDR[-80:] + DELTA)
        self.wait_for(lambda: feed.gop == IDR + DELTA)
        first = self.connect().makefile('rb')
        self.addCleanup(first.close)
        # No more writes until the reader has received the cached bytes.
        self.assertEqual(first.read(len(IDR + DELTA)), IDR + DELTA)
        new_idr = IDR[:-1] + b'K'
        batch = IDR + DELTA + new_idr + DELTA
        os.write(feed.write_fd, batch)
        self.assertEqual(first.read(len(batch)), batch)
        with self.connect().makefile('rb') as second:
            self.assertEqual(second.read(len(new_idr + DELTA)), new_idr + DELTA)
            live = DELTA[:-1] + b'L'
            os.write(feed.write_fd, live)
            self.assertEqual(first.read(len(live)), live)
            self.assertEqual(second.read(len(live)), live)
        feed.close()
        self.assertFalse(feed.gop)

    def test_idle_source_discards_cache_until_next_keyframe(self):
        feed = self.launch()
        os.write(feed.write_fd, IDR)
        self.wait_for(lambda: bool(feed.gop))
        self.wait_for(lambda: not feed.gop)
        client = self.connect()
        self.wait_for(lambda: len(feed.clients) == 1)
        fresh = IDR[:-1] + b'N'
        os.write(feed.write_fd, DELTA + fresh)
        with client.makefile('rb') as stream:
            self.assertEqual(stream.read(len(fresh)), fresh)

    def full_rate_join(self):
        feed = tap.LiveTap()
        feed.poll = Mock()
        feed.listener = Mock()
        feed.recovery = Mock()
        data = IDR + DELTA * 2700
        self.assertLess(tap.MAX_PENDING, len(data))
        for offset in range(0, len(data), tap.READ_SIZE):
            feed.forward(data[offset:offset+tap.READ_SIZE])
        self.assertEqual(len(feed.gop), len(data))
        self.assertEqual(feed.gop, data)
        return feed, data

    def test_two_local_publishers_can_read_a_real_large_socket_join(self):
        feed = self.launch()
        # Tag every packet group, so omitting, duplicating or reordering
        # any part of the join also fails the comparison.
        group = IDR + b''.join(DELTA[:-2] + i.to_bytes(2, 'big') for i in range(2700))
        self.assertGreater(len(group), tap.MAX_PENDING)
        os.set_blocking(feed.write_fd, False)
        view = memoryview(group)
        end = time.monotonic() + 4
        while view and time.monotonic() < end:
            if select.select([], [feed.write_fd], [], .1)[1]:
                view = view[os.write(feed.write_fd, view):]
        self.assertFalse(len(view))
        self.wait_for(lambda: len(feed.gop) == len(group))
        first, second = self.connect(), self.connect()
        remainder = {first: bytearray(), second: bytearray()}
        end = time.monotonic() + 3
        while remainder and time.monotonic() < end:
            for client in select.select(list(remainder), [], [], .1)[0]:
                payload = remainder[client]
                chunk = client.recv(min(65536, len(group) - len(payload)))
                self.assertTrue(chunk)
                payload.extend(chunk)
                if len(payload) == len(group):
                    self.assertTrue(payload == group, 'Out-of-order or missing replay bytes')
                    del remainder[client]
        self.assertTrue(not remainder)
        self.wait_for(lambda: not feed.joining)
        # Neither reader may get a duplicated prefix when live data resumes.
        self.assertEqual(os.write(feed.write_fd, DELTA), len(DELTA))
        for client in (first, second):
            with client.makefile('rb') as stream:
                self.assertEqual(stream.read(len(DELTA)), DELTA)

    def test_large_clean_join_preserves_order_and_releases_extra_room(self):
        feed, group = self.full_rate_join()
        client = Mock()
        feed.listener.accept.return_value = (client, None)
        sent = bytearray()
        def consume(buf):
            sent.extend(buf[:65536])
            return min(len(buf), 65536)
        client.send.side_effect = consume
        feed.accept()
        self.assertIn(client, feed.joining)
        feed.forward(DELTA)
        for _ in range(32):
            if not feed.clients[client]:
                break
            feed.send(client)
        self.assertEqual(sent, group + DELTA)
        self.assertFalse(feed.joining)
        self.assertFalse(feed.clients[client])
        self.assertEqual(feed.gop, group + DELTA)
        # A live reader must now obey the same limits as before.
        client.send.side_effect = BlockingIOError()
        feed.send(client, b'a' * tap.MAX_PENDING)
        feed.send(client, b'b')
        self.assertNotIn(client, feed.clients)

    def test_large_join_cannot_extend_deadlines_or_back_up_a_reader(self):
        for late in (False, True):
            with self.subTest(late=late):
                feed, _ = self.full_rate_join()
                client = Mock()
                feed.listener.accept.return_value = (client, None)
                client.send.side_effect = BlockingIOError()
                feed.accept()
                self.assertIn(client, feed.joining)
                pending, deadline, _ = feed.clients[client]
                with patch.object(tap.time, 'monotonic', return_value=deadline + (.01 if late else -.01)):
                    feed.send(client, b'' if late else b'x' * (tap.MAX_JOIN_PENDING-len(pending)+1))
                client.close.assert_called_once()
                self.assertNotIn(client, feed.clients)
                self.assertFalse(feed.joining)

    def test_large_join_does_not_expand_recovery_or_allow_damaged_data(self):
        feed, _ = self.full_rate_join()
        repair, client = Mock(), Mock()
        feed.recovery.accept.return_value = (repair, None)
        feed.accept(recovery=True)
        repair.send.assert_not_called()
        repair.close.assert_called_once()
        self.assertIsNone(feed.recovery_reader)
        feed.discontinuity()
        feed.listener.accept.return_value = (client, None)
        feed.accept()
        feed.forward(DELTA)
        self.assertFalse(feed.gop or feed.damaged or feed.joining)
        client.send.assert_not_called()
        feed.unsafe_until = 0
        client.send.return_value = len(IDR)
        feed.forward(IDR)
        self.assertEqual(feed.clients[client], ())
        self.assertFalse(feed.previous)

    def test_large_group_never_serves_a_stale_or_truncated_start(self):
        for kind in ('expired', 'idle', 'overflow', 'next'):
            with self.subTest(kind=kind):
                feed, _ = self.full_rate_join()
                if kind == 'expired':
                    feed.gop_start -= tap.MAX_GOP_AGE + .1
                elif kind == 'idle':
                    feed.gop_end -= tap.MAX_GOP_IDLE + .1
                elif kind == 'overflow':
                    for _ in range(30):
                        feed.forward(DELTA * 100)
                    self.assertFalse(feed.gop)
                else:
                    feed.forward(IDR)
                    self.assertFalse(feed.previous)
                    self.assertEqual(feed.gop, IDR)
                    continue
                client = Mock()
                feed.listener.accept.return_value = (client, None)
                feed.accept()
                client.send.assert_not_called()
                self.assertIsNone(feed.clients[client])
                self.assertFalse(feed.joining)

    def test_long_or_large_gop_is_discarded_not_truncated(self):
        feed = self.launch()
        with patch.object(tap, 'MAX_GOP', len(IDR + DELTA)):
            os.write(feed.write_fd, IDR + DELTA)
            self.wait_for(lambda: feed.gop == IDR + DELTA)
            os.write(feed.write_fd, DELTA)
            self.wait_for(lambda: not feed.gop)
        with patch.object(tap, 'MAX_GOP_AGE', .2), patch.object(tap, 'MAX_GOP_IDLE', 5):
            os.write(feed.write_fd, IDR)
            self.wait_for(lambda: feed.gop == IDR)
            self.wait_for(lambda: not feed.gop, timeout=1)
        client = self.connect()
        self.wait_for(lambda: len(feed.clients) == 1)
        self.assertIsNone(next(iter(feed.clients.values())))

    def test_writable_publisher_can_drain_after_a_late_wakeup_in_byte_order(self):
        feed = tap.LiveTap()
        feed.poll = Mock()
        listener = Mock()
        sent = bytearray()

        def write(buf):
            part = buf[:3]
            sent.extend(part)
            return len(part)

        listener.send.side_effect = write
        feed.clients[listener] = (bytearray(b'abcd'), 10, False)
        with patch.object(tap.time, 'monotonic', side_effect=[10.032, 10.05]):
            feed.send(listener, b'ef')
            self.assertEqual(feed.clients[listener], (bytearray(b'def'), 10.25, True))
            feed.send(listener)
        self.assertEqual(sent, b'abcdef')
        self.assertEqual(feed.clients[listener], ())
        listener.close.assert_not_called()

    def test_a_partial_drain_survives_backpressure_but_cannot_renew_the_deadline(self):
        feed = tap.LiveTap()
        feed.poll = Mock()
        listener = Mock()
        feed.clients[listener] = (bytearray(b'abcd'), 10, False)
        listener.send.side_effect = [1, BlockingIOError(), 1]
        with patch.object(tap.time, 'monotonic', side_effect=[10.032, 10.033, 10.249, 10.251]):
            feed.send(listener)
            feed.send(listener, b'ef')
            feed.send(listener)
            self.assertEqual(feed.clients[listener], (bytearray(b'cdef'), 10.25, True))
            feed.send(listener)
        self.assertFalse(feed.clients)
        self.assertEqual(listener.send.call_count, 3)
        listener.close.assert_called_once()

    def test_a_reader_making_progress_can_finish_an_interrupted_join(self):
        feed = tap.LiveTap()
        feed.poll = Mock()
        listener = Mock()
        feed.clients[listener] = ()
        listener.send.side_effect = [1, 1, BlockingIOError(), 3]
        with patch.object(tap.time, 'monotonic', side_effect=[10, 10.39, 10.427, 10.55]):
            feed.send(listener, b'abcd')
            feed.send(listener)
            feed.send(listener, b'e')
            self.assertEqual(feed.clients[listener], (bytearray(b'cde'), 10.65, True))
            feed.send(listener)
        self.assertEqual(feed.clients[listener], ())
        listener.close.assert_not_called()

    def test_late_wakeup_rejects_an_overfull_queue_or_an_unresponsive_reader(self):
        for late, result, size, recovery, calls in (
                (.032, BlockingIOError(), 10, False, 1),
                (.032, 0, 10, False, 1),
                (.251, 1, 10, False, 0),
                (.032, 1, tap.MAX_PENDING, False, 0),
                (.032, 1, 10, True, 0)):
            with self.subTest(late=late, size=size, recovery=recovery, result=result):
                feed = tap.LiveTap()
                feed.poll = Mock()
                listener = Mock()
                listener.send.side_effect = [result]
                feed.clients[listener] = (bytearray(size), 10, False)
                if recovery:
                    feed.recovery_reader = listener
                with patch.object(tap.time, 'monotonic', return_value=10 + late):
                    feed.send(listener, b'x')
                self.assertEqual(listener.send.call_count, calls)
                self.assertFalse(feed.clients)
                listener.close.assert_called_once()

    def test_slow_reader_is_evicted_and_replacement_gets_new_data(self):
        feed = self.launch()
        idle = self.connect()
        self.wait_for(lambda: len(feed.clients) == 1)
        os.set_blocking(feed.write_fd, False)
        block = memoryview(IDR * 8192)
        deadline = time.monotonic() + 5
        while block and time.monotonic() < deadline:
            if select.select([], [feed.write_fd], [], .2)[1]:
                block = block[os.write(feed.write_fd, block):]
        self.assertFalse(block)
        self.wait_for(lambda: not feed.clients)
        self.assertTrue(idle.recv(1))
        self.wait_for(lambda: not select.select([feed.read_fd], [], [], 0)[0])
        client = self.connect()
        self.wait_for(lambda: len(feed.clients) == 1)
        os.write(feed.write_fd, IDR)
        with client.makefile('rb') as stream:
            self.assertEqual(stream.read(len(IDR)), IDR)

    def camera(self):
        db = C.init_db()
        self.addCleanup(db.close)
        source = str(self.root / 'camera.mp4')
        db.execute("INSERT INTO cameras(id,name,url_main,audio,video_codec,audio_codec) "
                   "VALUES('gate','Gate',?,1,'h264','aac')", (source,))
        return db.execute('SELECT * FROM cameras').fetchone()

    def test_audio_policy_and_main_output_order(self):
        camera = self.camera()
        writer = record.Recorder(camera)
        for audio in (0, 1):
            cmd = writer.build_cmd(dict(camera, audio=audio), tap_fd=12)
            self.assertEqual(cmd.count('-i'), 1)
            self.assertEqual(cmd[-1], str(Path(C.live_dir('gate', 'main')) / 'index.m3u8'))
            output = cmd[next(i for i, v in enumerate(cmd) if v.endswith('.part'))+1:cmd.index('pipe:12')]
            self.assertIn('mpegts', output)
            self.assertEqual(cmd.count('-time_base:v'), 1)
            self.assertEqual(output[output.index('-time_base:v')+1], '1:90000')
            self.assertEqual('0:a:0?' in output, bool(audio))
            self.assertEqual(output[output.index('-c:v')+1], 'copy')
            self.assertEqual(output[output.index('-drop_pkts_on_overflow')+1], '1')
        self.assertNotIn('pipe:12', writer.build_cmd(dict(camera, video_codec='hevc'), tap_fd=12))
        self.assertNotIn('-time_base:v', writer.build_cmd(camera))

    @unittest.skipUnless(shutil.which(C.FFMPEG) and shutil.which(C.FFPROBE), 'FFmpeg required')
    def test_live_burst_uses_clock_ticks_not_whole_frames(self):
        # Stream-copy an unpaced burst below the FIFO capacity, including
        # reordered video. FFmpeg 5 may otherwise round each tick up to 50 ms.
        def packets(data):
            raw = subprocess.check_output([C.FFPROBE, '-v', 'error', '-f', 'mpegts',
                '-show_packets', '-show_entries', 'packet=pts,dts', '-of', 'json',
                'pipe:0'], input=data, timeout=15)
            return [(int(p['dts']), int(p['pts'])-int(p['dts']))
                    for p in json.loads(raw)['packets']]

        ff = [C.FFMPEG, '-nostdin', '-v', 'error']
        for b in (0, 2):
            with self.subTest(b_frames=b):
                clip = subprocess.check_output(ff + ['-f', 'lavfi', '-i',
                    'testsrc2=size=128x72:rate=20:duration=1.2', '-c:v', 'libx264',
                    '-bf', str(b), '-g', '20', '-f', 'mpegts', 'pipe:1'], timeout=15)
                source = packets(clip)
                output = subprocess.check_output(ff + ['-f', 'mpegts', '-i', 'pipe:0',
                    '-map', '0:v', '-c:v', 'copy', *tap.tap_output(1)], input=clip, timeout=15)
                result = packets(output)
                self.assertEqual(len(result), 24)
                self.assertEqual(bool(max(o for _, o in source)), bool(b))
                for (_, old), (_, new) in zip(source, result):
                    self.assertLess(abs(new-old), 450)
                gaps = [v[0]-u[0] for u, v in zip(result, result[1:])]
                self.assertGreater(min(gaps), 0)
                self.assertLess(sorted(gaps)[len(gaps)//2], 900)

    def test_writer_retries_without_tap_when_ffmpeg_cannot_start(self):
        writer = record.Recorder(self.camera())
        seen = []

        def reject(cmd, **kwargs):
            seen.append(kwargs['pass_fds'])
            if len(seen) == 2:
                writer.stop_flag.set()
            raise OSError('Test launch failure')

        with patch.object(C, 'spawn', side_effect=reject):
            writer.supervise()
        self.assertEqual([len(fds) for fds in seen], [1, 0])
        self.assertFalse(self.path.exists())

    @unittest.skipUnless(shutil.which(C.FFMPEG) and shutil.which(C.FFPROBE), 'FFmpeg required')
    def test_ffmpeg_joins_running_camera_and_recording_continues(self):
        camera = self.camera()
        subprocess.run([C.FFMPEG, '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                        'testsrc2=size=640x360:rate=20', '-f', 'lavfi', '-i', 'sine=sample_rate=8000',
                        '-t', '6', '-c:v', 'libx264', '-threads', '2', '-g', '40', '-bf', '0',
                        '-preset', 'ultrafast', '-c:a', 'aac', camera['url_main']], check=True, timeout=15)
        self.enterContext(patch.object(C, 'input_args',
                                       lambda name: ['-nostdin', '-re', '-stream_loop', '-1', '-i', name]))
        writer = record.Recorder(camera)
        writer.start()
        self.addCleanup(writer.stop)
        files = lambda: list((self.root / 'recordings').rglob('*.mp4'))
        self.wait_for(lambda: self.path.exists() and files(), timeout=9)
        pid, baseline = writer.proc.pid, len(files())
        output = self.root / 'live.mp4'
        subprocess.run([C.FFMPEG, '-nostdin', '-v', 'error', '-protocol_whitelist', 'unix',
                        '-f', 'mpegts', '-probesize', '1048576', '-analyzeduration', '250000',
                        '-timeout', '4500', '-i', 'unix:' + str(self.path),
                        '-t', '1', '-map', '0:v:0', '-map', '0:a:0', '-c:v', 'copy', '-c:a', 'libopus',
                        '-ar', '48000', '-ac', '2', '-application', 'lowdelay', str(output)],
                       check=True, timeout=10)
        video, audio = C.probe(str(output), rtsp=False)['streams']
        self.assertEqual((video['codec_name'], video['width'], video['height']), ('h264', 640, 360))
        self.assertEqual(audio['codec_name'], 'opus')
        subprocess.run([C.FFMPEG, '-v', 'error', '-xerror', '-i', str(output), '-f', 'null', '-'],
                       check=True, timeout=5)
        self.wait_for(lambda: len(files()) > baseline)
        self.assertEqual(writer.proc.pid, pid)
        self.assertEqual(writer.stats['reconnects'], 0)
        self.assertEqual(C.probe(str(files()[-1]), rtsp=False)['streams'][1]['codec_name'], 'aac')
        writer.stop()
        self.assertFalse(self.path.exists())
