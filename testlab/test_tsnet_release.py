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
        history = patch.object(release, 'check_history')
        self.check_history = history.start()
        self.addCleanup(history.stop)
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
        release.BUNDLE.write_bytes(b'{"proof":"test"}')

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
        release.BUNDLE.write_bytes(b'{"proof":"another signature"}')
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

    def test_privacy_check_runs_before_artifact_upload_and_signing(self):
        release.MANIFEST.unlink()
        with patch.object(release, 'check_assets', side_effect=ValueError) as scan:
            with self.assertRaises(ValueError):
                release.manifest(self.version)
        scan.assert_called_once_with((self.binary, self.notices))
        self.assertFalse(release.MANIFEST.exists())

    def test_candidate_must_contain_exactly_two_regular_files(self):
        unexpected = release.CANDIDATE / '.extra'
        unexpected.write_bytes(b'extra')
        for step in (release.manifest, release.publish):
            with self.assertRaisesRegex(ValueError, 'Unexpected candidate'):
                step(self.version)
        unexpected.unlink()
        real = self.notices.rename('original.txt')
        try:
            self.notices.symlink_to(real.resolve())
        except OSError:
            self.skipTest('Symlinks unavailable')
        for step in (release.manifest, release.publish):
            with self.assertRaisesRegex(ValueError, 'Unexpected candidate'):
                step(self.version)
        self.assertIsNone(self.draft)

    def test_no_remote_calls_if_final_privacy_check_fails(self):
        def stop(paths):
            inspected = {p.name: p.read_bytes() for p in paths}
            self.assertEqual(set(inspected), {self.binary.name, self.license, 'manifest.json',
                                              'bundle.json', release.FEED})
            self.assertEqual(inspected[self.binary.name], self.binary.read_bytes())
            self.assertEqual(inspected[self.license], self.notices.read_bytes())
            channel = json.loads(inspected[release.FEED])
            for key in ('manifest', 'bundle'):
                self.assertEqual(base64.b64decode(channel[key]), inspected[key + '.json'])
            raise ValueError('Rejected in test')

        with patch.object(release, 'check_assets', stop), patch.object(release, 'gh') as gh:
            with self.assertRaisesRegex(ValueError, 'Rejected in test'):
                release.publish(self.version)
            gh.assert_not_called()

    def test_source_history_gate_also_applies_to_direct_publish(self):
        self.check_history.side_effect = ValueError('Rejected in test')
        with patch.object(release, 'gh') as gh:
            with self.assertRaisesRegex(ValueError, 'Rejected in test'):
                release.publish(self.version)
            self.check_history.assert_called_once_with(os.environ['GITHUB_SHA'])
            gh.assert_not_called()

    def test_only_reviewed_copies_are_uploaded(self):
        expected = self.binary.read_bytes()

        def changed_after_check(*args):
            self.notices.write_bytes(b'changed')
            self.binary.write_bytes(b'changed')
            return self.github(*args)

        with patch.object(release, 'gh', changed_after_check):
            release.publish(self.version)
        self.assertEqual(self.remote[self.binary.name], expected)
        self.assertEqual(self.remote[self.license], b'license')

    def test_sensitive_content_blocks_generated_and_signed_files(self):
        synthetic = b'ghp_' + b'X' * 36
        clean = self.binary.read_bytes()
        self.binary.write_bytes(gzip.compress(gzip.decompress(clean) + b'\0' + synthetic + b'\0'))
        with self.assertRaises(ValueError):
            release.manifest(self.version)
        self.binary.write_bytes(clean)
        self.notices.write_bytes(synthetic)
        with self.assertRaises(ValueError):
            release.manifest(self.version)
        self.notices.write_bytes(b'license')
        release.BUNDLE.write_bytes(json.dumps({'proof': synthetic.decode()}).encode())
        with patch.object(release, 'gh') as gh:
            with self.assertRaises(ValueError):
                release.publish(self.version)
            gh.assert_not_called()

    def test_workflow_guards_both_upload_boundaries(self):
        root = Path(release.__file__).resolve().parents[1]
        workflow = (root / '.github/workflows/tsnet.yml').read_text()
        build, publish = workflow.split('\n  publish:\n')
        self.assertLess(build.index('fetch-depth: 0'), build.index('privacy_git.py history'))
        self.assertLess(build.index('privacy_git.py history'), build.index('tsnet_release.py manifest'))
        self.assertLess(build.index('tsnet_release.py manifest'), build.index('actions/upload-artifact@'))
        self.assertNotIn('path: candidate/\n', build)
        self.assertLess(publish.index('fetch-depth: 0'), publish.index('privacy_git.py history'))
        self.assertLess(publish.index('privacy_git.py history'), publish.index('tsnet_release.py manifest'))
        self.assertLess(publish.index('actions/download-artifact@'), publish.index('tsnet_release.py manifest'))
        self.assertLess(publish.index('tsnet_release.py manifest'), publish.index('privacy_guard.py assets manifest.json'))
        self.assertLess(publish.index('privacy_guard.py assets manifest.json'), publish.index('cosign sign-blob'))
        self.assertLess(publish.index('cosign sign-blob'), publish.index('tsnet_release.py publish'))
