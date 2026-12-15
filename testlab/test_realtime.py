"""Media relay contract with no network access."""
import unittest
from unittest.mock import Mock, patch
from nvr import api, common as C, realtime as rt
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

    def test_recorder_request_keeps_active_source_then_replaces_idle_camera(self):
        request = dict(self.request, source='recorder')
        first = self.post(self.path, self.request)[1]
        second = self.post(self.path, request)[1]
        self.assertEqual(second['source'], 'camera')
        self.spawn.assert_called_once()
        for viewer in (first, second):
            self.assertEqual(self.post(self.path,dict(viewer=viewer['viewer'],action='close'))[0],200)
        with patch.object(rt, 'fresh_playlist', return_value=True):
            self.assertEqual(self.post(self.path, request)[1]['source'], 'recorder')
        self.assertEqual(self.spawn.call_count, 2)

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
