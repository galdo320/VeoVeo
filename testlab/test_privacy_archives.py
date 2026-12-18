"""Privacy gate fixtures are synthetic, including the nested container layout."""
import base64
import gzip
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import tarfile
import unittest
from unittest.mock import patch
import zipfile

from tools import privacy_archives as guard


def tar(*entries, owner=''):
    output = BytesIO()
    with tarfile.open(fileobj=output, mode='w') as archive:
        for name, payload in entries:
            item = tarfile.TarInfo(name)
            item.uname = owner
            item.size = len(payload)
            archive.addfile(item, BytesIO(payload))
    return output.getvalue()


def kit(name, data, comment=b''):
    output = BytesIO()
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.comment = comment
        archive.writestr(name, data)
    return output.getvalue()


class PrivacyArchives(unittest.TestCase):
    marker = b'local-only-marker'

    def contents(self, name, data):
        found = []
        guard.scan_archive(name, data, lambda key, value: found.append((key, value)))
        return found

    def blocked(self, name, data):
        with self.assertRaises(ValueError) as failure:
            self.contents(name, data)
        self.assertNotIn(self.marker.decode(), str(failure.exception))

    def test_spk_all_layers_even_if_later_replaced(self):
        first = 'a' * 64 + '/layer.tar'
        second = 'blobs/sha256/' + 'b' * 64
        member = 'app/web/main.js'
        images = tar((first, tar((member, self.marker))), (second, tar((member, b'new'))))
        spk = tar(('package.tgz', gzip.compress(tar(('image.tar.gz', gzip.compress(images))))))
        with TemporaryDirectory() as folder:
            file = Path(folder) / 'trial.spk'
            file.write_bytes(spk)
            seen = {}
            guard.scan_path(file, seen.__setitem__)
            prefix = 'trial.spk!package.tgz!image.tar.gz!'
            self.assertEqual(seen[prefix + first + '!' + member], self.marker)
            self.assertEqual(seen[prefix + second + '!' + member], b'new')

    def test_embedded_content_and_metadata(self):
        blob = base64.b64encode(self.marker)
        html = b'<img src="data:image/jpeg;base64,' + blob[:4] + b'\r\n' + blob[4:] + b'">'
        entries = self.contents('Test.zip', kit('demo.html', html, self.marker))
        self.assertIn(('Test.zip!demo.html!embedded-1.jpg', self.marker), entries)
        self.assertIn(('Test.zip!@metadata', self.marker), entries)
        entries = self.contents('test.spk', tar(('settings', b'ok'), owner=self.marker.decode()))
        self.assertTrue(any(self.marker in v for k, v in entries if k.endswith('!@metadata')))
        output = BytesIO()
        with gzip.GzipFile(filename=self.marker.decode(), fileobj=output, mode='wb') as f:
            f.write(b'payload')
        entries = self.contents('tool.gz', output.getvalue())
        self.assertIn(('tool.gz!unpacked', b'payload'), entries)
        self.assertTrue(any(self.marker in v for k, v in entries if k.endswith('!@metadata')))

    def test_callback_failure_stops_the_scan(self):
        class Finding(ValueError):
            pass

        def inspect(path, data):
            if self.marker in data:
                raise Finding('policy violation')

        wrapped = kit('payload', gzip.compress(tar(('message', self.marker))))
        with self.assertRaises(Finding):
            guard.scan_archive('outer.zip', wrapped, inspect)

    def test_truncated_and_ambiguous_archives(self):
        payload = tar(('demo', b'test'))
        self.blocked('broken.spk', payload[:1024])
        self.blocked('short-end.spk', payload[:1536])
        self.blocked('nonzero-padding.tar', payload[:516] + self.marker + payload[516+len(self.marker):])
        self.blocked('broken.tar', payload[:1024] + self.marker.ljust(512) + payload[1536:])
        self.blocked('hidden.tar', payload + self.marker)
        self.blocked('hidden.zip', kit('demo', b'x') + self.marker)
        self.blocked('split.gz', gzip.compress(b'a') + gzip.compress(b'b'))
        self.blocked('truncated.gz', gzip.compress(self.marker)[:-1])
        self.blocked('corrupt.zip', self.marker)
        self.blocked('tool.xz', self.marker)
        self.blocked('demo.html', b'data:text/plain;base64,not base64 !!')
        self.blocked('VeoVeo-Synology-Sources-0.0.1.tar', tar(('Sources/debsrc/demo', self.marker)))

    def test_end_marker_checked_even_if_tar_reader_swallows_bad_header(self):
        payload = tar(('demo', b'test'))
        invalid = payload[:1024] + self.marker.ljust(512) + payload[1536:]
        with patch.object(guard, '_StrictTarInfo', tarfile.TarInfo):
            self.blocked('broken.tar', invalid)
            self.assertIn(('ok.tar!demo', b'test'), self.contents('ok.tar', payload[:2048]))

    def test_unsafe_paths_links_and_repeated_members(self):
        for path in ['../outside', '/absolute', 'a\\b', 'a!b', 'C:/app', 'x/../app', '@metadata']:
            self.blocked('kit.zip', kit(path, self.marker))
            self.blocked('kit.tar', tar((path, self.marker)))
        self.blocked('kit.tar', tar(('same', b'a'), ('same', self.marker)))
        link = zipfile.ZipInfo('link')
        link.external_attr = 0o120777 << 16
        self.blocked('kit.zip', kit(link, self.marker))

    def test_encrypted_zip_and_missing_files_fail_closed(self):
        encrypted = bytearray(kit('demo', self.marker))
        encrypted[6] |= 1
        encrypted[encrypted.index(b'PK\x01\x02') + 8] |= 1
        self.blocked('kit.zip', encrypted)
        with TemporaryDirectory() as folder:
            path = Path(folder) / self.marker.decode()
            with self.assertRaises(ValueError) as failure:
                guard.scan_path(path, lambda name, data: None)
            self.assertNotIn(self.marker.decode(), str(failure.exception))

    def test_budget_applies_inside_containers(self):
        data = kit('a.gz', gzip.compress(b'a' * 4096))
        for limit, value in [('MAX_DEPTH', 1), ('MAX_FILE', 1024), ('MAX_ENTRIES', 2),
                             ('MAX_TOTAL', 3000), ('MAX_CONTAINER', 2048)]:
            with self.subTest(limit=limit), patch.object(guard, limit, value):
                self.blocked('kit.zip', data)
