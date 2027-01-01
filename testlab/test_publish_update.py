"""The dashboard upgrade may ship between first-install releases."""
from hashlib import sha256
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tools import build_github_release as builder, publish_release as gate
from tools.downloads import INSTALLER_VERSION


class RecorderUpdate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        root = Path(tmp.name)
        key = root / 'test.key'
        subprocess.run(['openssl', 'genrsa', '-out', str(key), '3072'], capture_output=True, check=True)
        version, cls.pin = builder.build(key, root / 'signed')
        cls.files = {name: (root / 'signed' / name).read_bytes() for name in gate.asset_names(version)}

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.assets = Path(work.name) / 'release'
        self.assets.mkdir()
        self.notes = self.assets.parent / 'notes.md'
        self.notes.write_text('Live view startup.\n', encoding='utf-8')
        for name, payload in self.files.items():
            (self.assets / name).write_bytes(payload)
        self.app, self.sig, self.pem = gate.asset_names(gate.release.VERSION)
        self.enterContext(patch.object(gate, 'PIN', self.pin))
        self.history = self.enterContext(patch.object(gate, 'check_history'))
        self.publish = self.enterContext(patch.object(gate, '_publish'))

    def test_review_is_offline_and_full_kit_is_still_required_by_default(self):
        self.assertEqual(self.pem, f'VeoVeo-App-{gate.release.VERSION}.pub.pem')
        gate.review_update(self.assets, self.notes)
        self.history.assert_called_once_with('HEAD')
        with self.assertRaises(gate.Blocked):
            gate.review(self.assets, self.notes)
        self.publish.assert_not_called()

    def test_review_covers_only_checked_update_and_retains_installer_url(self):
        def upload(stage, names, *, recorder_only):
            self.assertTrue(recorder_only)
            self.assertEqual({n: (stage / n).read_bytes() for n in names}, self.files)
            page = (stage / gate.NOTES).read_text(encoding='utf-8')
            self.assertIn(f'/releases/tag/v{INSTALLER_VERSION}-downloads)', page)
            self.assertIn('Settings → Updates', page)
            self.assertIn('Live view startup.', page)
        self.publish.side_effect = upload
        gate.review_update(self.assets, self.notes, publish=True)
        self.publish.assert_called_once()

    def test_wrong_source_extra_asset_bad_signature_or_unknown_key_cannot_publish(self):
        with patch.object(builder, '_package', return_value=b'different'):
            with self.assertRaises(gate.Blocked):
                gate.review_update(self.assets, self.notes, publish=True)
        for name in ('extra.zip', self.pem, self.sig, self.app):
            path = self.assets / name
            data = self.files.get(name, b'X')
            path.write_bytes(bytes([data[0] ^ 1]) + data[1:])
            with self.subTest(name=name), self.assertRaises((gate.Blocked, subprocess.CalledProcessError)):
                gate.review_update(self.assets, self.notes, publish=True)
            if name in self.files:
                path.write_bytes(data)
            else:
                path.unlink()
        self.publish.assert_not_called()

    def test_published_files_checked_against_tag_and_trusted_key(self):
        def download(url, limit):
            name = url.rsplit('/', 1)[1]
            self.assertEqual(url, f'https://github.com/{gate.REPO}/releases/download/v{gate.release.VERSION}/{name}')
            self.assertLessEqual(len(self.files[name]), limit)
            return self.files[name]
        with patch.object(gate.release_feed, '_fetch', side_effect=download):
            gate.verify_published_update()
            with patch.object(gate, 'PIN', sha256(b'wrong').hexdigest()), self.assertRaises(gate.release_feed.FeedError):
                gate.verify_published_update()
            with patch.object(builder, '_package', return_value=b'bad'), self.assertRaises(gate.release_feed.FeedError):
                gate.verify_published_update()
