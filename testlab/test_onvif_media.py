"""ONVIF camera responses simulated in memory; no network or camera needed."""
from base64 import b64decode
from hashlib import sha1, sha256
import unittest
from unittest.mock import patch
from urllib.request import parse_http_list, parse_keqv_list
from xml.etree import ElementTree as ET

from nvr import onvif_media as client

HOST = '10.23.8.7'
DEVICE = 'http://' + HOST + ':5000/onvif/device_service'
MEDIA = 'http://' + HOST + ':5000/onvif/media_service'
STREAM = 'rtsp://' + HOST + ':8554/ch'


def soap(body, status=200):
    return status, '', (
        f'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
        f'xmlns:tt="{client.SCHEMA}" xmlns:m="{client.MEDIA}" xmlns:t="{client.DEVICE}">'
        f'<s:Body>{body}</s:Body></s:Envelope>'
    ).encode()


def caps(url=MEDIA):
    return soap('<t:GetCapabilitiesResponse><t:Capabilities><tt:Media><tt:XAddr>' + url +
                '</tt:XAddr></tt:Media></t:Capabilities></t:GetCapabilitiesResponse>')


def profiles(sizes):
    rows = []
    for i, (w, h) in enumerate(sizes, 1):
        rows.append(f'''<m:Profiles token="prof-{i}"><tt:Name>Channel {i}</tt:Name>
          <tt:VideoEncoderConfiguration><tt:Encoding>H264</tt:Encoding>
          <tt:Resolution><tt:Width>{w}</tt:Width><tt:Height>{h}</tt:Height></tt:Resolution>
          <tt:RateControl><tt:FrameRateLimit>25</tt:FrameRateLimit></tt:RateControl>
          </tt:VideoEncoderConfiguration>
          <tt:AudioEncoderConfiguration><tt:Encoding>AAC</tt:Encoding></tt:AudioEncoderConfiguration>
          </m:Profiles>''')
    return soap('<m:GetProfilesResponse>' + ''.join(rows) + '</m:GetProfilesResponse>')


def uri(source):
    return soap(f'<m:GetStreamUriResponse><m:MediaUri><tt:Uri>{source}</tt:Uri>'
                '</m:MediaUri></m:GetStreamUriResponse>')


class OnvifMedia(unittest.TestCase):
    def setUp(self):
        # Ensure an unexpected request cannot open a socket.
        guard = patch('socket.create_connection', side_effect=AssertionError('Unexpected network call'))
        guard.start()
        self.addCleanup(guard.stop)

    def expect_error(self, code, function, *args):
        with self.assertRaises(client.MediaError) as caught:
            function(*args)
        self.assertEqual(caught.exception.code, code)
        self.assertEqual(str(caught.exception), code)

    def test_private_ipv4_endpoint(self):
        self.assertEqual(client.validate_endpoint('http://' + HOST + ':5000'), DEVICE)
        self.assertEqual(client.validate_endpoint('https://192.168.1.10/camera'), 'https://192.168.1.10/camera')
        for endpoint in ['rtsp://10.0.0.1/camera', 'http://192.168.2.3:0/', 'http://127.0.0.1/',
                         'http://169.254.1.2/', 'https://example.com/', 'http://172.32.0.1',
                         'http://[::1]/', 'http://user:pw@192.168.1.10/', 'http://192.168.1.10:65536',
                         'http://192.168.1.10/?query', 'http://192.168.1.10/%0a', 'http://10.2.0.1/#a',
                         'http://10.1.1.2/\n', 'http://10.1.1.1//second', 'http://10.1.1.1\\login', None]:
            self.expect_error('invalid_url', client.validate_endpoint, endpoint)

    def test_four_streams_and_username_token(self):
        sizes = [(2688, 1520), (1920, 1080), (1280, 720), (640, 360)]
        fault = soap('<s:Fault><s:Code><s:Value>ter:NotAuthorized</s:Value></s:Code></s:Fault>', 400)
        replies = [caps(), fault, profiles(sizes)] + [uri(STREAM + str(i)) for i in range(1, 5)]
        password = 'camera-password-test'
        with patch.object(client, '_post', side_effect=replies) as post:
            result = client.profiles(DEVICE, 'user & name', password)
        self.assertEqual([(r['width'],r['height']) for r in result], sizes)
        for i, row in enumerate(result, 1):
            self.assertEqual(row['url'], STREAM + str(i))
            self.assertEqual(row['name'], f'Channel {i}')
            self.assertEqual((row['video_codec'], row['audio_codec'], row['fps']), ('h264','aac',25))
        nonces = set()
        for i, call in enumerate(post.call_args_list):
            addr, headers, body, _ = call.args
            self.assertEqual(addr.geturl(), MEDIA if i else DEVICE)
            self.assertNotIn('Authorization', headers)
            env = ET.fromstring(body)
            if i < 2:
                self.assertIsNone(env.find('.//{*}UsernameToken'))
                continue
            nonce = b64decode(env.findtext('.//{*}Nonce'))
            self.assertNotIn(nonce, nonces)
            nonces.add(nonce)
            created = env.findtext('.//{*}Created')
            self.assertEqual(env.findtext('.//{*}Username'), 'user & name')
            self.assertNotIn(password.encode(), body)
            self.assertEqual(b64decode(env.findtext('.//{*}Password')),
                             sha1(nonce + created.encode() + password.encode()).digest())
            if i > 2:
                self.assertEqual(env.findtext('.//{*}ProfileToken'), 'prof-' + str(i-2))
                self.assertEqual(env.findtext('.//{*}Protocol'), 'RTSP')
                self.assertEqual(env.findtext('.//{*}Stream'), 'RTP-Unicast')

    def test_http_digest(self):
        challenge = 'Digest realm="test", nonce="abc", opaque="testopaque", qop="auth,auth-int", algorithm=SHA-256'
        replies = [(401,challenge,b''),caps(),profiles([(640,360)]),uri(STREAM + '4')]
        with patch.object(client, '_post', side_effect=replies) as post:
            client.profiles(DEVICE, 'user', 'pw')
        for i, call in enumerate(post.call_args_list[1:],1):
            addr, headers, body, _ = call.args
            self.assertNotIn(b'UsernameToken',body)
            fields = parse_keqv_list(parse_http_list(headers['Authorization'].decode()[7:]))
            self.assertEqual(fields['nc'],f'{i:08x}')
            self.assertEqual(fields['qop'],'auth')
            self.assertEqual(fields['uri'],addr.path)
            ha1 = sha256(b'user:test:pw').hexdigest()
            ha2 = sha256(('POST:' + addr.path).encode()).hexdigest()
            target = f'{ha1}:abc:{fields["nc"]}:{fields["cnonce"]}:auth:{ha2}'
            self.assertEqual(fields['response'],sha256(target.encode()).hexdigest())

    def test_stop_after_rejected_credentials(self):
        for challenge in ['', 'Digest realm="Camera", nonce="a"']:
            with patch.object(client, '_post', return_value=(401,challenge,b'')) as post:
                self.expect_error('credentials', client.profiles, DEVICE,'user','pw')
                self.assertEqual(post.call_count,2)
        with patch.object(client, '_post', return_value=(401,'',b'')) as post:
            self.expect_error('credentials', client.profiles, DEVICE,'','')
            self.assertEqual(post.call_count,1)

    def test_unsupported_and_untrusted_responses(self):
        for response in [b'<!DOCTYPE root [<!ENTITY a "test">]><root>&a;</root>',
                         b'<n>' * 50 + b'</n>' * 50]:
            self.expect_error('unsupported', client._parse,200,response,'GetProfiles')
        self.expect_error('unavailable', client._parse, 200,b'not XML','GetProfiles')
        with patch.object(client, '_post', side_effect=[caps('http://10.23.8.2/service')]) as post:
            self.expect_error('invalid_url', client.profiles, DEVICE,'user','pw')
            self.assertEqual(post.call_count,1)
        with patch.object(client, '_post', side_effect=[caps(MEDIA)]):
            self.expect_error('invalid_url', client.profiles, DEVICE.replace('http:', 'https:'),'','')
        with patch.object(client, '_post', side_effect=[caps(),profiles([(640,360)]),
                                                      uri('rtsp://10.1.1.2/ch1?unexpected=private')]):
            self.expect_error('invalid_url', client.profiles, DEVICE,'','')

    def test_media2_when_legacy_not_offered(self):
        replies = [
            soap('<t:GetCapabilitiesResponse><t:Capabilities/></t:GetCapabilitiesResponse>'),
            soap(f'<t:GetServicesResponse><t:Service><t:Namespace>{client.MEDIA2}</t:Namespace>'
                 '<t:XAddr>/onvif/media2</t:XAddr></t:Service></t:GetServicesResponse>'),
            soap(f'''<m:GetProfilesResponse xmlns:m="{client.MEDIA2}"><m:Profiles token="A&amp;B">
                <m:Name>Video</m:Name><m:Configurations><m:VideoEncoder>
                <tt:Encoding>H265</tt:Encoding><tt:Resolution><tt:Width>1920</tt:Width>
                <tt:Height>1080</tt:Height></tt:Resolution><tt:RateControl>
                <tt:FrameRateLimit>29.97</tt:FrameRateLimit></tt:RateControl>
                </m:VideoEncoder></m:Configurations></m:Profiles></m:GetProfilesResponse>'''),
            soap(f'<m:GetStreamUriResponse xmlns:m="{client.MEDIA2}"><m:Uri>rtsp://ignored:private@{HOST}/stream'
                 '?source=1&amp;channel=1</m:Uri></m:GetStreamUriResponse>'),
        ]
        with patch.object(client,'_post',side_effect=replies) as post:
            result = client.profiles(DEVICE,'','')
        self.assertEqual(result,[{'name':'Video','url':f'rtsp://{HOST}/stream?source=1&channel=1',
                                  'width':1920,'height':1080,'video_codec':'hevc','fps':29.97,'audio_codec':''}])
        self.assertEqual(post.call_args.args[0].path,'/onvif/media2')
        self.assertIn(b'<m:Type>All</m:Type>', post.call_args_list[2].args[2])
        self.assertIn(b'A&amp;B', post.call_args.args[2])
        self.assertNotIn(b'StreamSetup', post.call_args.args[2])

    def test_profile_count_and_duplicates(self):
        replies = [caps(),profiles([(800,600)] * 30)] + [uri(STREAM+'1')] * client.MAX_PROFILES
        with patch.object(client,'_post',side_effect=replies) as post:
            rows = client.profiles(DEVICE,'','')
        self.assertEqual(len(rows),1)
        self.assertEqual(post.call_count,2+client.MAX_PROFILES)

    def test_missing_metadata_deferred_to_onboarding(self):
        partial = soap('''<m:GetProfilesResponse>
          <m:Profiles token="audio"><tt:AudioEncoderConfiguration/></m:Profiles>
          <m:Profiles token="p1"><tt:Name>rtsp://hidden?token=private</tt:Name></m:Profiles>
          <m:Profiles token="p2"><tt:Name>Main</tt:Name><tt:VideoEncoderConfiguration>
            <tt:Resolution><tt:Width>1280</tt:Width><tt:Height>720</tt:Height></tt:Resolution>
            <tt:RateControl><tt:FrameRateLimit>NaN</tt:FrameRateLimit></tt:RateControl>
          </tt:VideoEncoderConfiguration></m:Profiles></m:GetProfilesResponse>''')
        with patch.object(client, '_post', side_effect=[caps(), partial, uri(STREAM+'4'), uri(STREAM+'3')]):
            rows = client.profiles(DEVICE, '', '')
        self.assertEqual([r['width'] for r in rows], [1280, 0])
        self.assertEqual([r['fps'] for r in rows], [0, 0])
        self.assertEqual(rows[-1]['url'], STREAM+'4')
        self.assertNotIn('private', str(rows))

    def test_transport_limits(self):
        from urllib.parse import urlsplit
        deadline = client.time.monotonic() + 2
        with patch.object(client.http.client,'HTTPConnection') as ctor:
            response = ctor.return_value.getresponse.return_value.__enter__.return_value
            response.status = 302
            self.expect_error('invalid_url',client._post,urlsplit(DEVICE),{},b'',deadline)
            response.status = 200
            response.read1.return_value = b'x'*65536
            self.expect_error('unsupported',client._post,urlsplit(DEVICE),{},b'',deadline)
            self.expect_error('timeout',client._post,urlsplit(DEVICE),{},b'',0)
            ctor.return_value.request.side_effect = TimeoutError
            self.expect_error('timeout',client._post,urlsplit(DEVICE),{},b'',deadline)


if __name__ == '__main__':
    unittest.main()
