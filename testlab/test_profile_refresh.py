"""Saved native quality options, using in-memory camera responses only."""
import json
import unittest
from unittest.mock import patch

from nvr import api, common as C, onboarding, onvif_media, preview
from testlab import test_api, test_onboarding as fixture


READ = '/api/cameras/profiles'
REFRESH = '/api/cameras/gate/refresh-profiles'
HOST = fixture.CAM['host']


def source(name, width, height):
    return dict(fixture.sample(width, height), name=name,
                url=f'rtsp://{HOST}:8554/{name}?channel=opaque')


MAIN = source('Record', 2688, 1520)
SUB = source('Low', 640, 360)
HD = source('Medium', 1280, 720)
UHD = source('Detail', 3840, 2160)


class ProfileRefresh(unittest.TestCase):
    post = test_api.APIContract.post
    discover = fixture.SetupContract.discover

    def setUp(self):
        test_api.APIContract.setUp(self)
        self.browser = {'user': 'admin'}
        self.handler.session = lambda: self.browser
        for name in ('socket.create_connection', 'subprocess.run'):
            guard = patch(name, side_effect=AssertionError('Unexpected network or process'))
            guard.start()
            self.addCleanup(guard.stop)

    def camera(self):
        return C.db().execute("SELECT * FROM cameras WHERE id='gate'").fetchone()

    def streams(self):
        return api.camera_states()[0]['streams']

    def add(self, extras=(), separate=False, manual=False):
        login = fixture.LOGIN
        with patch.object(C, 'stream_info') as read:
            if manual:
                data = dict(login, source='rtsp', url_main=MAIN['url'], url_sub=SUB['url'],
                            extra=[row['url'] for row in extras])
                read.side_effect = [fixture.sample(p['width'], p['height']) for p in (MAIN, SUB, *extras)]
                status, result = self.post(READ, data)
            else:
                device = self.discover()
                with patch.object(onvif_media, 'profiles', return_value=[SUB, MAIN, *extras]):
                    status, result = self.post(READ, dict(login, device=device['ticket']))
            self.assertEqual(status, 200)
            heights = [p['height'] for p in result['profiles']]
            if separate:
                login = {'username': 'viewer', 'password': 'different-test-login'}
            request = dict(login, ticket=result['ticket'], name='Gate',
                           main=heights.index(1520), sub=heights.index(360))
            read.side_effect = [fixture.sample(2688, 1520), fixture.sample(640, 360)]
            self.assertEqual(self.post('/api/cameras', request), (200, {'ok': True, 'id': 'gate'}))

    def test_new_8k_onvif_channel_preserves_4k_and_recording(self):
        self.add([UHD, HD])
        self.assertTrue(self.streams()['can_refresh'])
        low = {p['height']: p['id'] for p in self.streams()['profiles']}
        before = self.camera()
        # The ONVIF encoder has no dimensions for the new channel.
        rows = [HD, source('Ultra', 0, 0), SUB, UHD, MAIN]
        with patch.object(onvif_media, 'profiles', return_value=rows) as service, \
                patch.object(C, 'stream_info', return_value=fixture.sample(7680, 4320)) as read, \
                patch.object(preview, 'stop_camera') as stop:
            result = self.post(REFRESH, {'host': '10.99.1.1', 'endpoint': 'ignored', 'password': 'ignored'})
        self.assertEqual(result, (200, {'ok': True, 'count': 5, 'missed': 0}))
        service.assert_called_once_with(fixture.CAM['endpoint'], fixture.LOGIN['username'], fixture.LOGIN['password'])
        self.assertEqual(read.call_count, 1)
        self.assertTrue(read.call_args.args[0].endswith('/Ultra?channel=opaque'))
        stop.assert_not_called()
        after = self.camera()
        for field in ('width', 'height', 'recording', 'audio', 'video_codec', 'audio_codec', 'added_ms'):
            self.assertEqual(before[field], after[field])
        self.assertEqual(C.cam_urls(before), C.cam_urls(after))
        self.assertFalse(C.setting('reconnect_gate'))
        self.assertFalse(C.setting('sub_revision_gate'))
        public = self.streams()
        self.assertEqual([p['height'] for p in public['profiles']], [4320, 2160, 1520, 720, 360])
        self.assertTrue(public['profiles'][0]['measured'])
        self.assertEqual(len({p['id'] for p in public['profiles']}), 5)
        for p in public['profiles'][1:]:
            self.assertEqual(p['id'], low[p['height']])
        self.assertTrue(preview._source('gate', low[2160])[0].endswith('/Detail?channel=opaque'))
        self.assertTrue(preview._source('gate', public['profiles'][0]['id'])[0].endswith('/Ultra?channel=opaque'))
        for secret in ('opaque', 'cam%40test', 'cam@test', fixture.LOGIN['password'], fixture.CAM['endpoint']):
            self.assertNotIn(secret, json.dumps([result, api.full_state()]))

    def test_separate_login_does_not_send_rtsp_credentials_to_onvif(self):
        self.add(separate=True)
        self.assertFalse(self.streams()['can_refresh'])
        with patch.object(onvif_media, 'profiles') as service, patch.object(C, 'stream_info') as read:
            self.assertEqual(self.post(REFRESH, {})[1]['code'], 'unsupported')
        service.assert_not_called()
        read.assert_not_called()

    def test_saved_private_manual_profiles_only_recheck_extra_urls(self):
        self.add([HD, UHD], manual=True)
        self.assertTrue(self.streams()['can_refresh'])
        old = C.cam_urls(self.camera())
        with patch.object(onvif_media, 'profiles') as service, \
                patch.object(C, 'stream_info', side_effect=[fixture.sample(7680, 4320), fixture.sample(1920, 1080)]) as read:
            self.assertEqual(self.post(REFRESH, {})[0], 200)
        service.assert_not_called()
        self.assertEqual([call.args[0].split('/')[-1] for call in read.call_args_list],
                         ['Detail?channel=opaque', 'Medium?channel=opaque'])
        self.assertEqual(C.cam_urls(self.camera()), old)
        self.assertEqual([p['height'] for p in self.streams()['profiles']], [4320, 1520, 1080, 360])

    def test_refresh_skips_live_preview_and_keeps_retired_quality_distinct(self):
        self.add([UHD, HD])
        previous = {p['height']: p['id'] for p in self.streams()['profiles']}
        rows = [dict(UHD, width=0, height=0), MAIN, source('Different', 1920, 1080), SUB]
        with patch.object(preview, 'status', return_value={previous[2160]: True}), \
                patch.object(onvif_media, 'profiles', return_value=rows), patch.object(C, 'stream_info') as read:
            self.assertEqual(self.post(REFRESH, {})[0], 200)
        read.assert_not_called()
        updated = {p['height']: p['id'] for p in self.streams()['profiles']}
        self.assertEqual(updated[2160], previous[2160])
        self.assertNotIn(previous[720], updated.values())
        self.assertIn(1080, updated)

    def test_failed_saved_channel_keeps_legacy_catalog(self):
        self.add([UHD], separate=True)
        previous = self.camera()['secret']
        with patch.object(onvif_media, 'profiles') as service, \
                patch.object(C, 'stream_info', side_effect=RuntimeError('private RTSP query')) as read:
            self.assertEqual(self.post(REFRESH, {}), (400, {'ok': False, 'code': 'unavailable'}))
        service.assert_not_called()
        self.assertEqual(read.call_count, 1)
        self.assertEqual(self.camera()['secret'], previous)
        self.assertEqual(self.streams()['profiles'][0]['height'], 2160)

    def test_changed_onvif_device_requires_user_review(self):
        self.add()
        previous = self.camera()['secret']
        with patch.object(onvif_media, 'profiles', return_value=[source('Other', 0, 0)]), \
                patch.object(C, 'stream_info') as read:
            self.assertEqual(self.post(REFRESH, {})[1]['code'], 'device_changed')
        read.assert_not_called()
        self.assertEqual(self.camera()['secret'], previous)

    def test_refresh_cannot_overwrite_concurrent_camera_change(self):
        self.add()
        def disable(*args):
            C.db().execute("UPDATE cameras SET enabled=0 WHERE id='gate'")
            return [MAIN, SUB, UHD]
        with patch.object(onvif_media, 'profiles', side_effect=disable):
            self.assertEqual(self.post(REFRESH, {})[1]['code'], 'expired')
        self.assertEqual(len(self.streams()['profiles']), 2)
        self.assertFalse(self.streams()['can_refresh'])


if __name__ == '__main__':
    unittest.main()
