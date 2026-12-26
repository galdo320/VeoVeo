"""The Mac bundle has its own, stricter format. Reject look-alikes."""
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
import zipfile

from tools import privacy_guard as guard, privacy_mac as mac
from macos.Scripts.audit_bundle import distribution_mode


class MacAssets(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def build(self, names, kind='universal', mode=0o100644, comment=b''):
        item = self.root / f'VeoVeo-{mac.release.VERSION}-macOS-{kind}.zip'
        with zipfile.ZipFile(item, 'w') as z:
            z.comment = comment
            for name in names:
                info = zipfile.ZipInfo(name)
                info.create_system = 3
                info.external_attr = mode << 16
                z.writestr(info, b'test', compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)
        return item

    def test_private_build_remains_private_and_unsafe_permissions_are_rejected(self):
        source = self.root / 'sample'
        source.write_bytes(b'test')
        for original, public in [(0o600, 0o644), (0o640, 0o644), (0o700, 0o755), (0o755, 0o755)]:
            source.chmod(original)
            self.assertEqual(distribution_mode(source), 0o100000 | public)
            self.assertEqual(source.stat().st_mode, 0o100000 | original)
        for unsafe in [0o666, 0o777, 0o775, 0o641]:
            source.chmod(unsafe)
            with self.assertRaises(guard.Finding):
                distribution_mode(source)

    def test_special_reader_does_not_extend_other_zip_limits(self):
        with patch.object(mac, 'inspect_mac', wraps=mac.inspect_mac) as check:
            other = self.build(['ok.txt']).rename(self.root/'plain.zip')
            guard.check_assets([other])
            check.assert_not_called()
            with self.assertRaises(guard.Finding):
                guard.check_assets([self.build(['ok.txt'])])
            check.assert_called_once()

    def test_bundle_and_source_must_be_complete_and_verified(self):
        for item in (self.build([mac.PREFIX+'Resources/Service/nvr/api.py']),
                     self.build(['Media/downloads/'+mac.MEDIA[0]], 'media-sources')):
            with self.assertRaises(guard.Finding):
                guard.check_assets([item])

    def test_zip_headers_paths_and_hidden_bytes(self):
        # Exercise the container checks independently of the file inventory.
        with patch.object(mac, '_bundle', side_effect=list):
            guard.check_assets([self.build(['ordinary'])])
            for keys in (['../test'], ['/test'], ['bad\\file'], ['dir//file'], ['a/./b']):
                with self.assertRaises(guard.Finding):
                    guard.check_assets([self.build(keys)])
            for mode in (0o120777, 0o104644, 0o100755):
                with self.assertRaises(guard.Finding):
                    guard.check_assets([self.build(['ordinary'], mode=mode)])
            with self.assertRaises(guard.Finding):
                guard.check_assets([self.build(['ordinary'], comment=b'unexpected')])
            item = self.build(['ordinary'])
            for data in (b'hidden'+item.read_bytes(), item.read_bytes()+b'hidden'):
                item.write_bytes(data)
                with self.assertRaises(guard.Finding):
                    guard.check_assets([item])
