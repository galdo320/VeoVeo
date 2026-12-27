"""Exercise the optional recording helper without network calls or executable fixtures."""
import gzip
import hashlib
import os
from pathlib import Path
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from nvr import common as C, release_feed, tailnet, writer_assets as writer


def pin(data):
    return len(data), hashlib.sha256(data).hexdigest()


class WriterTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.program = b'\x7fELF' + b'fixture'
        self.data = gzip.compress(self.program, mtime=0)
        patchers = [
            patch.object(writer, 'PINS', {'amd64': (*pin(self.data), *pin(self.program))}),
            patch.object(writer, 'BUNDLED', self.root / 'bundle'),
            patch.object(writer, '_available', False),
            patch.object(writer, 'arch_name', return_value='amd64'),
            patch.object(C, 'DATA_DIR', str(self.root)),
            patch.object(C, 'FFMPEG', 'ffmpeg'),
            patch.object(C, 'log'),
            patch.object(tailnet, 'download', return_value=self.data),
        ]
        for p in patchers:
            p.start()
            self.addCleanup(p.stop)
        self.name = writer.asset('amd64')
        self.target = writer._folder('amd64')/'ffmpeg'

    def test_offline_install_and_revalidate_every_spawn(self):
        writer.BUNDLED.mkdir()
        (writer.BUNDLED/self.name).write_bytes(self.data)
        writer._install('amd64')
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o500)
        self.assertEqual(self.target.read_bytes(), self.program)
        with patch.object(os,'execve', side_effect=OSError) as exe:
            writer.execute(['ffmpeg','-version'])
            self.assertRegex(exe.call_args.args[0],r'^/proc/self/fd/\d+$')
            self.target.chmod(0o700)
            writer.execute(['ffmpeg'])
            self.target.write_bytes(self.program[:-1]+b'x')
            self.target.chmod(0o500)
            writer.execute(['ffmpeg'])
            self.assertEqual(exe.call_count,1)
        writer._install('amd64')
        self.assertEqual(self.target.read_bytes(), self.program)
        tailnet.download.assert_not_called()

    def test_valid_cache_is_offline_and_altered_assets_fail_closed(self):
        writer._install('amd64')
        tailnet.download.assert_called_once_with(writer.ROOT + self.name, len(self.data))
        writer._install('amd64')
        tailnet.download.assert_called_once()
        with self.assertRaises(ValueError):
            writer.expand(self.data+b'x', 'amd64')
        with patch.dict(writer.PINS, amd64=(*pin(self.data), *pin(b'wrong'))):
            with self.assertRaises(ValueError):
                writer.expand(self.data, 'amd64')

    def test_upgrade_without_the_image_bootstrap(self):
        # Simulate the isolated directory an earlier image actually starts.
        # A checkout or a process with a warm import cache hides this error.
        app = self.root / 'app'
        (app / 'nvr').mkdir(parents=True)
        for source in Path(writer.__file__).parent.glob('*.py'):
            if release_feed.allowed_file('nvr/' + source.name):
                (app / 'nvr' / source.name).write_bytes(source.read_bytes())
        self.assertFalse((app / 'nvr/release_feed.py').exists())
        (app / 'fixture.gz').write_bytes(self.data)
        script = r"""
import io, os, sys, socket, urllib.request
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path.cwd()))
from nvr import writer_assets as w
assert Path(w.__file__).resolve().parent == Path.cwd() / 'nvr'
w.C.DATA_DIR = str(Path.cwd())
w.BUNDLED = Path.cwd() / 'empty'
w.PINS = {'amd64': (int(sys.argv[1]), sys.argv[2], int(sys.argv[3]), sys.argv[4])}
packed = Path('fixture.gz').read_bytes()
class Response(io.BytesIO):
    status = 200
    headers = {'Content-Length': str(len(packed))}
with patch.object(socket, 'getaddrinfo', side_effect=AssertionError('network')), \
        patch.object(urllib.request.OpenerDirector, 'open', return_value=Response(packed)) as fetch:
    w._install('amd64')
    w._install('amd64')
    assert fetch.call_count == 1
    url = fetch.call_args.args[0]
    assert getattr(url, 'full_url', url) == w.ROOT + w.asset('amd64')
    os.close(w.checked_fd('amd64'))
"""
        subprocess.run([sys.executable, '-ISB', '-c', script, *map(str, writer.PINS['amd64'])],
                       cwd=app, check=True, timeout=12)

    def test_no_symlink_or_hardlink_execution(self):
        writer._install('amd64')
        other = self.root/'other'
        other.hardlink_to(self.target)
        with self.assertRaises(ValueError):
            writer.checked_fd('amd64')
        self.target.unlink()
        self.target.symlink_to(other)
        with self.assertRaises(OSError):
            writer.checked_fd('amd64')
        writer._install('amd64')
        self.assertFalse(self.target.is_symlink())
        self.assertEqual(other.read_bytes(),self.program)
        self.target.parent.chmod(0o755)
        with self.assertRaises(ValueError):
            writer._install('amd64')

    def test_no_supervision_or_custom_program_keeps_standard_tool(self):
        with patch.dict(os.environ,{},clear=True),patch.object(writer.sys,'platform','linux'), \
                patch.object(writer.threading,'Thread') as thread:
            writer.prepare()
            os.environ['NVR_READY_FD']='6'
            with patch.object(C,'FFMPEG','/bundle/ffmpeg'):
                writer.prepare()
            thread.assert_not_called()
            writer.prepare()
            thread.return_value.join.assert_called_once_with(timeout=3)

    def test_startup_probe_and_codec_scope(self):
        child=Mock()
        child.communicate.return_value=(b'ffmpeg version 5.1.9 (test)',None)
        with patch.object(C,'spawn',return_value=child):
            child.returncode=126
            writer._prepare('amd64')
            self.assertFalse(writer.supported('rtsp://camera.invalid/', 'aac'))
            child.returncode=0
            writer._prepare('amd64')
        self.assertTrue(writer.supported('rtsp://camera.invalid/', 'aac'))
        self.assertFalse(writer.supported('rtsps://camera.invalid/', 'aac'))
        self.assertFalse(writer.supported('rtsp://camera.invalid/', 'opus'))
        self.assertTrue(writer.supported('rtsp://camera.invalid/', 'pcm_alaw'))
