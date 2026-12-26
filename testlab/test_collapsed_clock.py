"""Synthetic RTSP clock collapse. No camera, network or deployment data."""
import os
from pathlib import Path
import shutil
import struct
import subprocess
import unittest
from unittest.mock import patch

from nvr import api, common as C, filmstrip, protection, record, record_check
from testlab import test_playback, test_recording_timing


def collapse(path, *, hold=False):
    """Force one-tick video bursts and a huge first AAC sample, including seek entries."""
    data = bytearray(path.read_bytes())
    with path.open('rb') as fd:
        boxes = list(filmstrip._metadata(fd.fileno()))
    last = max(pos for kind, pos, _, _ in boxes if kind == b'moof')
    totals, times = {}, {}
    for kind, pos, _, body in boxes:
        if kind == b'moov':
            (video, scale), (audio, rate) = filmstrip._tracks(body)
            totals = {video: 0, audio: 0}
        elif kind == b'moof':
            for name, origin, traf in filmstrip._boxes(body, pos+8):
                if name != b'traf':
                    continue
                track, base, samples, _, _, default, tfdt, trun = filmstrip._run(traf, origin)
                times[track, pos] = totals[track]
                struct.pack_into('>Q', data, tfdt, totals[track])
                if track == video and pos != last:
                    samples = [1]*len(samples)
                    if hold and base:
                        samples = [scale]*len(samples)
                        hold = False
                elif track == audio and not base:
                    samples[0] = 95*rate
                struct.pack_into('>I', data, default, samples[0])
                if trun is not None:
                    flags, = struct.unpack_from('>I', filmstrip._box(traf, b'trun')[1])
                    for i, n in enumerate(samples):
                        struct.pack_into('>I', data, trun+i*(8 if flags & 512 else 4), n)
                else:
                    assert min(samples) == max(samples)
                totals[track] += sum(samples)
        elif kind == b'mfra':
            for name, offset, table in filmstrip._boxes(body, pos+8):
                if name != b'tfra':
                    continue
                _, track, _, count = struct.unpack_from('>4I', table)
                for i in range(count):
                    entry = 16+19*i
                    _, moof = struct.unpack_from('>QQ', table, entry)
                    struct.pack_into('>Q', data, offset+entry, times[track, moof])
    return bytes(data), round(totals[video]*1000/scale)


@unittest.skipUnless(shutil.which(C.FFMPEG) and shutil.which(C.FFPROBE), 'requires FFmpeg')
class CollapsedClock(unittest.TestCase):
    def setUp(self):
        self.viewer = test_playback.PlaybackTests()
        self.addCleanup(self.viewer.doCleanups)
        self.viewer.setUp()
        self.db = self.viewer.db
        self.start = self.viewer.start
        self.good = Path(C.DATA_DIR) / 'test.mp4'
        subprocess.run([C.FFMPEG, '-nostdin', '-v', 'error', '-f', 'lavfi',
                        '-i', 'testsrc2=size=128x72:rate=20:duration=12', '-f', 'lavfi',
                        '-i', 'sine=sample_rate=16000:duration=12', '-c:v', 'libx264',
                        '-threads', '1', '-g', '40', '-sc_threshold', '0', '-bf', '0',
                        '-af', 'asetpts=PTS+0.32/TB', '-c:a', 'aac', '-movflags', '+frag_keyframe+empty_moov+default_base_moof',
                        str(self.good)], timeout=15, check=True)

    def sample(self, hold=False):
        data, raw = collapse(self.good, hold=hold)
        path = self.viewer.index(data=data, offset=12000-raw, duration=raw)
        ns = (self.start+12000)*1000000
        os.utime(path, ns=(ns, ns))
        self.db.execute('UPDATE recording_identity SET mtime_ns=? WHERE path=?', (ns, str(path)))
        return path, data, raw

    def test_both_clocks_ranges_and_export(self):
        path, original, raw = self.sample(hold=True)
        self.assertGreater(raw, 30000)
        with path.open('rb') as fd:
            fix = filmstrip.timing_fix(fd.fileno(), raw)
            self.assertTrue(fix.rebuilt)
            self.assertEqual(fix.duration_ms, 12000)
            self.assertEqual(fix, filmstrip.timing_fix(fd.fileno(), 12000))
            self.assertIsNone(filmstrip.timing_fix(fd.fileno(), 18000))
        corrected = test_recording_timing.apply(original, fix)
        self.assertEqual([original[a:a+n] for a,n in self.media(original)],
                         [corrected[a:a+n] for a,n in self.media(corrected)])
        self.assertEqual(record.movie_duration(path), 12000)
        writer = record.Indexer()
        writer.scan()
        writer.repair_idle()
        self.assertEqual(self.viewer.request(offset=11000)[1]['start_ms'], self.start)
        self.assertEqual(self.viewer.request(offset=12000)[1], self.viewer.empty)
        self.assertEqual(self.viewer.request(media=True)[1], corrected)
        for pos, _ in fix.patches[::65]:
            self.assertEqual(self.viewer.request(media=True, rng=f'bytes={pos+1}-{pos+3}')[1],
                             corrected[pos+1:pos+4])
        self.assertEqual(self.viewer.flat(at=5000)[0], 200)
        out = api.build_clip('east', self.start+4000, 5000)
        streams = C.probe(out, rtsp=False)['streams']
        self.assertEqual([t['codec_name'] for t in streams], ['h264', 'aac'])
        for track in streams:
            self.assertAlmostEqual(float(track['duration']), 5, delta=.25)
        self.assertEqual(api.build_clip('east', self.start+4000, 5000), out)
        self.db.execute('UPDATE segments SET start_ms=start_ms+1000')
        shifted = api.build_clip('east', self.start+4000, 5000)
        self.assertIsNotNone(shifted)
        self.assertNotEqual(shifted, out)
        self.assertNotEqual(Path(shifted).read_bytes(), Path(out).read_bytes())
        self.assertTrue(filmstrip._frame(*filmstrip._segment('east', self.start+6000)))
        self.assertEqual(path.read_bytes(), original)

    @staticmethod
    def media(data):
        return [(pos, len(body)) for kind, pos, body in filmstrip._boxes(data) if kind == b'mdat']

    def test_tiny_index_selection_repair_idempotence_and_holds(self):
        path, data, raw = self.sample()
        self.assertLess(raw, 3000)
        clock = self.enterContext(patch.object(C, 'now_ms', return_value=self.start+50000))
        self.assertTrue(record_check.needs_arrival_clock('east'))
        self.assertFalse(record_check.needs_arrival_clock('west'))
        self.assertEqual(self.viewer.request(offset=2000)[1], self.viewer.empty)
        indexer = record.Indexer()
        indexer.scan()
        indexer.repair_idle()
        indexer.repair_idle()
        self.assertEqual(self.viewer.request(offset=2000)[1],
                         dict(start_ms=self.start, end_ms=self.start+12000))
        self.assertTrue(record_check.needs_arrival_clock('east'))
        self.assertEqual(record_check.check('east')['corrected_files'], 1)
        self.assertEqual(path.read_bytes(), data)
        self.assertEqual(tuple(self.db.execute('SELECT old_start_ms,old_dur_ms FROM recording_clock').fetchone()),
                         (self.start+12000-raw, raw))
        self.viewer.index(offset=20000)
        self.db.execute("UPDATE recording_clock SET old_start_ms=old_start_ms-30000")
        until = clock.return_value+60000
        self.db.execute("INSERT INTO event_protection VALUES(1,'east',?,?,?)",
                        (self.start-20000, self.start-18000, until))
        self.assertFalse(protection.candidates(10))
        self.db.execute('DELETE FROM event_protection')
        self.assertEqual(len(protection.candidates(10)), 1)
        self.db.execute('DELETE FROM segments')
        self.assertIsNone(self.db.execute('SELECT * FROM recording_clock').fetchone())

    def test_refuse_replaced_ambiguous_unsupported_or_incomplete_media(self):
        path, original, raw = self.sample()
        check = test_recording_timing.RecordingTiming()
        check.folder = self.good.parent
        for bad in (original[:-5], original.replace(b'mp4a', b'ac-3'), original.replace(b'avc1', b'hvc1'),
                    original.replace(b'esds', b'junk'), self.good.read_bytes()):
            self.assertIsNone(check.inspect(bad, raw))
        path.rename(path.with_suffix('.old'))
        path.write_bytes(original)
        indexer = record.Indexer()
        indexer.scan()
        indexer.repair_idle()
        self.assertEqual(self.db.execute('SELECT dur_ms FROM segments').fetchone()[0], raw)
        self.assertFalse(self.db.execute('SELECT * FROM recording_clock').fetchall())

    def test_new_index_uses_validated_close_and_no_publication_of_false_duration(self):
        path, original, _ = self.sample()
        self.db.execute('DELETE FROM segments')
        record.Indexer().index_one(dict(id='east'), path)
        self.assertEqual(tuple(self.db.execute('SELECT start_ms,dur_ms FROM segments').fetchone()),
                         (self.start, 12000))
        self.assertEqual(path.read_bytes(), original)
