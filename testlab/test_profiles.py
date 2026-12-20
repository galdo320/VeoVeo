"""Native profile catalog, active stream accounting and recording independence."""
import json
import time
import unittest
from unittest.mock import patch

from nvr import api, common as C, onboarding, onvif_media, preview, record_health
from testlab import test_api, test_onvif_media as soap
from testlab.test_onboarding import AQARA, CHANNELS, LOGIN, aqara_info, sample


def wait(check, timeout=12):
    end = time.monotonic() + timeout
    while not check():
        if time.monotonic() >= end:
            raise AssertionError('Timed out waiting for %r' % check)
        time.sleep(.1)


class Profiles(unittest.TestCase):
    post = test_api.APIContract.post

    def setUp(self):
        test_api.APIContract.setUp(self)
        self.browser = {'user': 'admin'}
        self.handler.session = lambda: self.browser
        self.addCleanup(preview.shutdown)

    def gate(self):
        return C.db().execute("SELECT * FROM cameras WHERE id='gate'").fetchone()

    def test_verified_catalog_keeps_all_streams_and_omits_unsupported(self):
        for missing in (False, True):
            def probe(url, **kwargs):
                if missing and url.endswith('ch2'):
                    raise RuntimeError('profile unavailable')
                return dict(aqara_info(url), bitrate_bps=500000)
            with patch.object(C, 'stream_info', side_effect=probe):
                _, result = self.post('/api/cameras/profiles', AQARA)
                body = dict(LOGIN, ticket=result['ticket'], name='Gate', main=0, sub=len(result['profiles'])-1)
                code, _ = self.post('/api/cameras/gate/streams' if missing else '/api/cameras', body)
                self.assertEqual(code, 200)
            state = api.full_state()['cameras'][0]
            self.assertEqual([s['height'] for s in state['streams']['profiles']],
                             [1520,720,360] if missing else [1520,1080,720,360])
            self.assertEqual(state['streams']['profiles'][1]['bitrate_bps'], 500000)
            self.assertNotIn('ch3', json.dumps(state))
            self.assertNotIn('cam%40test', json.dumps(state))
            self.assertEqual(C.cam_urls(self.gate())[0].split('/')[-1], 'ch1')
            self.assertFalse(C.setting('reconnect_gate'))
        # SQLite is fully closed and reopened. All extra URLs are still resolved privately.
        C.close_db()
        C.init_db()
        self.addCleanup(C.close_db)
        self.assertTrue(preview._source('gate', 'p2')[0].endswith('/ch3'))
        for quality in ('main', 'sub', 'p0', 'p13', 'p03', 'p2/..', None):
            self.assertEqual(self.post('/api/cameras/gate/preview', {'quality':quality})[0], 400)

    def test_refresh_legacy_catalog_does_not_reopen_main_or_secondary(self):
        main = 'rtsp://user:private@10.23.14.95:8554/ch1'
        sub = main[:-1] + '4'
        onboarding.save({'name':'Gate'}, main, sub, sample(*CHANNELS[0]), sample(*CHANNELS[-1]), 'aqara')
        # Simulate the old two-key encrypted data.
        C.db().execute('UPDATE cameras SET secret=?', (C.encrypt(json.dumps(dict(main=main,sub=sub))),))
        args = {'host':'10.1.2.3','username':'wrong', 'port':555}
        with patch.object(C, 'stream_info', side_effect=aqara_info) as probe:
            code, data = self.post('/api/cameras/gate/refresh-profiles', args)
            self.assertEqual((code, data['count']), (200,4))
            self.assertEqual([call.args[0] for call in probe.call_args_list], [main[:-1]+'2',main[:-1]+'3'])
        self.assertEqual(C.cam_urls(self.gate()), (main,sub))
        self.assertFalse(C.setting('reconnect_gate'))
        self.assertFalse(C.setting('sub_revision_gate'))
        self.assertTrue(preview._source('gate','p2')[0].endswith('/ch3'))
        C.db().execute("UPDATE cameras SET host='10.1.2.3'")
        with patch.object(C, 'stream_info') as probe:
            self.assertEqual(self.post('/api/cameras/gate/refresh-profiles', {})[0],400)
            probe.assert_not_called()

    def test_manual_nonstandard_profiles(self):
        urls = ['rtsp://other.invalid/live/stream%d' % i for i in range(4)]
        data = dict(LOGIN, source='rtsp',url_main=urls[0],url_sub=urls[3],extra=urls[1:3])
        with patch.object(C, 'stream_info') as probe:
            denied = self.post('/api/cameras/profiles',dict(data,extra=['rtsp://elsewhere.invalid/test']))
            self.assertEqual(denied[0],400)
            probe.assert_not_called()
        sizes = [(2048,1536), (1280,960), (800,600), (320,240)]
        with patch.object(C,'stream_info',side_effect=lambda url, **kw:sample(*sizes[int(url[-1])])):
            _, result = self.post('/api/cameras/profiles',data)
            self.assertEqual([p['height'] for p in result['profiles']], [1536,960,600,240])
            body = dict(LOGIN,ticket=result['ticket'],name='Gate',main=0,sub=3)
            self.assertEqual(self.post('/api/cameras',body)[0], 200)
            self.assertEqual(self.post('/api/cameras/gate/streams',dict(body, sub=2))[0],200)
            self.assertFalse(C.setting('reconnect_gate'))
            self.assertTrue(C.setting('sub_revision_gate'))
        self.assertTrue(preview._source('gate','p3')[0].endswith('stream3'))
        with patch.object(C,'stream_info') as probe:
            self.assertEqual(self.post('/api/cameras/gate/refresh-profiles', {})[0],400)
            probe.assert_not_called()

    def test_onvif_rate_control(self):
        status, header, data = soap.profiles([(1440,1080)])
        data = data.replace(b'</tt:RateControl>', b'<tt:EncodingInterval>2</tt:EncodingInterval>'
                            b'<tt:BitrateLimit>4023</tt:BitrateLimit></tt:RateControl>')
        with patch.object(onvif_media, '_post', side_effect=[soap.caps(),(status,header,data),soap.uri(soap.STREAM+'1')]):
            result = onvif_media.profiles(soap.DEVICE,'','')[0]
        self.assertEqual((result['fps'],result['bitrate_limit_bps']), (12.5,4023000))
        self.assertNotIn('bitrate_bps', result)

    def test_abandoned_preview_expires_without_waiting_for_main(self):
        urls = ['rtsp://other.invalid/live/%d' % i for i in range(3)]
        rows = [(url,sample(*CHANNELS[i])) for i,url in enumerate(urls)]
        onboarding.save({'name':'Gate'},urls[0],urls[2],rows[0][1],rows[-1][1],'rtsp',profiles=rows)
        with patch.object(preview, 'LEASE', .25), patch.object(C, 'spawn') as spawn:
            self.assertTrue(self.post('/api/cameras/gate/preview',dict(quality='p1'))[1]['ok'])
            wait(lambda: not preview._workers, 3)
            spawn.assert_not_called()

    def test_extra_profile_yields_even_when_old_main_playlist_looks_fresh(self):
        relay = preview._Relay('gate', 'p1', 'unused', 'h264')
        with patch.object(preview, 'fresh_playlist', return_value=True), \
             patch.object(C, 'disk_usage', return_value=(0, preview.LIVE_RESERVE, 0)):
            self.assertTrue(relay.may_read())
            record_health.publish('gate', dict(active=True, state='reconnecting'))
            self.assertFalse(relay.may_read())
            now = C.now_ms()
            record_health.publish('gate', dict(active=True, valid=True, state='recording',
                                               last_write_ms=now, last_frame_ms=now))
            self.assertTrue(relay.may_read())


if __name__ == '__main__':
    unittest.main()
