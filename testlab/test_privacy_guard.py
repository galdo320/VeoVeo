"""Synthetic canaries must be rejected without echoing private input."""
import base64
import gzip
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

from tools import build_github_release as builder
from tools import privacy_guard as guard
from tools import release

ROOT = Path(__file__).resolve().parents[1]
CANARY = b'ghp_' + b'X' * 36


def tar(name, data, mode='w'):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode=mode) as archive:
        member = tarfile.TarInfo(name)
        member.size = len(data)
        archive.addfile(member, io.BytesIO(data))
    return stream.getvalue()


class PrivacyTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def test_credentials_in_source_and_test_code(self):
        for marker in (CANARY, b'tskey-auth-' + b'Y' * 24, b'-----BEGIN OPENSSH ' + b'PRIVATE KEY-----',
                       b'AKIA' + b'X' * 16, b'rtsp://viewer' + b':example@camera/',
                       b'Authorization: ' + b'Bearer ' + b'x' * 32,
                       b'api_key' + b'="private-example"', b'camera_password' + b'=example-pass',
                       json.dumps({'to' + 'ken': 'example-only'}).encode(), b'RECOVERY_CODE' + b'=example-only'):
            for path in ('web/module.js', 'testlab/example.py'):
                with self.assertRaises(guard.Finding) as error:
                    guard.inspect_source(path, marker)
                self.assertNotIn(marker, str(error.exception).encode())

    def test_contact_device_and_filesystem_data(self):
        for marker in (b'visitor' + b'@mail.example', b'camera' + b'.local', b'host.tail' + b'.ts.net',
                       b'/Users' + b'/visitor/home', b'C:' + b'\\Users' + b'\\visitor\\folder',
                       b'192.168.' + b'217.203', b'100.101.' + b'111.222',
                       b'02:00:00:' + b'00:12:34', b'212-555-' + b'0119',
                       b'latitude=' + b'12.345678'):
            with self.assertRaises(guard.Finding):
                guard.inspect_text('notes', marker)
        guard.inspect_text('notes', b'contributor@users.noreply.github.com')
        with patch.object(guard, '_machine_terms', return_value=(re.compile(b'example account'),)):
            with self.assertRaises(guard.Finding):
                guard.inspect_text('commit', b'Example Account')

    def test_media_and_private_files(self):
        good = (ROOT / 'web/icon-512.png').read_bytes()
        guard.inspect_source('public.png', good)
        for name in ('copy.png', 'web/unknown.jpg', '.env', 'recordings/capture.mp4', 'setup/credentials.json',
                     'config/account.json', 'config.sqlite', 'vault.pem', 'logs/client.log', 'backup.p12',
                     'VeoVeo-Recovery.txt', 'testlab/unexpected.bin', 'deploy/packed.zip'):
            with self.assertRaises(guard.Finding):
                guard.inspect_source(name, good + b'private' if name.endswith('png') else b'fixture')
        with self.assertRaises(guard.Finding):
            guard.inspect_source('notes.md', b'not-text\x00')
        with self.assertRaises(guard.Finding):
            guard.inspect_source('docs/demo.md', b'![sample](data:image/png;base64,' +
                                 base64.b64encode(good + b'changed') + b')')

    def test_redacted_cli_failure_in_nested_docker_layer(self):
        layer = tar('app/sample.py', CANARY)
        image = tar('a' * 64 + '/layer.tar', layer, 'w:gz')
        spk = self.root / 'sensitive-filename.spk'
        spk.write_bytes(tar('package.tgz', tar('image.tar.gz', image, 'w:gz')))
        proc = subprocess.run([sys.executable, '-IB', 'tools/privacy_guard.py', 'assets', str(spk)],
                              cwd=ROOT, capture_output=True)
        self.assertEqual(proc.returncode, 1)
        self.assertIn(b'key or access token', proc.stderr)
        for value in (CANARY, spk.name.encode(), str(self.root).encode(), b'sample.py'):
            self.assertNotIn(value, proc.stdout + proc.stderr)

    def test_elf_channel_and_zip_metadata(self):
        binary = self.root / 'component.gz'
        binary.write_bytes(gzip.compress(b'\x7fELF\0' + CANARY))
        channel = self.root / 'channel.json'
        channel.write_text(json.dumps({'manifest': base64.b64encode(CANARY).decode(), 'bundle': 'e30='}))
        kit = self.root / 'kit.zip'
        with zipfile.ZipFile(kit, 'w') as archive:
            archive.writestr('safe.txt', b'example')
            archive.comment = CANARY
        for path in (channel, binary, kit):
            with self.assertRaisesRegex(guard.Finding, 'key or access token'):
                guard.check_assets([path])

    def test_unreviewed_asset_never_replaces_existing_kit(self):
        with patch.object(release, 'OUT', self.root):
            target = self.root / 'kit.html'
            target.write_bytes(b'previous')
            with self.assertRaises(guard.Finding):
                with release._checked_output(target.name) as scratch:
                    scratch.write_bytes(CANARY)
            self.assertEqual(target.read_bytes(), b'previous')
            self.assertFalse(scratch.exists())

    def test_bad_package_blocked_before_signer(self):
        source = self.root / 'source'
        for name in builder.feed.REQUIRED_FILES - {'manifest.json'}:
            path = source / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(b"VERSION = '1.2.3'\n" if name == 'nvr/api.py' else b'')
        (source / 'web/core.js').write_bytes(CANARY)
        key = self.root / 'dummy.pem'
        key.write_bytes(b'unusable')
        output = self.root / 'artifacts'
        with patch.object(builder.subprocess, 'check_output') as sign:
            with self.assertRaises(guard.Finding):
                builder.build(key, output, root=source)
            sign.assert_not_called()
        self.assertEqual(list(output.iterdir()), [])
