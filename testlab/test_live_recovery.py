"""Local recovery must never bootstrap a new camera, lease or recording."""
import io
import os
import re
import select
import shutil
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from nvr import live_recovery as bridge, live_tap, realtime
from testlab import test_live_tap as taps


class OptionalSocket(unittest.TestCase):
    def setUp(self):
        tap = self.tap = taps.TapTests()
        self.addCleanup(tap.doCleanups)
        tap.setUp()
        self.path = Path(live_tap.recovery_path('gate'))

    def join(self):
        client = self.enterContext(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))
        client.settimeout(1)
        client.connect(str(self.path))
        return client

    def test_safe_regular_joins_and_private_primer(self):
        feed = self.tap.launch()
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        reader = self.tap.connect()
        self.tap.wait_for(lambda: len(feed.clients) == 1)
        group = taps.IDR + taps.DELTA
        os.write(feed.write_fd, group)
        self.assertEqual(reader.recv(len(group), socket.MSG_WAITALL), group)
        feed.discontinuity()
        os.write(feed.write_fd, group)
        self.assertEqual(reader.recv(len(group), socket.MSG_WAITALL), group)
        self.assertFalse(feed.gop)
        late = self.tap.connect()
        aux = self.join()
        age, = struct.unpack('!I', aux.recv(4, socket.MSG_WAITALL))
        self.assertLess(age, 1000)
        expected = taps.IDR + group
        self.assertEqual(aux.recv(len(expected), socket.MSG_WAITALL), expected)
        self.assertEqual(self.join().recv(1), b'')
        with self.assertRaises(BlockingIOError):
            late.setblocking(False)
            late.recv(1)
        feed.unsafe_until = 0
        os.write(feed.write_fd, taps.IDR)
        late.settimeout(1)
        self.assertEqual(late.recv(len(taps.IDR), socket.MSG_WAITALL), taps.IDR)
        feed.close()
        self.assertFalse(self.path.exists())

    def test_recovery_primer_tracks_video_time_across_a_late_join(self):
        def key(stamp, *, dts=False):
            n = stamp % (1 << 33)
            flags = 0x30 if dts else 0x20
            pts = bytes((flags | (n >> 29 & 14) | 1, n >> 22 & 255,
                         (n >> 14 & 254) | 1, n >> 7 & 255, (n << 1 & 254) | 1))
            header = b'\x00\x00\x01\xe0\x00\x00\x80'
            data = b'\xc0\x0a' + pts + b'\x11\0\x01\0\x01' if dts else b'\x80\x05' + pts
            return taps.TABLES + (b'\x47\x41\x00\x31\x01\x40' + header + data).ljust(188, b'\xff')

        for base in (0, 126000, (1 << 33) - 4500):
            previous, current = key(base), key(base + 180000, dts=True)
            self.assertEqual(live_tap._join_pts(previous), base)
            for wall in (1.85, 2, 2.257, 2.405):
                self.assertEqual(live_tap._reference_span(previous, current, wall), 2)
            self.assertEqual(live_tap._reference_span(previous, current, 2.6), 2.6)
            for invalid in (current[:-1], taps.IDR, key(base), key(base-90), key(base+270000)):
                self.assertEqual(live_tap._reference_span(previous, invalid, 2.2), 2.2)
            for i in (376, 379, 380, 381, 384, 388, 389, 390, 391, 393, 395):
                broken = bytearray(current)
                broken[i] = 255 if i == 380 else 0
                self.assertIsNone(live_tap._join_pts(broken), i)

    def test_primer_avoids_decoding_stale_deltas_and_preserves_split_payloads(self):
        idr = taps.IDR + b'\x11' + taps.DELTA + b'\x00'*(live_tap.TS - 1)
        self.assertEqual(live_tap._primer(idr + taps.DELTA*39), idr)
        self.assertEqual(live_tap._primer(idr), idr)
        self.assertEqual(live_tap._primer(b''), b'')

    def test_bad_path_and_empty_recovery_do_not_disable_primary(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_bytes(b'untouched')
        feed = self.tap.launch()
        self.assertIsNone(feed.recovery)
        self.tap.connect()
        self.tap.wait_for(lambda: len(feed.clients) == 1)
        feed.close()
        self.assertEqual(self.path.read_bytes(), b'untouched')
        self.path.unlink()
        second = self.tap.launch()
        self.assertEqual(self.join().recv(4), b'')
        self.assertTrue(second.thread.is_alive())

    def test_oversized_clock_never_launches_child(self):
        feed = self.enterContext(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        feed.bind(str(self.path))
        feed.listen(1)
        def write():
            with feed.accept()[0] as peer:
                peer.sendall(struct.pack('!I', 60000))
        thread = threading.Thread(target=write,daemon=True)
        thread.start()
        with patch.object(bridge.C, 'spawn') as spawn:
            self.assertEqual(list(bridge._pictures('gate',lambda: True)), [])
            spawn.assert_not_called()
        thread.join(1)
        self.assertFalse(thread.is_alive())


class Recovery(unittest.TestCase):
    def setUp(self):
        self.session = {'user':'lab'}
        self.source = SimpleNamespace(cid='gate',origin='tap',done=threading.Event(),
            viewers={'key':(self.session,time.monotonic()+20,'live-lease')})
        self.enterContext(patch.object(realtime, '_pool', {'gate':self.source}))
        self.enterContext(patch.object(bridge, '_workers', {}))
        self.enterContext(patch.object(bridge, '_playing', set()))
        self.enterContext(patch.object(bridge, '_next_start', {}))
        self.handler = Mock(wfile=io.BytesIO())
        self.handler.session.return_value = self.session

    def test_only_a_brief_empty_start_is_retried_with_the_same_lease(self):
        for mode, expected, received in (
                ('empty',2,False), ('later',2,True), ('first',1,True),
                ('timeout',2,True), ('reset',2,False), ('midread',1,True),
                ('disconnected',1,False), ('expired',1,False), ('slow',1,False)):
            with self.subTest(mode=mode):
                now = [100.]
                def wait(dt):
                    if mode == 'disconnected':
                        worker.readers.clear()
                    now[0] += dt
                def read(cid, needed):
                    self.assertTrue(needed())
                    self.assertEqual(cid, 'gate')
                    if mode == 'timeout' and pictures.call_count == 1:
                        now[0] += .25
                        raise TimeoutError
                    if mode == 'reset':
                        raise ConnectionResetError
                    if mode == 'midread':
                        yield b'jpeg'
                        raise ConnectionResetError
                    if mode == 'first' or (mode in ('later','timeout') and pictures.call_count == 2):
                        yield b'jpeg'
                    elif mode == 'slow':
                        now[0] += .55
                with patch.object(bridge,'time', SimpleNamespace(
                        monotonic=lambda:now[0], sleep=wait)), patch.object(
                        bridge,'_pictures',side_effect=read) as pictures:
                    worker = bridge._Decoder('gate')
                    worker.readers.add('x')
                    if mode == 'expired':
                        worker.until = now[0] + .10
                    expiry = worker.until
                    worker.run()
                    self.assertEqual(pictures.call_count, expected)
                    self.assertEqual(worker.until, expiry)
                    self.assertTrue(worker.done)
                    self.assertEqual(worker.latest is not None, received)

    def test_requires_current_owner_camera_and_published_tap_lease(self):
        check = lambda: bridge._owns('gate',self.session,'key')
        self.assertTrue(check())
        for camera,session,key in [('east',self.session,'key'),('gate',object(),'key'),
                                   ('gate',self.session,{}),('gate',self.session,'x'*65)]:
            self.assertFalse(bridge._owns(camera,session,key))
        self.source.origin='camera'
        self.assertFalse(check())
        self.source.origin='tap'
        self.source.done.set()
        self.assertFalse(check())
        self.source.done.clear()
        with patch.dict(self.source.viewers,key=(self.session,time.monotonic()+20,None)):
            self.assertFalse(check())
        realtime.logout(self.session)
        self.assertFalse(check())
        with patch.object(bridge, '_subscribe') as launch:
            bridge.serve(self.handler,'gate',self.session,'key')
            launch.assert_not_called()
            self.assertEqual(self.handler.send_error_json.call_args.args[0],404)

    def test_limited_shared_work_and_disconnect(self):
        ready = threading.Event()
        def wait(cid,needed):
            ready.wait(2)
            if needed():
                yield b'unused'
        with patch.object(bridge,'_pictures',wait):
            one = bridge._subscribe('a','one')
            two = bridge._subscribe('b','two')
            try:
                self.assertIsNone(bridge._subscribe('c','three'))
                self.assertIsNone(bridge._subscribe('a','one'))
                self.assertIs(one,bridge._subscribe('a','other'))
                self.assertTrue(one.needed())
                one.until = 0
                self.assertFalse(one.needed())
            finally:
                ready.set()
                one.join(2)
                two.join(2)
            self.assertFalse(bridge._workers)
            self.assertIsNone(bridge._subscribe('b','too-soon'))

    def test_one_live_wall_can_recover_four_feeds_for_one_short_burst(self):
        ready = threading.Event()
        def wait(cid, needed):
            ready.wait(3)
            yield from ()
        for cid in 'abcde':
            realtime._pool[cid] = SimpleNamespace(cid=cid, origin='tap', done=threading.Event(),
                viewers={cid:(self.session, time.monotonic()+20, 'local')})
        workers = []
        with patch.object(bridge, '_pictures', wait), patch.object(bridge, '_group_headroom') as budget:
            try:
                for cid in 'ab':
                    workers.append(bridge._subscribe(cid, cid, self.session))
                self.assertIsNone(bridge._subscribe('c', 'c', dict(self.session)))
                budget.assert_not_called()
                budget.return_value = False
                self.assertIsNone(bridge._subscribe('c', 'c', self.session))
                budget.return_value = True
                self.assertIsNone(bridge._subscribe('c', 'unknown', self.session))
                for cid in 'cd':
                    worker = bridge._subscribe(cid, cid, self.session)
                    self.assertIsNotNone(worker)
                    workers.append(worker)
                    self.assertLessEqual(worker.until-worker.started_at, 3)
                self.assertIsNone(bridge._subscribe('e', 'e', self.session))
                self.assertIs(bridge._subscribe('c', 'shared', self.session), workers[2])
                self.assertEqual(len(bridge._workers), 4)
                self.assertFalse(bridge._available('playback'))
            finally:
                ready.set()
                for worker in workers:
                    worker.join(2)
            self.assertFalse(bridge._workers)

    def test_live_burst_stays_bounded_across_playback_and_revocation(self):
        workers = [bridge._Decoder(cid, self.session) for cid in 'ab']
        for item in workers:
            item.readers.add(item.cid)
            bridge._workers[item.cid] = item
        self.assertTrue(bridge._group_burst(self.session))
        bridge._playing.add('past')
        self.assertFalse(bridge._group_burst(self.session))
        bridge._playing.clear()
        def revoke(_):
            self.assertFalse(bridge._guard.locked())
            self.session['revoked'] = True
            return True
        with patch.object(bridge, '_group_headroom', revoke):
            self.assertIsNone(bridge._subscribe('gate', 'key', self.session))
        self.assertNotIn('gate', bridge._workers)
        workers[0].started_at -= 2
        self.assertFalse(bridge._group_burst(self.session))

    def test_extra_live_work_yields_to_the_recorder_and_container_limits(self):
        from nvr import ai_worker
        with tempfile.TemporaryDirectory() as tmp, patch.object(bridge, 'Path', return_value=Path(tmp)), \
             patch.object(os, 'sched_getaffinity', create=True, return_value=set(range(4))) as cores, \
             patch.object(ai_worker, 'reserve', return_value=1 << 30) as memory, \
             patch.object(bridge.record_health, 'read') as health, patch.object(bridge.C, 'now_ms', return_value=9_000):
            health.return_value = dict(active=True, valid=True, last_write_ms=8_000)
            self.assertTrue(bridge._group_headroom('d'))
            health.return_value['last_write_ms'] = 1_000
            self.assertFalse(bridge._group_headroom('d'))
            health.return_value['last_write_ms'] = 8_000
            health.return_value['valid'] = False
            self.assertFalse(bridge._group_headroom('d'))
            health.return_value['valid'] = True
            cores.return_value = {0, 1}
            self.assertFalse(bridge._group_headroom('d'))
            cores.return_value = set(range(4))
            memory.return_value -= 1
            self.assertFalse(bridge._group_headroom('d'))
            memory.return_value += 1
            cpu = Path(tmp) / 'cpu'
            cpu.mkdir()
            (cpu/'cpu.cfs_period_us').write_text('100000')
            (cpu/'cpu.cfs_quota_us').write_text('200000')
            self.assertFalse(bridge._group_headroom('d'))
            for quota, allowed in [('max 100000', True), ('200000 100000', False),
                                   ('400000 100000', True), ('unknown', False)]:
                (Path(tmp)/'cpu.max').write_text(quota)
                self.assertEqual(bridge._group_headroom('d'), allowed)

    def test_session_rechecked_and_no_cache_or_extra_frames_after_logout(self):
        worker = bridge._Decoder('gate')
        worker.readers.add('key')
        worker.read = Mock(side_effect=[(time.monotonic()-1,b'stale'),
                                       (time.monotonic(),b'now'),(time.monotonic(),b'later')])
        self.handler.session.side_effect = [self.session,self.session,None]
        with patch.object(bridge,'_subscribe',return_value=worker):
            bridge.serve(self.handler,'gate',self.session,'key')
        self.handler.send_header.assert_any_call('Cache-Control','private, no-store')
        self.assertEqual(self.handler.wfile.getvalue(),struct.pack('!I',3)+b'now')
        self.assertFalse(worker.readers)

    def test_decoder_has_only_pipe_input_and_one_video_output(self):
        cmd = bridge._command(1200)
        self.assertEqual(cmd[cmd.index('-protocol_whitelist')+1],'pipe')
        self.assertEqual(cmd[cmd.index('-i')+1],'pipe:0')
        self.assertIn('-an',cmd)
        self.assertEqual(cmd[-1],'pipe:1')
        self.assertNotIn('rtsp',' '.join(cmd))
        self.assertGreaterEqual(int(cmd[cmd.index('-max_packet_size')+1]),live_tap.MAX_GOP)
        self.assertLessEqual(int(cmd[cmd.index('-max_packet_size')+1]),2*live_tap.MAX_PENDING)

    @unittest.skipUnless(shutil.which(bridge.C.FFMPEG), 'FFmpeg required')
    def test_short_picture_reaches_decoder_without_waiting_for_another(self):
        # Keep the feed open after picture 14. Waiting for the next packet
        # or parsing ahead by one frame both make this test time out.
        ff = [bridge.C.FFMPEG, '-v','error','-nostdin']
        sample = subprocess.check_output(ff + ['-f','lavfi','-i',
            'testsrc2=size=640x360:rate=20:duration=1.1','-c:v','libx264',
            '-threads','1','-bf','0','-g','40','-preset','ultrafast',
            '-f','mpegts','pipe:1'], timeout=15)
        data = subprocess.check_output(ff + ['-f','mpegts','-i','pipe:0',
            '-map','0:v:0','-c:v','copy',*live_tap.tap_output(1)], input=sample,timeout=15)
        starts = [i for i in range(0,len(data),live_tap.TS)
                  if data[i:i+3] == b'\x47\x41\x00']
        self.assertEqual(len(starts),22)
        limit = starts[15] - 2*live_tap.TS
        self.assertEqual(data[limit:limit+3], b'\x47\x40\x00')
        cmd = bridge._command(0)
        # Isolate the transport from wall-clock jitter. Selection against
        # the live clock is checked in the separate delayed-packet test.
        cmd[cmd.index('-vf')+1] = "select='eq(n,14)'"
        sender, receiver = socket.socketpair()
        with sender, receiver, subprocess.Popen(
                cmd, stdin=receiver, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
            try:
                sender.settimeout(3)
                sender.sendall(data[:limit])
                self.assertTrue(select.select([proc.stdout], [], [], 3)[0])
                self.assertEqual(os.read(proc.stdout.fileno(), 2), b'\xff\xd8')
            finally:
                proc.kill()

    @unittest.skipUnless(shutil.which(bridge.C.FFMPEG), 'FFmpeg required')
    def test_live_filter_handles_delayed_packets_without_showing_the_primer(self):
        # Use the real filter with a deterministic arrival clock. The first
        # two seconds stand for pictures preceding the damaged keyframe.
        with patch.object(bridge, 'time', SimpleNamespace(time=lambda: 0)):
            cmd = bridge._command(2000)
        expression = cmd[cmd.index('-vf') + 1]

        def selected(lateness, origin=0):
            clock = f'max(0,t-2+{lateness})'
            vf = (f'setpts=PTS+{origin}/TB,' + expression.replace('time(0)', clock)
                  + ',showinfo=checksum=0')
            result = subprocess.run(
                [cmd[0], '-nostdin', '-hide_banner', '-nostats', '-filter_threads', '1',
                 '-f', 'lavfi', '-i', 'color=size=64x48:rate=20:duration=3.5',
                 '-an', '-vf', vf, '-f', 'null', '-'],
                stderr=subprocess.PIPE, check=True, timeout=10, text=True)
            return [float(t) for t in re.findall(r'pts_time:\s*([\d.]+)', result.stderr)]

        for delay in (0, .120, .200, .310):
            with self.subTest(delay=delay):
                times = selected(delay)
                self.assertGreaterEqual(len(times), 7)
                self.assertGreaterEqual(times[0], 1.85 if delay < .14 else 2)
                self.assertLessEqual(times[0], 2.1)
                self.assertTrue(all(b-a >= .11 for a,b in zip(times, times[1:])))
                self.assertLessEqual(times[-1], 3.5)
        # The demuxer can retain a nonzero epoch at a live join. That
        # must never make the old keyframe or a late picture eligible.
        self.assertEqual(selected(.120, 3), selected(.120))
        self.assertEqual(selected(.335, 3), [])
        self.assertEqual(selected(.335), [])
        self.assertEqual(selected(1.0), [])

    def test_only_paired_timestamps_from_the_filter_leave_the_decoder(self):
        command = [sys.executable, '-c', r"""
import os
os.write(2,b'[Parsed_showinfo_1 @ 0xf00] n: 0 pts: 25 pts_time:0.025 test\n')
os.write(1,b'\xff\xd8one\xff\xd9\xff\xd8two\xff\xd9\xff\xd8unpaired\xff\xd9')
os.write(2,b'[Parsed_showinfo_1 @ 0xf00] n: 1 pts: 145 pts_time:0.145 test\n')
"""]
        with open(os.devnull,'rb') as media:
            self.assertEqual(list(bridge._decode(command,lambda:True,fd=media.fileno())),
                             [(25,b'\xff\xd8one\xff\xd9'),(145,b'\xff\xd8two\xff\xd9')])

    def test_archive_first_frame_shift_only_affects_the_source_seek(self):
        with open(os.devnull,'rb') as media:
            def images(cmd, needed, **kwargs):
                self.assertEqual(cmd[cmd.index('-ss')+1],'3.917')
                self.assertEqual(cmd[cmd.index('-t')+1],'2.700')
                yield 700,b'ok'
                yield 2700,b'outside'
            with patch.object(bridge,'_decode',images):
                bridge.recorded(self.handler,'gate',media.fileno(),3000,5000,1,lead_ms=1617)
                self.assertEqual(self.handler.wfile.getvalue(),struct.pack('!II',2,3000)+b'ok')

    def test_archive_uses_pinned_fd_and_stops_at_revocation_or_end(self):
        with open(os.devnull,'rb') as media:
            fd = media.fileno()
            def images(cmd, needed, **kwargs):
                self.assertEqual(kwargs['fd'],fd)
                expected = '/proc/self/fd/' if sys.platform.startswith('linux') else '/dev/fd/'
                self.assertEqual(cmd[cmd.index('-i')+1],expected+str(fd))
                self.assertIn('-an',cmd)
                self.assertIn('-nostdin',cmd)
                self.assertFalse(any('://' in arg for arg in cmd))
                yield 700,b'first'
                yield 730,b'after'
            with patch.object(bridge,'_decode',images):
                self.handler.session.side_effect = [self.session,self.session,None]
                bridge.recorded(self.handler,'gate',fd,3000,5000,1)
                self.assertNotIn('gate',bridge._playing)
                self.assertEqual(self.handler.wfile.getvalue(),struct.pack('!II',5,3000)+b'first')
                self.handler.session.side_effect = None
                bridge.recorded(self.handler,'gate',fd,3000,5000,1)
                self.assertEqual(self.handler.send_error_json.call_args.args[0],503)
                bridge.recorded(self.handler,'hall',fd,3000,3010,1)
                self.assertEqual(self.handler.wfile.getvalue(),2*(struct.pack('!II',5,3000)+b'first'))
