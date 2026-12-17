"""Exercise the updater and a real recorder together, without a tailnet or camera."""
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from nvr import common as C, record, tailnet, ts_updates


def helper(version, fail=False):
    # The bad release passes preflight but exits before it can be committed.
    return f"""#!/bin/sh
case "$1" in
  --version) echo '{version}' ;;
  --self-test) echo '{{"state":"ok"}}' ;;
  --state)
    echo '{version}' >> launches
    {'sleep 1 && exit 1' if fail else ':'}
    echo '{{"state":"online","ip":"100.64.1.2"}}'
    while read -r command; do
      [ "$command" = drain ] || exit 1
      if [ -e viewer ]; then
        echo '{{"state":"busy"}}'
        touch busy
      else
        echo '{{"state":"drained"}}'
        exit 0
      fi
    done ;;
  *) exit 1 ;;
esac
""".encode()


@unittest.skipUnless(os.name == 'posix' and shutil.which(C.FFMPEG) and shutil.which(C.FFPROBE),
                     'Requires POSIX, FFmpeg and FFprobe')
class ComponentContinuity(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        video = self.root / 'video'
        video.mkdir()
        self.enterContext(patch.multiple(
            C, DATA_DIR=str(self.root), LIVE_DIR=str(self.root / 'live'),
            CACHE_DIR=str(self.root / 'cache'), KEY_PATH=str(self.root / 'key'),
            DB_PATH=str(self.root / 'state.db'), SEGMENT_SECONDS=1, _local=threading.local()))
        db = C.init_db()
        self.addCleanup(db.close)
        C.set_setting('root', video)
        source = self.root / 'source.mp4'
        subprocess.run([C.FFMPEG, '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                        'testsrc2=size=320x180:rate=10', '-f', 'lavfi', '-i',
                        'sine=frequency=750:sample_rate=48000', '-t', '28',
                        '-c:v', 'libx264', '-threads', '1', '-preset', 'ultrafast',
                        '-g', '10', '-bf', '0', '-c:a', 'aac', '-b:a', '64k', str(source)],
                       check=True, timeout=12)
        db.execute("""INSERT INTO cameras(id,name,url_main,audio,video_codec,audio_codec,width,height)
                      VALUES('gate','Gate',?,1,'h264','aac',320,180)""", (str(source),))
        self.closed = queue.Queue()
        self.enterContext(patch.object(record, '_closed', self.closed))
        self.enterContext(patch.object(record.LiveTap, 'open', return_value=None))
        self.enterContext(patch.object(C, 'input_args', return_value=['-nostdin', '-re', '-i', str(source)]))
        self.writer = record.Recorder(db.execute('SELECT * FROM cameras').fetchone())
        self.writer.start()
        self.addCleanup(self.writer.stop)

        # Only downloads and signature verification are simulated. Hash checks,
        # extraction, preflight, process control and persisted selection are real.
        initial = helper(ts_updates.BASE)
        packed = gzip.compress(initial)
        self.files = {tailnet.ASSET: packed}
        self.enterContext(patch.multiple(
            tailnet, supported=lambda: True, SHA256=sha256(initial).hexdigest(),
            PACKED_SHA256=sha256(packed).hexdigest(),
            download=lambda url=tailnet.ASSET, limit=None: self.files[url]))
        self.enterContext(patch.multiple(
            ts_updates, GRACE=.3, RECHECK=.3, QUIET=0,
            authenticate=lambda root, envelope, *, fetch: json.loads(envelope)))
        self.node = tailnet.Node(self.root / 'remote')
        self.node.root.mkdir(mode=0o700)
        self.addCleanup(self.node.shutdown)
        self.deadline = time.monotonic() + 24

    def publish(self, version, fail=False):
        data = helper(version, fail)
        packed = gzip.compress(data)
        self.files[ts_updates.CHANNEL + f'VeoVeo-Tailscale-{version}-linux-amd64.gz'] = packed
        entry = dict(version=version, packed=sha256(packed).hexdigest(), sha256=sha256(data).hexdigest())
        self.files[ts_updates.CHANNEL + 'channel.json'] = json.dumps(entry).encode()
        return entry

    def wait_for(self, ready):
        while time.monotonic() < self.deadline:
            self.assertTrue(self.writer.is_alive())
            self.assertEqual(self.writer.stats['reconnects'], 0)
            if ready():
                return
            time.sleep(.05)
        self.fail(f'Timed out with {self.node.status()} and {self.closed.qsize()} closed segments')

    def test_success_and_rollback_leave_writer_and_media_intact(self):
        self.wait_for(lambda: self.closed.qsize() >= 1)
        ffmpeg = self.writer.proc
        remote = self.node.root
        minor = ts_updates.version(ts_updates.BASE)[1] + 2
        good = self.publish(f'1.{minor}.0')
        (remote / 'viewer').touch()
        self.node.action('enable')
        self.wait_for((remote / 'busy').exists)
        self.assertEqual((remote / 'launches').read_text().splitlines(), [ts_updates.BASE])
        (remote / 'viewer').unlink()
        self.wait_for(lambda: self.node.status()['library'] == good['version'])
        self.assertEqual(json.loads((remote / 'active.json').read_bytes()), good)
        self.assertIs(self.writer.proc, ffmpeg)
        switched = self.closed.qsize()
        self.assertGreater(switched, 1)

        bad = self.publish(f'1.{minor}.1', fail=True)
        # Advance only the next scheduled check, without a manual update action.
        with self.node.lock:
            self.node.updates.next_check = 0
            self.node.updates.wake.set()
        self.wait_for(lambda: self.node.status()['update']['state'] == 'rollback'
                      and self.node.status()['state'] == 'online')
        self.assertEqual((remote / 'launches').read_text().splitlines(),
                         [ts_updates.BASE, good['version'], bad['version'], good['version']])
        self.assertEqual((remote / 'rejected').read_text(), bad['sha256'])
        self.assertEqual(json.loads((remote / 'active.json').read_bytes()), good)
        rolled_back = self.closed.qsize()
        self.assertGreater(rolled_back, switched)
        self.wait_for(lambda: self.closed.qsize() >= rolled_back + 2)
        self.assertIs(self.writer.proc, ffmpeg)
        self.assertIsNone(ffmpeg.poll())
        self.assertTrue(self.writer.verified)
        self.assertIsNone(self.writer.gap_start)

        expected_start = None
        for i in range(self.closed.qsize()):
            camera, path = self.closed.get_nowait()
            self.assertEqual(camera, 'gate')
            self.assertEqual(int(record.CLOSED.fullmatch(path.name)[3]), i)
            start = record.segment_start_ms(path)
            if expected_start is not None:
                self.assertAlmostEqual(start, expected_start, delta=50)
            probe = subprocess.run([C.FFPROBE, '-v', 'error', '-count_frames', '-show_entries',
                                    'stream=codec_name,nb_read_frames', '-of', 'json', str(path)],
                                   check=True, capture_output=True, timeout=5)
            self.assertFalse(probe.stderr)
            tracks = {s['codec_name']: int(s['nb_read_frames']) for s in json.loads(probe.stdout)['streams']}
            # FFmpeg may hold two GOPs in the first fragment due to AAC priming.
            self.assertIn(tracks['h264'], (10, 20) if not i else (10,))
            expected_start = start + tracks['h264'] * 100
            self.assertAlmostEqual(tracks['aac'] * 1024 / 48000, tracks['h264'] / 10, delta=.05)
