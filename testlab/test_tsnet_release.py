"""Exercise component publication offline, including interrupted GitHub uploads."""
import base64
import gzip
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tools import tsnet_release as release


class ComponentFeed(unittest.TestCase):
    version = '1.108.0'

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(work.name)
        env = patch.dict(os.environ, GITHUB_OUTPUT='output', GITHUB_SHA='c' * 40)
        env.start()
        self.addCleanup(env.stop)
        client = patch.object(release, 'gh', self.github)
        client.start()
        self.addCleanup(client.stop)
        self.draft = None
        self.remote = {}
        self.uploads = []
        self.fail_upload = self.fail_download = None
        Path('remote').mkdir()
        Path('remote/go.mod').write_text('require tailscale.com v1.106.7\n')
        release.CANDIDATE.mkdir()
        self.binary, self.notices = release.files(self.version)
        self.binary.write_bytes(gzip.compress(b'\x7fELF\x02\x01' + bytes(12) + b'\x3e\0'))
        self.notices.write_bytes(b'license')
        self.license = release.notice_name(self.version)
        release.manifest(self.version)
        release.BUNDLE.write_bytes(b'test bundle')

    def github(self, *args):
        if args == ('api', 'repos/tailscale/tailscale/releases/latest'):
            return json.dumps(dict(tag_name='v' + self.version, draft=False, prerelease=False)).encode()
        if args[:2] == ('api', '--paginate'):
            if '--jq' in args:
                return b'' if self.draft is None else json.dumps([42, self.draft, True]).encode()
            self.assertIn('--slurp', args)
            self.assertIn('/releases/42/assets?', args[-1])
            rows = [dict(name=k, state='uploaded' if v else 'starter', size=len(v))
                    for k, v in self.remote.items()]
            return json.dumps([rows[:1], rows[1:]]).encode()
        self.assertEqual(args[0], 'release')
        self.assertEqual(args[2:5], (release.TAG, '-R', release.REPO))
        if args[1] == 'create':
            self.assertIsNone(self.draft)
            self.draft = False
        elif args[1] == 'edit':
            self.assertTrue(self.draft)
            self.assertIn('--draft=false', args)
            self.draft = False
        elif args[1] == 'download':
            name = args[args.index('-p') + 1]
            if name == self.fail_download:
                raise subprocess.CalledProcessError(1, args)
            return self.remote[name]
        elif args[1] == 'upload':
            path = Path(args[-1])
            self.assertEqual('--clobber' in args, path.name in self.remote)
            self.remote.pop(path.name, None)
            if path.name == self.fail_upload:
                raise subprocess.CalledProcessError(1, args)
            self.remote[path.name] = path.read_bytes()
            self.uploads.append(path.name)
        else:
            self.fail(args)
        return b''

    def pending(self):
        Path('output').write_text('')
        release.check()
        return Path('output').read_text()

    def pointer(self, version):
        payload = json.dumps(dict(version=version)).encode()
        return json.dumps(dict(manifest=base64.b64encode(payload).decode())).encode()

    def test_first_publication_and_repeat(self):
        self.assertEqual(self.pending(), 'version=1.108.0\n')
        release.publish(self.version)
        self.assertEqual(self.pending(), '')
        release.BUNDLE.write_bytes(b'another signature')
        release.publish(self.version)
        self.assertEqual(self.uploads, [self.binary.name, self.license, release.FEED])

    def test_interrupted_clobber_regenerates_missing_pointer_only(self):
        self.draft = False
        self.remote[release.FEED] = self.pointer('1.106.7')
        self.fail_upload = release.FEED
        with self.assertRaises(subprocess.CalledProcessError):
            release.publish(self.version)
        self.assertNotIn(release.FEED, self.remote)
        self.assertTrue(self.pending())
        self.fail_upload = None
        release.publish(self.version)
        self.assertEqual(self.uploads, [self.binary.name, self.license, release.FEED])
        self.assertEqual(self.pending(), '')

    def test_interrupted_payload_preserves_old_pointer(self):
        self.draft = False
        old = self.remote[release.FEED] = self.pointer('1.106.7')
        self.fail_upload = self.license
        with self.assertRaises(subprocess.CalledProcessError):
            release.publish(self.version)
        self.assertEqual(self.remote[release.FEED], old)
        self.remote[self.license] = b''  # Empty GitHub starter asset
        self.fail_upload = None
        self.assertTrue(self.pending())
        release.publish(self.version)
        self.assertEqual(self.uploads, [self.binary.name, self.license, release.FEED])

    def test_interrupted_draft_and_empty_pointer(self):
        self.draft = True
        self.remote[release.FEED] = b''
        self.assertTrue(self.pending())
        release.publish(self.version)
        self.assertFalse(self.draft)
        self.assertEqual(self.pending(), '')

    def test_existing_feed_cannot_move_backwards(self):
        self.draft = False
        self.remote[release.FEED] = self.pointer('1.110.0')
        with self.assertRaises(ValueError):
            self.pending()
        with self.assertRaises(ValueError):
            release.publish(self.version)
        self.remote = {release.files('1.110.0')[0].name: b'newer'}
        with self.assertRaises(ValueError):
            self.pending()
        with self.assertRaises(ValueError):
            release.publish(self.version)
        self.assertEqual(self.uploads, [])

    def test_failed_download_is_not_a_missing_pointer(self):
        self.draft = False
        self.remote[release.FEED] = self.pointer('1.106.7')
        self.fail_download = release.FEED
        with self.assertRaises(subprocess.CalledProcessError):
            self.pending()
        with self.assertRaises(subprocess.CalledProcessError):
            release.publish(self.version)
        self.assertEqual(self.uploads, [])

    def test_mismatched_existing_binary_is_never_replaced(self):
        self.draft = False
        self.remote[self.binary.name] = b'original'
        with self.assertRaisesRegex(ValueError, 'Immutable'):
            release.publish(self.version)
        self.assertEqual(self.uploads, [])

    def test_recover_payload_only_if_digest_matches(self):
        release.publish(self.version)
        del self.remote[self.license]
        self.assertTrue(self.pending())
        self.notices.write_bytes(b'changed')
        release.manifest(self.version)
        with self.assertRaisesRegex(ValueError, 'digests'):
            release.publish(self.version)
        self.notices.write_bytes(b'license')
        release.manifest(self.version)
        release.publish(self.version)
        self.assertEqual(self.uploads, [self.binary.name, self.license, release.FEED, self.license])
