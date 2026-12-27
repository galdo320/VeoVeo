"""Media relay contract with no network access."""
from concurrent.futures import ThreadPoolExecutor
import json
import select
import shutil
import subprocess
import sys
import threading
import unittest
from pathlib import Path
import socket
import tempfile
from unittest.mock import Mock, patch
from nvr import api, common as C, realtime as rt, record_health
from testlab import test_api

OFFER='v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 102\r\na=recvonly\r\na=candidate:browser\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\na=recvonly\r\n'


class RealtimeTests(unittest.TestCase):
    post=test_api.APIContract.post
    def setUp(self):
        test_api.APIContract.setUp(self)
        self.browser={'user':'admin'}
        self.handler.session=lambda:self.browser
        self.handler.headers={'Content-Type':'application/json'}
        self.path='/api/cameras/lab/webrtc'
        self.request={'action':'offer','offer':OFFER}
        self.db=C.db()
        self.db.execute("INSERT INTO cameras(id,name,url_main,audio,video_codec,audio_codec,added_ms) VALUES('lab','Lab','rtsp://lab.invalid/video',1,'h264','aac',1)")
        self.enterContext(patch.object(rt,'enabled',return_value=True))
        self.real_spawn = C.spawn
        self.spawn=self.enterContext(patch.object(C,'spawn'))
        self.spawn.return_value.poll.return_value=None
        self.exchange=self.enterContext(patch.object(rt,'_exchange',side_effect=self.reply))
        self.addCleanup(rt.shutdown)

    def reply(self,method,path,offer=None):
        if method=='DELETE':
            return 204,'',b''
        return 201,path+'/viewer-id',b'v=0\r\n'

    def test_requires_session_and_enabled_relay(self):
        self.handler.send_error_json=lambda code,msg:(code,msg)
        self.handler.session=lambda:None
        self.assertEqual(self.post(self.path,self.request)[0],401)
        self.handler.session=lambda:self.browser
        self.handler.headers['Sec-Fetch-Site']='cross-site'
        self.assertEqual(self.post(self.path,self.request)[0],403)
        self.handler.headers['Sec-Fetch-Site']='same-origin'
        with patch.object(rt,'enabled',return_value=False):
            self.assertEqual(self.post(self.path,self.request)[0],503)
        self.spawn.assert_not_called()

    def test_only_configured_h264_camera(self):
        self.assertEqual(self.post(self.path,{'action':'offer','offer':OFFER.replace('recvonly','sendonly')})[0],400)
        self.assertEqual(self.post(self.path.replace('lab','other'),self.request)[0],409)
        self.db.execute("UPDATE cameras SET video_codec='hevc'")
        self.assertEqual(self.post(self.path,self.request)[0],409)
        self.db.execute("UPDATE cameras SET video_codec='h264',enabled=0")
        self.assertEqual(self.post(self.path,self.request)[0],409)
        self.spawn.assert_not_called()

    def test_shared_source_separate_viewers(self):
        a=self.post(self.path,self.request)[1]
        b=self.post(self.path,self.request)[1]
        self.assertNotEqual(a['viewer'],b['viewer'])
        self.assertEqual(set(a),{'ok','viewer','answer','source'})
        self.assertEqual(a['source'], 'camera')
        self.spawn.assert_called_once()
        cmd=self.spawn.call_args.args[0]
        self.assertIn('copy',cmd)
        self.assertIn('libopus',cmd)
        self.assertIn('rtsp://127.0.0.1:',cmd[-1])
        self.assertNotIn(b'candidate',self.exchange.call_args.args[2])
        keep={'viewer':a['viewer'],'action':'renew'}
        self.assertEqual(self.post(self.path,keep)[0],200)
        self.browser={'user':'admin'}
        self.assertEqual(self.post(self.path,keep)[0],404)
        self.assertEqual(self.post(self.path,dict(keep,action='close'))[0],404)

    def test_live_tap_avoids_camera_and_completed_files(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as tmp, patch.object(C,'LIVE_DIR',tmp):
            path=Path(rt.tap_path('lab'))
            path.parent.mkdir(parents=True)
            with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as feed:
                feed.bind(str(path))
                feed.listen()
                with patch.object(C,'cam_urls',side_effect=AssertionError('Second reader')):
                    a=self.post(self.path,self.request)[1]
                    b=self.post(self.path,self.request)[1]
                self.assertEqual([a['source'],b['source']],['tap','tap'])
                self.spawn.assert_called_once()
                cmd=self.spawn.call_args.args[0]
                self.assertEqual(cmd[cmd.index('-i')+1],'unix:'+str(path))
                self.assertEqual(cmd[cmd.index('-protocol_whitelist')+1],'unix')
                self.assertNotIn('-re',cmd)
                self.assertIn('libopus',cmd)
                self.assertEqual(cmd[cmd.index('-c:v')+1],'copy')
                with patch.object(rt,'fresh_playlist',return_value=True):
                    c=self.post(self.path,dict(self.request,source='recorder'))[1]
                self.assertEqual(c['source'],'recorder')
                self.assertEqual(rt._pool['lab'].origin,'tap')
                self.assertEqual(self.post(self.path,dict(viewer=a['viewer'],action='renew'))[0],200)

    def test_retire_failed_tap_before_the_first_picture_request(self):
        row = self.db.execute("SELECT * FROM cameras WHERE id='lab'").fetchone()
        for origin in ('tap', 'recorder'):
            with self.subTest(origin=origin):
                args = {'tap_only': ['-i', 'unix:feed']} if origin == 'tap' else {'preview': ['-i', 'preview']}
                source = rt.Source(row, 'lab', **args)
                rt._pool['lab'] = source
                source.viewers['test'] = (self.browser, rt.time.monotonic() + rt.LEASE, '/viewer')
                source.established = True
                self.spawn.return_value.poll.side_effect = [None, 1]
                # Drive the worker on this thread with a deterministic clock.
                # The next poll sees the exit, without waiting for a new offer.
                with patch.object(source.done, 'wait', return_value=False) as tick, \
                        patch.object(C, 'close_db'), patch.object(rt, 'end_process'):
                    source.run()
                tick.assert_called_once()
                if origin == 'tap':
                    self.assertLess(tick.call_args.args[0], .225)
                else:
                    self.assertEqual(tick.call_args.args[0], .5)
                self.assertTrue(source.done.is_set())
                self.assertNotIn('lab', rt._pool)
                self.assertFalse(rt._renew('lab', 'test', self.browser, False))

    def test_only_live_arrival_clock_tap_corrects_av_jitter(self):
        row = self.db.execute('SELECT * FROM cameras').fetchone()
        with patch.object(rt, '_tap_input', return_value=['-i','unix:/local/feed.sock']):
            normal = rt.Source(row, 'lab').command
            record_health.publish('lab', {'active': True, 'arrival_clock': True})
            live = rt.Source(row, 'lab').command
            preview = rt.Source(row, 'lab', ['-i', 'index.m3u8']).command
            self.db.execute('UPDATE cameras SET audio=0')
            silent = rt.Source(self.db.execute('SELECT * FROM cameras').fetchone(), 'lab').command
        self.assertNotIn('setts', preview[preview.index('-bsf:v')+1])
        self.assertNotIn('-time_base:v', preview)
        self.assertNotIn('-af', preview)
        for cmd in (normal, live, silent):
            self.assertIn('setts', cmd[cmd.index('-bsf:v')+1])
            self.assertEqual(cmd[cmd.index('-time_base:v')+1], '1:90000')
            self.assertEqual(cmd[cmd.index('-c:v')+1], 'copy')
            self.assertNotIn('-re', cmd)
        self.assertIn('libopus', live)
        self.assertIn('-af', normal)
        self.assertIn('-af', live)
        self.assertIn('-an', silent)
        self.assertNotIn('-af', silent)

    @unittest.skipUnless(shutil.which(C.FFMPEG) and shutil.which(C.FFPROBE), 'FFmpeg required')
    def test_tap_smooths_bursts_preserves_frames_and_real_gap(self):
        def ts(args, data=None):
            return subprocess.check_output([C.FFMPEG, '-nostdin', '-v', 'error', *args,
                '-f', 'mpegts', '-pes_payload_size', '0', 'pipe:1'], input=data, timeout=15)

        def packets(data, track):
            raw = subprocess.check_output([C.FFPROBE, '-v', 'error', '-select_streams', track,
                '-show_packets', '-show_entries', 'packet=pts_time', '-of', 'json', 'pipe:0'],
                input=data, timeout=15)
            return [float(p['pts_time']) for p in json.loads(raw)['packets']]

        original = ts(['-f', 'lavfi', '-i', 'testsrc2=size=128x72:rate=20:duration=4',
                       '-f', 'lavfi', '-i', 'sine=sample_rate=16000:duration=4',
                       '-c:v', 'libx264', '-preset', 'ultrafast', '-g', '20', '-c:a', 'aac'])
        # Alternate nearly simultaneous packets with a long wait, then
        # interrupt both clocks for half a second in the middle.
        args = ['-i', 'pipe:0']
        jitter = "TS+(mod(N,2)*0.049+gte(TS*TB,2)*0.5)/TB"
        # The independent arrival-time evaluations can be one tick apart.
        source = ts(args + ['-c', 'copy', '-time_base:v', '1:90000',
                    '-bsf:v', f"setts=pts='{jitter}+1':dts='{jitter}'",
                    '-bsf:a', f"setts=ts='{jitter}'"], original)
        cmd = rt._publish(args, 'lab', True, arrival_clock=True)
        # Substitute a local TS muxer for the publisher's RTSP sink.
        out = ts(cmd[cmd.index('-i'):cmd.index('-f')], source)

        def deltas(times):
            return [b - a for a, b in zip(times, times[1:])]

        raw = packets(source, 'v')
        video, audio = packets(out, 'v'), packets(out, 'a')
        self.assertLess(min(deltas(raw)), .002)
        self.assertEqual(len(video), len(raw))
        self.assertEqual(sum(d > .45 for d in deltas(video)), 1)
        self.assertTrue(all(.043 < d < .057 or d > .45 for d in deltas(video)))
        self.assertGreater(len(audio), 190)
        self.assertTrue(all(abs(d - .020) < .001 for d in deltas(audio)))
        self.assertLess(abs(audio[-1] - video[-1]), .2)

    def writer(self, state, started_ago=0):
        now = C.now_ms()
        record_health.publish('lab', dict(active=True, valid=state=='recording', state=state,
                                          started_ms=now-started_ago, last_reconnect_ms=now-started_ago,
                                          last_write_ms=now, last_frame_ms=now))

    def test_missing_socket_during_reconnect_never_adds_an_rtsp_reader(self):
        for state in ('interrupted','reconnecting','starting','recording'):
            self.writer(state)
            self.assertEqual(self.post(self.path, self.request)[0], 503)
        self.spawn.assert_not_called()
        self.assertNotIn('lab', rt._pool)
        with patch.object(rt, 'fresh_playlist', return_value=True):
            self.assertEqual(self.post(self.path, self.request)[1]['source'], 'recorder')
        with patch.object(rt, '_tap_input', return_value=['-i','unix:/local/feed.sock']):
            self.assertEqual(self.post(self.path, self.request)[1]['source'], 'tap')
        for call in self.spawn.call_args_list:
            self.assertNotIn('rtsp://lab.invalid/video', call.args[0])
            self.assertIn('libopus', call.args[0])

    def test_direct_reader_yields_to_reconnecting_recorder_then_returns_if_no_tap(self):
        self.writer('recording', 30000)
        self.assertEqual(self.post(self.path, self.request)[1]['source'], 'camera')
        src = rt._pool['lab']
        self.writer('reconnecting')
        src.join(timeout=2)
        self.assertFalse(src.is_alive())
        self.spawn.return_value.terminate.assert_called_once()
        self.assertEqual(self.post(self.path, self.request)[0], 503)
        self.writer('recording', 30000)
        self.assertEqual(self.post(self.path, self.request)[1]['source'], 'camera')

    def test_unusable_tap_path_does_not_open_files(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as tmp, patch.object(C,'LIVE_DIR',tmp):
            path=Path(rt.tap_path('lab'))
            path.parent.mkdir(parents=True)
            path.touch()
            self.assertIsNone(rt._tap_input('lab'))
            self.assertIsNone(rt._tap_input('../lab'))
            with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as feed:
                other=path.with_name('other.sock')
                feed.bind(str(other))
                path.unlink()
                path.symlink_to(other)
                self.assertIsNone(rt._tap_input('lab'))

    def test_new_viewer_joins_live_tap_while_other_viewer_uses_slow_fallback(self):
        with patch.object(rt,'fresh_playlist',return_value=True):
            old=self.post(self.path,dict(self.request,source='recorder'))[1]
        with patch.object(rt,'_tap_input',return_value=['-i','unix:/local/feed.sock']):
            new=self.post(self.path,self.request)[1]
            self.assertEqual(new['source'],'tap')
            self.assertEqual(self.post(self.path,dict(self.request,source='recorder'))[1]['source'],'recorder')
        self.assertEqual(self.spawn.call_count,2)
        self.assertEqual(self.post(self.path,dict(viewer=old['viewer'],action='renew'))[0],200)
        self.assertEqual(self.post(self.path,dict(viewer=new['viewer'],action='close'))[0],200)
        self.assertEqual(rt._pool['lab'].origin,'recorder')

    def test_probe_preserves_relay_when_feed_missing_or_pool_full(self):
        probe = dict(self.request, source='tap')
        with patch.object(rt, 'fresh_playlist', return_value=True):
            old = self.post(self.path, dict(self.request, source='recorder'))[1]
        with patch.object(rt, '_tap_input', return_value=None), patch.object(C, 'cam_urls', side_effect=AssertionError):
            self.assertEqual(self.post(self.path, probe)[0], 503)
        with patch.object(rt, '_tap_input', return_value=['-i', 'unix:/local/feed.sock']), patch.object(rt, 'MAX_CAMERAS', 1):
            self.assertEqual(self.post(self.path, probe)[0], 503)
        self.assertEqual(rt._pool['lab'].origin, 'recorder')
        self.assertEqual(self.post(self.path, dict(viewer=old['viewer'], action='renew'))[0], 200)
        self.spawn.assert_called_once()

    def test_background_handoff_reuses_publisher_and_keeps_audio(self):
        probe = dict(self.request, source='tap')
        with patch.object(rt, 'fresh_playlist', return_value=True):
            old = self.post(self.path, dict(self.request, source='recorder'))[1]
        with patch.object(rt, '_tap_input', return_value=['-i', 'unix:/local/feed.sock']), patch.object(C, 'cam_urls', side_effect=AssertionError):
            first = self.post(self.path, probe)[1]
            second = self.post(self.path, probe)[1]
        self.assertEqual([first['source'], second['source']], ['tap', 'tap'])
        self.assertEqual(self.spawn.call_count, 2)
        self.assertIn('libopus', self.spawn.call_args.args[0])
        self.assertEqual(self.post(self.path, dict(viewer=old['viewer'], action='close'))[0], 200)
        self.assertEqual(self.post(self.path, dict(viewer=first['viewer'], action='renew'))[0], 200)
        self.assertEqual(rt._pool['lab'].origin, 'tap')

    def test_failed_probe_cannot_start_a_second_relay(self):
        self.spawn.return_value.poll.return_value = 1
        with patch.object(rt, '_tap_input', return_value=['-i', 'unix:/local/feed.sock']), patch.object(rt, 'fresh_playlist', return_value=True):
            self.assertEqual(self.post(self.path, dict(self.request, source='tap'))[0], 503)
        self.spawn.assert_called_once()
        self.assertNotIn('lab', rt._pool)

    def test_failed_tap_recovers_once_without_opening_camera(self):
        owners = []
        def launch(*args, **kwargs):
            owners.append(threading.current_thread())
            return Mock(**{'poll.return_value':1 if len(owners) == 1 else None})
        self.spawn.side_effect = launch
        with patch.object(rt,'_tap_input',return_value=['-i','unix:/local/feed.sock']), \
                patch.object(rt,'fresh_playlist',return_value=True), \
                patch.object(C,'cam_urls',side_effect=AssertionError('Second reader')):
            self.assertEqual(self.post(self.path,self.request)[1]['source'],'recorder')
        self.assertEqual(self.spawn.call_count,2)
        self.assertEqual(owners, [rt._pool['lab'], rt._pool['lab']])

    def test_failed_launch_releases_offer_and_slot(self):
        self.spawn.side_effect = FileNotFoundError()
        self.assertEqual(self.post(self.path, self.request), (503, {'ok':False, 'code':'source_unavailable'}))
        self.assertNotIn('lab', rt._pool)
        self.exchange.assert_not_called()
        self.spawn.side_effect = None
        self.assertEqual(self.post(self.path, self.request)[0], 200)

    def test_stop_during_launch_reaps_publisher(self):
        started, resume = threading.Event(), threading.Event()
        def launch(*args, **kwargs):
            started.set()
            resume.wait(4)
            return self.spawn.return_value
        self.spawn.side_effect = launch
        with ThreadPoolExecutor(max_workers=1) as requests:
            future = requests.submit(self.transient_offer)
            try:
                self.assertTrue(started.wait(3))
                source = rt._pool['lab']
                rt.stop_camera('lab')
            finally:
                resume.set()
            self.assertEqual(future.result(timeout=5)[0], 503)
        source.join(2)
        self.assertFalse(source.is_alive())
        self.assertNotIn('lab', rt._pool)
        self.spawn.return_value.terminate.assert_called_once()
        self.exchange.assert_not_called()

    def transient_offer(self):
        try:
            return self.post(self.path, self.request)
        finally:
            C.close_db()

    @unittest.skipIf(sys.platform == 'win32', 'Requires select on a pipe')
    def test_publisher_outlives_http_thread(self):
        # Use a disposable child in place of FFmpeg. On Linux this runs the
        # actual wrapper. Wait for exec so the parent-death signal is armed.
        def launch(*args, **kwargs):
            return self.real_spawn([sys.executable, '-B', '-c',
                                    'import time; print("ready", flush=True); time.sleep(30)'],
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.spawn.side_effect = launch
        def reply(method, path, offer=None):
            if method == 'POST':
                pipe = rt._pool['lab'].proc.stdout
                self.addCleanup(pipe.close)
                self.assertTrue(select.select([pipe], [], [], 5)[0])
                self.assertEqual(pipe.readline(), b'ready\n')
            return self.reply(method, path, offer)
        self.exchange.side_effect = reply
        with ThreadPoolExecutor(max_workers=1) as requests:
            status, viewer = requests.submit(self.transient_offer).result(timeout=8)
            self.assertEqual(status, 200)
            source = rt._pool['lab']
        # The request thread has exited. A second request must be able to renew.
        with self.assertRaises(subprocess.TimeoutExpired):
            source.proc.wait(timeout=.3)
        self.assertEqual(self.post(self.path, {'viewer':viewer['viewer'], 'action':'renew'})[0], 200)
        rt.shutdown()
        self.assertIsNotNone(source.proc.poll())

    def test_logout_before_offer_finishes_cannot_revive_the_link(self):
        def delayed(method, path, offer=None):
            if method == 'POST':
                rt.logout(self.browser)
            return self.reply(method, path, offer)
        self.exchange.side_effect = delayed
        code, reply = self.post(self.path, self.request)
        self.assertNotEqual(code, 200)
        self.assertNotIn('answer', reply)
        self.assertEqual(self.exchange.call_args.args[0], 'DELETE')
        self.assertFalse(any(s.viewers for s in rt._pool.values()))
        self.assertNotEqual(rt.request('lab', self.browser, self.request)[0], 200)

    def test_expired_lease_cannot_complete_during_offer(self):
        def expire(method, path, offer=None):
            if method == 'POST':
                with rt._lock:
                    viewers = rt._pool['lab'].viewers
                    key, = viewers
                    viewers[key] = (self.browser, 0, None)
            return self.reply(method, path, offer)
        self.exchange.side_effect = expire
        self.assertNotEqual(self.post(self.path, self.request)[0], 200)
        self.assertFalse(any(s.viewers for s in rt._pool.values()))

    def test_transient_disconnect_failure_is_scoped_to_one_viewer(self):
        a = self.post(self.path, self.request)[1]
        b = rt.request('lab', other := {'user':'guest'}, self.request)[1]
        self.exchange.reset_mock()
        self.exchange.side_effect = [OSError('busy'), (204, '', b'')]
        self.assertEqual(self.post(self.path, dict(action='close', viewer=a['viewer']))[0], 200)
        self.assertEqual(self.exchange.call_count, 2)
        self.assertEqual(self.exchange.call_args_list[0], self.exchange.call_args_list[1])
        self.assertEqual(rt.request('lab', other, dict(action='renew', viewer=b['viewer']))[0], 200)
        self.exchange.side_effect = self.reply

    def test_unconfirmed_logout_stops_only_the_affected_publisher(self):
        self.post(self.path, self.request)
        other = {'user':'other'}
        still = rt.request('lab', other, self.request)[1]
        self.db.execute("INSERT INTO cameras(id,name,url_main,audio,video_codec,added_ms) "
                        "VALUES('away','Away','rtsp://lab.invalid/away',0,'h264',1)")
        unaffected = rt.request('away', other, self.request)[1]
        self.exchange.side_effect = [(503, '', b''), (503, '', b''), (204, '', b'')]
        src = rt._pool['lab']
        rt.logout(self.browser)
        self.assertTrue(src.done.wait(2))
        src.join(2)
        self.assertFalse(src.is_alive())
        self.assertEqual(rt.request('lab', other, dict(action='renew', viewer=still['viewer']))[0], 404)
        self.assertEqual(rt.request('away', other, dict(action='renew', viewer=unaffected['viewer']))[0], 200)
        self.exchange.side_effect = self.reply

    def test_audio_disabled_and_logout(self):
        self.db.execute('UPDATE cameras SET audio=0')
        a=self.post(self.path,self.request)[1]
        cmd=self.spawn.call_args.args[0]
        self.assertIn('-an',cmd)
        self.assertNotIn('libopus',cmd)
        rt.logout(self.browser)
        self.assertEqual(self.post(self.path,dict(viewer=a['viewer'],action='renew'))[0],404)

    def test_gateway_unavailable(self):
        self.exchange.side_effect=ConnectionRefusedError()
        self.assertEqual(self.post(self.path,self.request),(503,{'ok':False,'code':'bridge_unavailable'}))

    def test_reuse_fresh_recorder_preview_after_camera_refuses_second_reader(self):
        self.spawn.side_effect = [Mock(**{'poll.return_value':1}), Mock(**{'poll.return_value':None})]
        with patch.object(rt, 'fresh_playlist', return_value=True) as available:
            a = self.post(self.path, self.request)[1]
            b = self.post(self.path, self.request)[1]
        self.assertEqual(a['source'], 'recorder')
        self.assertEqual(b['source'], 'recorder')
        self.assertNotEqual(a['viewer'], b['viewer'])
        available.assert_called_once_with('lab','picture')
        self.assertEqual(self.spawn.call_count, 2)
        cmd = self.spawn.call_args.args[0]
        self.assertIn('libopus', cmd)
        self.assertEqual(cmd[cmd.index('-c:v')+1], 'copy')
        self.assertEqual(cmd[cmd.index('-protocol_whitelist')+1], 'file')
        self.assertTrue(cmd[cmd.index('-i')+1].endswith('/lab/picture/index.m3u8'))
        self.assertNotIn('rtsp://lab.invalid/video',cmd)

    def test_manual_recorder_retry_never_opens_another_camera_reader(self):
        request = dict(self.request, source='recorder')
        with patch.object(rt, 'fresh_playlist', return_value=False):
            self.assertEqual(self.post(self.path,request)[1]['code'], 'media_unavailable')
        self.spawn.assert_not_called()
        with patch.object(rt, 'fresh_playlist', return_value=True):
            self.assertEqual(self.post(self.path,request)[1]['source'], 'recorder')
        self.spawn.assert_called_once()
        self.assertNotIn('rtsp://lab.invalid/video', self.spawn.call_args.args[0])

    def test_recorder_retry_keeps_other_live_viewers_and_reuses_each_feed(self):
        request = dict(self.request, source='recorder')
        direct_browser = self.browser
        first = self.post(self.path, self.request)[1]
        direct_path = self.exchange.call_args.args[1]
        self.browser = {'user':'admin'}
        with patch.object(rt, 'fresh_playlist', return_value=True) as fresh:
            second = self.post(self.path, request)[1]
            recorder_path = self.exchange.call_args.args[1]
            third = self.post(self.path, request)[1]
            self.assertEqual(self.exchange.call_args.args[1], recorder_path)
        fresh.assert_called_once_with('lab','picture')
        self.assertNotEqual(recorder_path, direct_path)
        self.assertEqual([v['source'] for v in (first,second,third)], ['camera','recorder','recorder'])
        self.assertNotEqual(second['viewer'], third['viewer'])
        self.assertEqual(self.spawn.call_count, 2)
        cmd = self.spawn.call_args.args[0]
        self.assertIn('libopus', cmd)
        self.assertEqual(cmd[cmd.index('-c:v')+1], 'copy')
        self.assertTrue(cmd[cmd.index('-i')+1].endswith('/lab/picture/index.m3u8'))
        self.assertNotIn('rtsp://lab.invalid/video', cmd)
        self.assertEqual(self.post(self.path,dict(viewer=first['viewer'],action='close'))[0],404)
        recorder_browser = self.browser
        self.browser = direct_browser
        fourth = self.post(self.path, self.request)[1]
        self.assertEqual(fourth['source'], 'camera')
        self.assertEqual(self.exchange.call_args.args[1], direct_path)
        self.assertEqual(self.post(self.path,dict(viewer=second['viewer'],action='renew'))[0],404)
        for viewer in (first, fourth):
            self.assertEqual(self.post(self.path,dict(viewer=viewer['viewer'],action='renew'))[0],200)
            self.assertEqual(self.post(self.path,dict(viewer=viewer['viewer'],action='close'))[0],200)
        self.assertEqual(rt._pool['lab'].origin, 'recorder')
        self.assertEqual(self.post(self.path,self.request)[1]['source'], 'recorder')
        self.assertEqual(self.exchange.call_args.args[1], recorder_path)
        self.assertEqual(self.spawn.call_count, 2)
        self.browser = recorder_browser
        for viewer in (second, third):
            self.assertEqual(self.post(self.path,dict(viewer=viewer['viewer'],action='renew'))[0],200)
            self.assertEqual(self.post(self.path,dict(viewer=viewer['viewer'],action='close'))[0],200)

    def test_unavailable_recorder_retry_never_returns_direct_feed(self):
        first = self.post(self.path, self.request)[1]
        with patch.object(rt, 'fresh_playlist', return_value=False):
            result = self.post(self.path, dict(self.request, source='recorder'))
        self.assertEqual(result, (503, {'ok':False,'code':'media_unavailable'}))
        self.spawn.assert_called_once()
        self.assertEqual(self.post(self.path,dict(viewer=first['viewer'],action='renew'))[0],200)

    def test_closing_recorder_first_keeps_direct_process(self):
        camera, preview = (Mock(**{'poll.return_value':None}) for _ in range(2))
        self.spawn.side_effect = [camera, preview]
        direct = self.post(self.path,self.request)[1]
        with patch.object(rt, 'fresh_playlist', return_value=True):
            recorder = self.post(self.path,dict(self.request,source='recorder'))[1]
        worker = rt._pool['lab','recorder']
        self.assertEqual(self.post(self.path,dict(viewer=recorder['viewer'],action='close'))[0],200)
        worker.join(timeout=2)
        preview.terminate.assert_called_once()
        camera.terminate.assert_not_called()
        self.assertEqual(self.post(self.path,dict(viewer=direct['viewer'],action='renew'))[0],200)
        self.assertEqual(self.post(self.path,self.request)[1]['source'], 'camera')
        self.assertEqual(self.spawn.call_count, 2)

    def test_parallel_publisher_respects_limit_then_replaces_idle_camera(self):
        request = dict(self.request, source='recorder')
        with patch.object(rt, 'MAX_CAMERAS', 1), patch.object(rt, 'fresh_playlist', return_value=True):
            first = self.post(self.path, self.request)[1]
            self.assertEqual(self.post(self.path, request)[1]['code'], 'busy')
            self.spawn.assert_called_once()
            self.assertEqual(self.post(self.path,dict(viewer=first['viewer'],action='close'))[0],200)
            self.assertEqual(self.post(self.path, request)[1]['source'], 'recorder')
        self.assertEqual(self.spawn.call_count, 2)

    def test_stop_camera_ends_both_feeds(self):
        direct = self.post(self.path,self.request)[1]
        with patch.object(rt, 'fresh_playlist', return_value=True):
            recorder = self.post(self.path,dict(self.request,source='recorder'))[1]
        rt.stop_camera('lab')
        for viewer in (direct, recorder):
            self.assertEqual(self.post(self.path,dict(viewer=viewer['viewer'],action='renew'))[0],404)

    def test_no_archive_fallback_or_retries(self):
        self.spawn.return_value.poll.return_value=1
        with patch.object(rt, 'fresh_playlist', return_value=False):
            self.assertEqual(self.post(self.path,self.request)[1]['code'], 'publisher_unavailable')
        self.spawn.assert_called_once()
        self.exchange.assert_not_called()

    def test_one_retry_only_and_respect_audio_off(self):
        self.db.execute('UPDATE cameras SET audio=0')
        self.spawn.return_value.poll.return_value=1
        with patch.object(rt, 'fresh_playlist', return_value=True):
            self.assertEqual(self.post(self.path,self.request)[1]['code'], 'publisher_unavailable')
        self.assertEqual(self.spawn.call_count, 2)
        self.assertIn('-an',self.spawn.call_args.args[0])
        self.assertNotIn('libopus',self.spawn.call_args.args[0])

    def test_signaling_error_is_categorical(self):
        self.exchange.side_effect=lambda *_:(400,'',b'private upstream details')
        self.assertEqual(self.post(self.path,self.request),(503,{'ok':False,'code':'signaling_failed'}))

    def test_close_and_release(self):
        key=self.post(self.path,self.request)[1]['viewer']
        self.assertEqual(self.post(self.path,dict(viewer=key,action='close'))[0],200)
        self.assertEqual(self.exchange.call_args.args[0],'DELETE')
        self.assertEqual(self.post(self.path,dict(viewer=key,action='renew'))[0],404)
