"""Offline GitHub release tests using a temporary signing key and synthetic assets."""
import io
import json
from pathlib import Path
import stat
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request
import zipfile

from nvr import release_feed as feed
from tools import build_github_release as publisher


REPO = 'Example-Cameras/veoveo'
VERSION = '0.5.1'
PACKAGE, SIGNATURE, PUBLIC = feed.asset_names(VERSION)
API = f'https://api.github.com/repos/{REPO}/releases/latest'
DOWNLOAD = f'https://github.com/{REPO}/releases/download/v{VERSION}/'


class ReleaseFeed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.folder = Path(tmp.name)
        cls.source = cls.folder / 'src'
        cls.output = cls.folder / 'release'
        cls.key = cls.folder / 'test-key.pem'
        subprocess.run(['openssl', 'genrsa', '-out', str(cls.key), '2048'], check=True,
                       capture_output=True)
        # Test with a tiny application independent of the actual current version.
        for name in (feed.REQUIRED_FILES | feed.BOOTSTRAP | {'web/demo/garden.jpg', 'deploy/.env',
                                                             'config/secret.key'}) - {'manifest.json'}:
            path = cls.source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"VERSION = '{VERSION}'\n" if name == 'nvr/api.py' else '')
        (cls.source / 'web/demo/garden.jpg').write_bytes((publisher.ROOT / 'web/demo/drive.jpg').read_bytes())
        cls.version, cls.pin = publisher.build(cls.key, cls.output, root=cls.source)

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.destination = Path(folder.name) / VERSION
        self.metadata = dict(tag_name='v' + VERSION, draft=False, prerelease=False,
                             html_url='https://invalid.invalid/',
                             assets=[dict(name=name, state='uploaded', browser_download_url='file:///invalid')
                                     for name in (PACKAGE, SIGNATURE, PUBLIC)])
        self.assets = {name: (self.output / name).read_bytes() for name in (PACKAGE, SIGNATURE, PUBLIC)}

    def fetch(self, url, limit, *, metadata=False):
        if metadata:
            self.assertEqual(url, API)
            return json.dumps(self.metadata).encode()
        self.assertTrue(url.startswith(DOWNLOAD))
        data = self.assets[url.removeprefix(DOWNLOAD)]
        self.assertLessEqual(len(data), limit)
        return data

    def stage(self, *, pin=None, version=VERSION):
        with patch.object(feed, '_fetch', side_effect=self.fetch):
            feed.stage(REPO, pin or self.pin, version, self.destination)

    def reject(self, code, **kwargs):
        with self.assertRaisesRegex(feed.FeedError, '^' + code + '$'):
            self.stage(**kwargs)
        self.assertEqual(list(self.destination.parent.iterdir()), [])

    def repack(self, changes):
        with zipfile.ZipFile(io.BytesIO(self.assets[PACKAGE])) as package:
            content = {i.filename: package.read(i) for i in package.infolist()}
        content.update(changes)
        data = io.BytesIO()
        with zipfile.ZipFile(data, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            for name, payload in content.items():
                archive.writestr(name, payload)
        self.assets[PACKAGE] = data.getvalue()
        self.assets[SIGNATURE] = subprocess.check_output(
            ['openssl', 'dgst', '-sha256', '-sign', str(self.key)], input=data.getvalue())

    def test_normalization(self):
        pin = ':'.join(self.pin[i:i + 2].upper() for i in range(0, 64, 2))
        self.assertEqual(feed.validate_source(' ' + REPO, pin), (REPO, self.pin))
        for repo in (None, 'https://github.com/owner/name', 'foo/..', 'foo/name.git',
                     'owner/a/b', 'foo bar/b', 'a@evil.invalid/name', 'a/b#c'):
            with self.assertRaisesRegex(feed.FeedError, 'invalid_source'):
                feed.check(repo)
        for bad in (None, 'x' * 64, self.pin[:-1], ':' + self.pin):
            with self.assertRaisesRegex(feed.FeedError, 'invalid_source'):
                feed.validate_source(REPO, bad)

    def test_published_assets_and_staging(self):
        self.assertEqual(self.version, VERSION)
        self.assertEqual({p.name for p in self.output.iterdir()}, {PACKAGE, SIGNATURE, PUBLIC})
        with patch.object(feed, '_fetch', side_effect=self.fetch):
            self.assertEqual(feed.check(REPO), {
                'version': VERSION, 'url': f'https://github.com/{REPO}/releases/tag/v{VERSION}'})
            self.assertEqual(feed.check_key(REPO, self.pin, VERSION), self.assets[PUBLIC])
        self.stage()
        files = {p.relative_to(self.destination).as_posix() for p in self.destination.rglob('*') if p.is_file()}
        self.assertEqual(files, (feed.REQUIRED_FILES - {'manifest.json'}) | {'web/demo/garden.jpg'})
        self.assertEqual(feed.api_version((self.destination / 'nvr/api.py').read_bytes()), VERSION)
        with self.assertRaisesRegex(feed.FeedError, 'storage_error'):
            self.stage()
        self.assertTrue((self.destination / 'web/index.html').exists())

    def test_ambiguous_tag_or_incomplete_publication(self):
        for overrides in [dict(tag_name=tag) for tag in ('0.5.1', 'v0.5.1-rc', 'v0.5.01', 'v1/../2', 1)] + [
                dict(draft=True), dict(prerelease=True), dict(assets=self.metadata['assets'][:-1])]:
            with patch.dict(self.metadata, overrides):
                self.reject('invalid_release')
        self.reject('version_changed', version='0.5.2')

    def test_signature_checked_before_archive_and_no_unsigned_fallback(self):
        self.reject('untrusted_key', pin='0' * 64)
        with patch.object(feed, 'unpack') as unpack:
            with patch.dict(self.assets, {PACKAGE: b'changed'}):
                self.reject('bad_signature')
            with patch.dict(self.assets, {SIGNATURE: bytes(256)}):
                self.reject('bad_signature')
            with patch.object(feed.subprocess, 'run', side_effect=FileNotFoundError):
                self.reject('verification_unavailable')
            unpack.assert_not_called()

    def test_incompatible_and_inconsistent_versions(self):
        self.repack({'manifest.json': json.dumps(dict(version=VERSION, format=1, runtime=3))})
        self.reject('incompatible')
        self.repack({'manifest.json': json.dumps(dict(version=VERSION, format=1, runtime=feed.RUNTIME)),
                     'nvr/api.py': "VERSION = '0.5.2'"})
        self.reject('invalid_release')

    def test_reject_unsafe_files_and_partial_extraction(self):
        link = zipfile.ZipInfo('web/demo/other.jpg')
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for name in ['../bad', 'deploy/docker-compose.yml', 'nvr/supervisor.py', 'nvr/updater.py',
                     'web/../other.js', 'web/INDEX.html', link]:
            with patch.dict(self.assets):
                self.repack({name: b'bad'})
                self.reject('invalid_release')
        self.repack({'nvr/broken.py': b'if\n'})
        self.reject('invalid_release')
        with patch.object(feed, 'MAX_EXPANDED', 4):
            self.reject('invalid_release')

    def test_allow_only_https_github_asset_redirects(self):
        handler = feed._AssetRedirect()
        request = urllib.request.Request(DOWNLOAD + PACKAGE)
        valid = 'https://release-assets.githubusercontent.com/asset?token=stub'
        self.assertEqual(handler.redirect_request(request, None, 302, '', {}, valid).full_url, valid)
        for target in ('http://release-assets.githubusercontent.com/', 'https://example.invalid',
                       'https://release-assets.githubusercontent.com@example.invalid/', 'file:///tmp/a'):
            with self.assertRaisesRegex(feed.FeedError, 'invalid_release'):
                handler.redirect_request(request, None, 302, '', {}, target)
        with self.assertRaisesRegex(feed.FeedError, 'invalid_release'):
            handler.redirect_request(urllib.request.Request(API), None, 302, '', {}, valid)

    def test_bounded_downloads_and_offline_errors(self):
        with patch.object(feed.urllib.request, 'build_opener') as opener:
            response = opener.return_value.open.return_value.__enter__.return_value
            response.read.return_value = b'12345'
            response.status = 200
            with self.assertRaisesRegex(feed.FeedError, 'invalid_release'):
                feed._fetch(DOWNLOAD + SIGNATURE, 4)
            response.read.assert_called_once_with(5)
            for exc, code in [(urllib.error.HTTPError(API, 404, 'Missing', {}, None), 'no_release'),
                              (TimeoutError(), 'unavailable')]:
                opener.return_value.open.side_effect = exc
                with self.assertRaisesRegex(feed.FeedError, code):
                    feed.check(REPO)

    def test_private_key_location(self):
        with self.assertRaisesRegex(ValueError, 'outside'):
            publisher.build(self.source / 'config/secret.key', self.output, root=self.source)


if __name__ == '__main__':
    unittest.main()
