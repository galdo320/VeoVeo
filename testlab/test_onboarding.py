"""API integration with synthetic discovery, ONVIF and FFprobe responses."""
import json
import unittest
from unittest.mock import patch

from nvr import api, common as C, onboarding as setup
from testlab import test_api

CAM = {'host': '10.23.14.24', 'name': 'Gate', 'model': 'Outdoor',
       'endpoint': 'http://10.23.14.24/onvif/device_service'}
LOGIN = {'username': 'cam@test', 'password': 'lab-only&/!'}
AQARA = {**LOGIN, 'host': '10.23.14.95', 'source': 'aqara'}
CHANNELS = [(2688, 1520), (1920, 1080), (1280, 720), (640, 360)]


def sample(width, height):
    return dict(width=width, height=height, fps=15, video_codec='h264', audio_codec='aac')


def aqara_info(url, **kwargs):
    return sample(*CHANNELS[int(url[-1])-1])


def onvif_samples():
    return [dict(name=name, url='rtsp://10.23.14.24/' + name + '?token=private', **sample(w, h))
            for name, (w, h) in zip(['Small', 'Main'], [CHANNELS[-1], CHANNELS[1]])]


class SetupContract(unittest.TestCase):
    post = test_api.APIContract.post

    def setUp(self):
        test_api.APIContract.setUp(self)
        self.browser = {'user': 'admin'}
        self.handler.session = lambda: self.browser

    def discover(self):
        with patch.object(setup.discovery, 'discover', return_value=[CAM, CAM, dict(CAM, host='10.23.14.50')]):
            code, result = self.post('/api/cameras/discover', {})
        self.assertEqual(code, 200)
        self.assertEqual(len(result['devices']), 1)
        return result['devices'][0]

    def test_signed_in_discovery_only(self):
        self.browser = None
        with patch.object(setup.discovery, 'discover') as search, \
                patch.object(self.handler, 'send_error_json', return_value=None) as deny:
            for path in ['discover', 'profiles']:
                self.post('/api/cameras/' + path, {})
                deny.assert_called_with(401, 'sign in required')
                self.assertFalse(search.called)
        self.browser = {'user': 'admin'}
        with patch.object(setup.discovery, 'discover', side_effect=setup.discovery.DiscoveryError()):
            self.assertEqual(self.post('/api/cameras/discover', {})[1]['code'], 'discovery_unavailable')

    def test_onvif_selection(self):
        device = self.discover()
        self.assertIsNone(device['existing_id'])
        with patch.object(setup.onvif_media, 'profiles', return_value=onvif_samples()) as read:
            _, result = self.post('/api/cameras/profiles', dict(LOGIN, device=device['ticket']))
        read.assert_called_once_with(CAM['endpoint'], LOGIN['username'], LOGIN['password'])
        self.assertEqual([s['height'] for s in result['profiles']], [1080, 360])
        body = dict(LOGIN, ticket=result['ticket'], name='Gate', main=0, sub=1)
        with patch.object(C, 'stream_info', side_effect=[sample(1920, 1080), self.info]*2):
            self.assertEqual(self.post('/api/cameras', body), (200, {'ok': True, 'id': 'gate'}))
            self.assertEqual(self.post('/api/cameras', body)[1]['code'], 'duplicate')
        self.assertEqual(self.discover()['existing_id'], 'gate')
        state = api.full_state()
        self.assertEqual(state['cameras'][0]['streams']['sub'], self.info)
        for secret in ['private', 'cam@test', 'cam%40test', LOGIN['password'], 'rtsp://10.23.14.24/Main']:
            self.assertNotIn(secret, json.dumps([device, result, state]))

    def test_four_onvif_cameras_and_two_more_brands(self):
        cameras = [dict(host=f'10.1.2.{i}', name='Aqara_IPC', model='AQARA',
                        endpoint=f'http://10.1.2.{i}/onvif/device_service') for i in range(1,5)]
        alias = dict(host='10.1.2.2', name='Entrance', model='Aqara G5 Pro', source='aqara')
        other = dict(host='10.1.2.10', name='North', source='rtsp', model='RTSP', port=7447)
        ads = cameras + [alias, CAM, other, dict(other, host='10.1.2.11', port=-1), dict(alias, host='127.0.0.1')]
        with patch.object(setup.discovery, 'discover', return_value=ads), patch.object(C, 'stream_info') as probe:
            _, result = self.post('/api/cameras/discover', {})
            probe.assert_not_called()
        devices = result['devices']
        self.assertEqual([c['source'] for c in devices], ['aqara']*4+['rtsp','onvif'])
        self.assertEqual(devices[1]['name'], 'Entrance')
        self.assertEqual(devices[4]['port'], 7447)
        with patch.object(C, 'stream_info', side_effect=aqara_info) as probe:
            for camera in devices[:4]:
                args = dict(LOGIN, source='aqara', device=camera['ticket'])
                self.assertEqual(self.post('/api/cameras/profiles', dict(args, host='10.1.2.20'))[0], 400)
                self.assertEqual(self.post('/api/cameras/profiles', dict(args, device=camera['onvif_ticket']))[0], 400)
                _, profiles = self.post('/api/cameras/profiles', args)
                self.assertEqual(len(profiles['profiles']), 4)
                self.assertEqual(profiles['host'], camera['host'])
                self.assertTrue(all('@'+camera['host']+':8554/ch' in call.args[0] for call in probe.call_args_list))
                probe.reset_mock()

    def test_expired_and_wrong_session(self):
        token = self.discover()['ticket']
        with patch.object(setup.onvif_media, 'profiles') as read:
            with patch.object(setup, 'TTL', -1):
                old = self.discover()['ticket']
            self.assertEqual(self.post('/api/cameras/profiles', {'device': old})[1]['code'], 'expired')
            self.browser = {'user': 'admin'}
            self.assertEqual(self.post('/api/cameras/profiles', {'device': token})[1]['code'], 'expired')
            read.assert_not_called()

    def test_rediscovery_compares_the_device_not_the_ticket(self):
        def discover(**changes):
            item = dict(CAM, **changes)
            with patch.object(setup.discovery, 'discover', return_value=[item]):
                return setup.devices(self.browser)['devices'][0]
        first = discover(reference='urn:uuid:first-camera')
        second = discover(reference='urn:uuid:first-camera')
        self.assertNotEqual(first['ticket'], second['ticket'])
        self.assertEqual(first['device_ref'], second['device_ref'])
        self.assertNotIn('first-camera', json.dumps(first))
        self.assertNotIn(CAM['endpoint'], json.dumps(first))
        for changed in [discover(reference='urn:uuid:other-camera'), discover(),
                        discover(reference='urn:uuid:first-camera', endpoint=CAM['endpoint'] + '/other')]:
            self.assertNotEqual(first['device_ref'], changed['device_ref'])

    def test_expired_verify_add_rejects_before_write_and_compares_private_paths(self):
        device = self.discover()
        rows = onvif_samples()
        rows[0].update(width=1920, height=1080, name='Main')
        def read(items):
            with patch.object(setup.onvif_media, 'profiles', return_value=items):
                status, result = self.post('/api/cameras/profiles', dict(LOGIN, device=device['ticket']))
            self.assertEqual(status, 200)
            self.assertNotIn('private', json.dumps(result))
            return result['ticket'], [s['profile_ref'] for s in result['profiles']]
        with patch.object(setup, 'TTL', -1):
            old, before = read(rows)
        with patch.object(C, 'stream_info') as verify:
            for expired in [old, before[0]]:
                status, result = self.post('/api/cameras', dict(LOGIN, ticket=expired, name='Gate', main=1, sub=0))
                self.assertEqual((status, result['code']), (400, 'expired'))
            verify.assert_not_called()
        self.assertEqual(C.db().execute('SELECT count(*) FROM cameras').fetchone()[0], 0)
        new, after = read(rows[::-1])
        self.assertNotEqual(old, new)
        self.assertNotEqual(before[0], before[1])
        self.assertEqual(before[::-1], after)
        rows[0]['url'] += '-changed'
        _, changed = read(rows)
        self.assertNotEqual(before[0], changed[0])
        self.assertEqual(before[1], changed[1])

    def test_onvif_missing_dimensions(self):
        device = self.discover()
        rows = onvif_samples()
        rows[0]['width'] = 0
        with patch.object(setup.onvif_media, 'profiles', return_value=rows), \
                patch.object(C, 'stream_info', return_value=self.info) as probe:
            _, result = self.post('/api/cameras/profiles', dict(LOGIN, device=device['ticket']))
        self.assertEqual(probe.call_count, 1)
        self.assertEqual([s['measured'] for s in result['profiles']], [False, True])

    def test_aqara_channels_and_selection(self):
        with patch.object(C, 'stream_info', side_effect=aqara_info) as probe:
            _, result = self.post('/api/cameras/profiles', AQARA)
            self.assertEqual([x.args[0].split('@')[-1] for x in probe.call_args_list],
                             ['10.23.14.95:8554/ch%d' % i for i in range(1, 5)])
            self.assertEqual([s['height'] for s in result['profiles']], [1520,1080,720,360])
            body = dict(LOGIN, name='Patio', ticket=result['ticket'], main=0, sub=3, audio=False)
            for index in [-1, True, 0, 4]:
                self.assertEqual(self.post('/api/cameras', dict(body, sub=index))[1]['code'], 'invalid_selection')
            self.assertEqual(self.post('/api/cameras', body)[0], 200)
        cam = C.db().execute('SELECT * FROM cameras').fetchone()
        self.assertEqual(cam['height'], 1520)
        self.assertFalse(cam['audio'])
        self.assertEqual([url[-3:] for url in C.cam_urls(cam)], ['ch1', 'ch4'])

    def test_aqara_partial_and_rejected(self):
        with patch.object(C, 'stream_info', side_effect=RuntimeError('401 Unauthorized')) as read:
            self.assertEqual(self.post('/api/cameras/profiles', AQARA)[1]['code'], 'credentials')
            self.assertEqual(read.call_count, 1)
        with patch.object(C, 'stream_info', side_effect=[self.info]+[RuntimeError('unavailable')]*3):
            _, result = self.post('/api/cameras/profiles', AQARA)
        self.assertEqual((result['missed'], len(result['profiles'])), (3, 1))

    def test_replace_keeps_identity_and_recording_history(self):
        with patch.object(C, 'stream_info', return_value=self.info):
            self.post('/api/cameras', dict(self.form, audio=False))
        db = C.db()
        db.execute("UPDATE cameras SET sensitivity=82,zones='[[1,2,3,4]]',recording=0")
        db.execute("INSERT INTO events(cam,start_ms,end_ms) VALUES('patio',1,3)")
        db.execute("INSERT INTO segments(cam,start_ms,dur_ms) VALUES('patio',1,2)")
        def camera():
            return dict(db.execute('SELECT * FROM cameras').fetchone())
        original = camera()
        with patch.object(C, 'stream_info', side_effect=aqara_info):
            _, result = self.post('/api/cameras/profiles', AQARA)
        body = dict(LOGIN, ticket=result['ticket'], main=1, sub=2, name='Jardín', audio=True)
        path = '/api/cameras/patio/streams'
        with patch.object(C, 'stream_info', side_effect=[self.info, RuntimeError('sub unavailable')]):
            self.assertEqual(self.post(path, body)[1]['stream'], 'sub')
            self.assertEqual(camera(), original)
        with patch.object(C, 'stream_info', side_effect=aqara_info):
            self.assertEqual(self.post(path, body)[1]['id'], 'patio')
        updated = camera()
        for key in ('audio', 'sensitivity', 'recording', 'zones', 'added_ms', 'sort', 'id'):
            self.assertEqual(updated[key], original[key])
        self.assertEqual(updated['height'], 1080)
        self.assertTrue(C.setting('reconnect_patio'))
        for table in ('events', 'segments'):
            self.assertEqual(db.execute('SELECT cam FROM ' + table).fetchone()[0], 'patio')
