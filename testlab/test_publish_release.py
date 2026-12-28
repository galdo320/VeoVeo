"""Offline tests for the final release boundary. No real Git or GitHub operations."""
from contextlib import redirect_stderr
from hashlib import sha256
from io import StringIO
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import call, patch

from tools import publish_release as release


class ReleaseGate(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.assets = root / 'assets'
        self.assets.mkdir()
        self.notes = root / 'release-notes.md'
        self.notes.write_bytes(b'Release notes')
        self.names, self.app, self.spk, self.pem = release.inventory()
        for name in self.names:
            (self.assets / name).write_bytes(b'Z' * 384 if name.endswith('.sig') else name.encode())
        self.update_checksums()
        self.history = self.replace('check_history')
        self.scan = self.replace('check_assets')
        self.execute = self.replace('_run')
        self.execute.side_effect = self.simulate
        self.runtime = next(name for name in self.names if 'GemmaRuntime-' in name and name.endswith('.gz'))
        self.replace('GEMMA_RUNTIME', ('',len(self.runtime),sha256(self.runtime.encode()).hexdigest()))
        self.replace('WRITER_PINS', {
            arch: (len(name), sha256(name.encode()).hexdigest(), 0, '')
            for arch in release.WRITER_PINS for name in [release.writer_name(arch)]})
        self.verify_writer = self.replace('verify_writer')
        self.replace('PIN', sha256(self.pem.encode()).hexdigest())
        self.head = self.target = b'c' * 40
        self.oid = self.remote = b'd' * 40
        self.status = b''
        self.run_result = b'success'
        self.privacy_result = b'success'
        self.verifications = []
        self.github = []

    def replace(self, name, *args):
        mock = patch.object(release, name, *args)
        self.addCleanup(mock.stop)
        return mock.start()

    def update_checksums(self):
        def line(name):
            digest = sha256((self.assets / name).read_bytes()).hexdigest()
            return f'{digest}  {name}\n'.encode()
        (self.assets / (self.spk + '.sha256')).write_bytes(line(self.spk))
        (self.assets / release.SUMS).write_bytes(b''.join(line(n) for n in sorted(self.names)
                                                         if n != release.SUMS))

    def simulate(self, *cmd, cwd=None):
        if cmd[0] == 'openssl':
            name = cmd[-1]
            self.assertEqual(cmd[1:-1], ('dgst', '-sha256', '-verify', self.pem, '-signature', name + '.sig'))
            self.verifications.append(name)
            return b''
        if cmd[0] == 'git':
            if 'status' in cmd:
                return self.status
            return {'HEAD': self.head, 'refs/tags/v' + release.release.VERSION: self.oid,
                    self.oid.decode() + '^{commit}': self.target}[cmd[-1]]
        self.assertEqual(cmd[0], 'gh')
        self.github.append(cmd)
        if cmd[1] == 'api':
            if 'workflows/verify.yml/runs?' in cmd[2]:
                self.assertIn('head_sha=' + self.head.decode(), cmd[2])
                return (b'{"workflow_runs":[{"id":42,"head_sha":"' + self.head +
                        b'","conclusion":"' + self.run_result + b'"}]}')
            if '/runs/42/jobs?' in cmd[2]:
                return b'{"jobs":[{"name":"privacy","conclusion":"' + self.privacy_result + b'"}]}'
            return self.remote
        self.assertEqual(cmd[1:6], ('release', 'create', 'v' + release.release.VERSION, '-R', 'galdo320/VeoVeo'))
        for arg in ('--verify-tag', '--prerelease', '--latest=false'):
            self.assertIn(arg, cmd)
        notes, *uploads = cmd[cmd.index('--notes-file') + 1:]
        pairs = [arg.split('#') for arg in uploads]
        self.assertTrue(all(len(pair) == 2 for pair in pairs))
        names = (notes, *(name for name, _ in pairs))
        self.assertEqual(names, (release.NOTES, *self.names))
        labels = dict(pairs)
        prefix = f'VeoVeo {release.release.VERSION} - '
        self.assertEqual(labels[self.spk], prefix + 'Synology.spk')
        self.assertEqual(labels[self.app], prefix + 'Recorder update.zip')
        self.assertEqual(labels[f'VeoVeo-{release.release.VERSION}-macOS-universal.zip'], prefix + 'macOS.zip')
        self.assertEqual(labels[f'VeoVeo-Windows-{release.release.VERSION}.zip'], prefix + 'Windows (Docker).zip')
        self.assertEqual(len(set(labels.values())), len(self.names))
        for name, label in pairs:
            self.assertTrue(label.startswith(prefix) and label.endswith(Path(name).suffix))
        self.assertEqual([cwd / name for name in names], self.scan.call_args.args[0])
        page = (cwd / release.NOTES).read_text()
        self.assertIn('\nRelease notes\n', page)
        self.assertIn(f'/releases/tag/v{release.release.VERSION}-downloads)', page)
        self.assertIn('Release notes and update files', cmd[cmd.index('--title') + 1])
        self.assertEqual(page.count('<details>'), 2)
        self.assertNotIn('/releases/download/', page.split('<details>')[0])
        self.assertEqual(page.count('/releases/download/'), 3)
        self.assertIn(f'/{self.spk})', page)
        self.assertIn('macOS-universal.zip)', page)
        self.assertIn(f'VeoVeo-Windows-{release.release.VERSION}.zip)', page)
        self.assertEqual(page, release.format_notes(page, release.release.VERSION, self.spk))
        self.assertEqual((cwd / self.app).read_bytes(), self.app.encode())
        return b''

    def test_download_table_cannot_accept_a_different_asset(self):
        with self.assertRaises(ValueError):
            release.format_notes('Test', release.release.VERSION, self.app)

    def test_download_labels_reject_wrong_versions_and_unrecognized_names(self):
        version = release.release.VERSION
        for name, other in [(self.spk, version + '0'), (self.app, '0.9'), ('../' + self.app, version),
                            (self.app + '#extra', version), ('unknown.zip', version), (self.app, 'v' + version)]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                release.asset_label(name, other)

    def test_offline_is_default_and_covers_notes_and_all_assets(self):
        release.review(self.assets, self.notes)
        self.assertEqual(self.notes.read_bytes(), b'Release notes')
        self.history.assert_called_once_with('HEAD')
        self.assertEqual(self.github, [])
        self.assertEqual(len(self.names), 25)
        self.assertEqual(self.verify_writer.call_count, 2)
        for kind in ('universal', 'media-sources'):
            self.assertIn(f'VeoVeo-{release.release.VERSION}-macOS-{kind}.zip', self.names)
        self.assertEqual(self.verifications, [self.app, self.spk])
        scanned = self.scan.call_args.args[0]
        self.assertEqual([p.name for p in scanned], [release.NOTES, *self.names])
        self.assertTrue(all(not p.exists() for p in scanned))

    def test_matching_annotated_tag_and_only_reviewed_bytes_published(self):
        def modify_original(paths):
            self.notes.write_bytes(b'Changed')
            (self.assets / self.app).unlink()
        self.scan.side_effect = modify_original
        release.review(self.assets, self.notes, publish=True)
        self.assertEqual(self.history.call_args_list, [call('HEAD'), call(self.oid.decode())])
        self.assertEqual([cmd[1] for cmd in self.github], ['api', 'api', 'api', 'release'])

    def test_publication_requires_successful_actions_and_privacy_job(self):
        for self.run_result, self.privacy_result in ((b'failure', b'success'), (b'success', b'skipped')):
            with self.assertRaises(release.Blocked):
                release.review(self.assets, self.notes, publish=True)
        self.assertFalse(any(cmd[1] == 'release' for cmd in self.github))

    def test_mismatched_optional_runner_even_with_consistent_checksums(self):
        (self.assets/self.runtime).write_bytes(b'X'*len(self.runtime))
        self.update_checksums()
        with self.assertRaisesRegex(release.Blocked,'Gemma'):
            release.review(self.assets,self.notes)

    def test_mismatched_camera_writer_even_with_consistent_checksums(self):
        for arch in release.WRITER_PINS:
            name = release.writer_name(arch)
            (self.assets/name).write_bytes(b'X'*len(name))
            self.update_checksums()
            with self.assertRaisesRegex(release.Blocked,'writer'):
                release.review(self.assets, self.notes)
            (self.assets/name).write_bytes(name.encode())
        self.update_checksums()
        self.verify_writer.side_effect = ValueError()
        with self.assertRaisesRegex(release.Blocked,'writer'):
            release.review(self.assets, self.notes)

    def test_extra_missing_and_linked_inputs(self):
        extra = self.assets / '.extra'
        extra.touch()
        with self.assertRaises(release.Blocked):
            release.review(self.assets, self.notes, publish=True)
        extra.unlink()
        app = self.assets / self.app
        app.unlink()
        with self.assertRaises(release.Blocked):
            release.review(self.assets, self.notes, publish=True)
        try:
            app.symlink_to(self.notes)
        except OSError:
            self.skipTest('Symlinks unavailable')
        with self.assertRaises(release.Blocked):
            release.review(self.assets, self.notes, publish=True)
        app.unlink()
        app.write_bytes(self.app.encode())
        self.notes.unlink()
        self.notes.symlink_to(app)
        with self.assertRaises(release.Blocked):
            release.review(self.assets, self.notes, publish=True)
        self.execute.assert_not_called()

    def test_checksum_list_sidecar_and_public_key_must_all_match(self):
        sums = self.assets / release.SUMS
        sums.write_bytes(sums.read_bytes() + b'\n')
        with self.assertRaisesRegex(release.Blocked, 'checksums'):
            release.review(self.assets, self.notes, publish=True)
        self.update_checksums()
        sidecar = self.assets / (self.spk + '.sha256')
        original = sidecar.read_bytes()
        sidecar.write_bytes(original + b'\n')
        sums.write_bytes(sums.read_bytes().replace(sha256(original).hexdigest().encode(),
                                                   sha256(sidecar.read_bytes()).hexdigest().encode()))
        with self.assertRaisesRegex(release.Blocked, 'checksums'):
            release.review(self.assets, self.notes, publish=True)
        (self.assets / self.pem).write_bytes(b'different')
        self.update_checksums()
        with self.assertRaisesRegex(release.Blocked, 'signing key'):
            release.review(self.assets, self.notes, publish=True)
        self.execute.assert_not_called()

    def test_signature_history_and_asset_failures_block_all_remote_calls(self):
        self.execute.side_effect = subprocess.CalledProcessError(1, ['openssl'])
        with self.assertRaises(subprocess.CalledProcessError):
            release.review(self.assets, self.notes, publish=True)
        self.execute.side_effect = self.simulate
        self.history.side_effect = ValueError
        with self.assertRaises(ValueError):
            release.review(self.assets, self.notes, publish=True)
        self.history.side_effect = None
        self.scan.side_effect = ValueError
        with self.assertRaises(ValueError):
            release.review(self.assets, self.notes, publish=True)
        self.assertEqual(self.github, [])

    def test_dirty_checkout_and_local_or_remote_tag_mismatch(self):
        self.status = b'dirty'
        with self.assertRaises(release.Blocked):
            release.review(self.assets, self.notes, publish=True)
        self.status = b''
        self.target = b'e' * 40
        with self.assertRaises(release.Blocked):
            release.review(self.assets, self.notes, publish=True)
        self.assertEqual(self.github, [])
        self.target = self.head
        self.remote = self.head  # same commit, different tag object
        with self.assertRaises(release.Blocked):
            release.review(self.assets, self.notes, publish=True)
        self.assertEqual([cmd[1] for cmd in self.github], ['api'])

    def test_cli_redacts_arguments_and_errors_and_forbids_abbreviated_publish(self):
        errors = StringIO()
        args = ['--assets', str(self.assets), '--notes', str(self.notes)]
        with redirect_stderr(errors):
            self.assertEqual(release.main(args + ['--pub']), 1)
            self.assertEqual(release.main(args + ['private-test-input']), 1)
            self.scan.side_effect = ValueError('private-test-input')
            self.assertEqual(release.main(args), 1)
        self.assertNotIn('private-test-input', errors.getvalue())
        self.assertNotIn(str(self.notes), errors.getvalue())
        self.assertEqual(self.github, [])
