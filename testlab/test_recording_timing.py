"""Read-only timing repair. All media and metadata here are synthetic."""
from contextlib import nullcontext
from pathlib import Path
import json
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from nvr import common as C, filmstrip


def box(kind, body):
    return struct.pack('>I4s', len(body)+8, kind) + body


def fixture(*, first=0x504f82, audio=60000, flags=0x305, footer=True, noise=0, runs=3):
    """Small metadata fixture with video track 7, audio track 1, 20 fps."""
    def track(kind, ident, scale):
        tkhd = box(b'tkhd', bytes(12)+struct.pack('>I', ident)+bytes(68))
        mdhd = box(b'mdhd', bytes(12)+struct.pack('>I', scale)+bytes(8))
        hdlr = box(b'hdlr', bytes(8)+kind+bytes(12))
        return box(b'trak', tkhd+box(b'mdia', mdhd+hdlr))

    def fragment(ident, stamp, durations, offset, options):
        head = box(b'tfhd', struct.pack('>5I', 0x20038, ident, durations[0], 1, 0))
        base = box(b'tfdt', struct.pack('>IQ', 1 << 24, stamp))
        run = struct.pack('>III', options, len(durations), offset)
        if options & 4:
            run += struct.pack('>I', 0x02000000)
        for duration in durations:
            if options & 0x100:
                run += struct.pack('>I', duration)
            run += struct.pack('>I', 1)
        return box(b'traf', head+base+box(b'trun', run))

    tracks = track(b'vide', 7, 10240)
    if audio is not None:
        tracks += track(b'soun', 1, 48000)
    data = box(b'ftyp', b'iso5'+bytes(4)) + box(b'moov', tracks)
    stamp = 0
    times = []
    for n in range(runs):
        times.append((stamp, len(data)))
        durations = [512] * 400
        if not n:
            durations[0] = first
            durations[100] += noise

        def moof(offset):
            traf = fragment(7, stamp, durations, offset, flags if not n else 0x205)
            if audio is not None:
                traf += fragment(1, n*audio*16, [audio*16], offset+400, 0x201)
            return box(b'moof', traf)

        data += moof(len(moof(0))+8) + box(b'mdat', b'v'*400 + (b'a' if audio is not None else b''))
        stamp += sum(durations)
    if footer:
        entries = b''.join(struct.pack('>QQBBB', time, pos, 1, 1, 1) for time, pos in times)
        data += box(b'mfra', box(b'tfra', struct.pack('>4I', 1<<24, 7, 0, len(times))+entries))
    return data


def apply(data, fix):
    out = bytearray(data)
    end = 0
    for offset, replacement in fix.patches:
        assert end <= offset < offset + len(replacement) <= len(data)
        end = offset + len(replacement)
        out[offset:end] = replacement
    return bytes(out)


class RecordingTiming(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def inspect(self, data, indexed=60000):
        path = self.folder / 'recording.mp4'
        path.write_bytes(data)
        with path.open('rb', buffering=0) as file:
            file.seek(7)
            result = filmstrip.timing_fix(file.fileno(), indexed)
            self.assertEqual(file.tell(), 7)
            self.assertEqual(path.read_bytes(), data)
        return result

    def test_exact_overlay_for_both_run_layouts_with_or_without_seek_index(self):
        for flags in (0x301, 0x305):
            for footer in (False, True):
                with self.subTest(flags=flags, footer=footer):
                    data = fixture(flags=flags, footer=footer)
                    fix = self.inspect(data)
                    self.assertEqual(fix.duration_ms, 60000)
                    self.assertEqual(fix.shift_ms, round((0x504f82-512)*1000/10240))
                    self.assertEqual(fix, self.inspect(data, 60000+fix.shift_ms))
                    self.assertEqual(apply(data, fix), fixture(first=512, flags=flags, footer=footer))
        self.assertIsNotNone(self.inspect(fixture(audio=59700)))
        self.assertIsNotNone(self.inspect(fixture(audio=None)))
        self.assertIsNotNone(self.inspect(fixture(first=512+10240)))

    def test_ordinary_files_short_stalls_and_disagreeing_tracks_are_not_rewritten(self):
        for data in (fixture(first=512), fixture(first=1000), fixture(first=10240),
                     fixture(audio=56800), fixture(noise=2048), fixture(audio=None, first=512+10240),
                     fixture(audio=None, runs=2), fixture(first=512+3*10240, audio=63000)):
            self.assertIsNone(self.inspect(data))
        self.assertIsNone(self.inspect(fixture(), 20000))

    def test_malformed_tables_and_oversized_boxes_are_rejected(self):
        source = fixture()
        for data in (b'', source[:6], source[:-1], source[:source.index(b'mdat')],
                     struct.pack('>I4s', 0xFFFFFFFF, b'ftyp'), box(b'ftyp', bytes(2*1024**2))):
            self.assertIsNone(self.inspect(data))
        for kind, delta in ((b'tkhd', 19), (b'hdlr', 12), (b'tfhd', 12), (b'tfdt', 15),
                            (b'trun', 8), (b'trun', 15), (b'tfra', 12), (b'tfra', 46)):
            damaged = bytearray(source)
            damaged[damaged.index(kind)+delta] ^= 0xff
            with self.subTest(box=kind, delta=delta):
                self.assertIsNone(self.inspect(damaged))
        damaged = bytearray(source)
        pos = damaged.index(b'tfdt', damaged.index(b'moof', damaged.index(b'moof')+1))
        damaged[pos+15] ^= 1
        self.assertIsNone(self.inspect(damaged))

    def test_thumbnail_seek_uses_original_timing_only_inside_corrected_window(self):
        path = self.folder / 'test.mp4'
        path.write_bytes(fixture())
        row = {'start_ms': 1000, 'dur_ms': 60000, 'id': 1, 'cam': 'test'}
        with path.open('rb') as file, patch.object(filmstrip, '_INTERVAL', 0), \
                patch.object(filmstrip, '_next_start', 0), patch.object(filmstrip, '_cache', filmstrip.OrderedDict()), \
                patch.object(filmstrip, '_open', return_value=nullcontext((file.fileno(), path.stat()))), \
                patch.object(filmstrip, '_decode', return_value=b'jpeg') as decode:
            shift = filmstrip.timing_fix(file.fileno(), 60000).shift_ms
            for at, expected in ((0, 0), (40000, 40000+shift), (60000, 60000)):
                self.assertEqual(filmstrip._frame(row, 1000+at), b'jpeg')
                decode.assert_called_with(file.fileno(), expected)

    @unittest.skipUnless(shutil.which(C.FFMPEG) and shutil.which(C.FFPROBE), 'requires FFmpeg')
    def test_long_hold_with_small_aac_gap_requires_both_clocks(self):
        def movie(seconds, jump, hold=85):
            # A single dropped video frame, plus a separate AAC timestamp jump.
            return subprocess.check_output([
                C.FFMPEG, '-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=128x72:rate=20:duration=60',
                '-f', 'lavfi', '-i', f'sine=sample_rate=16000:duration={seconds}',
                '-vf', f"select='not(eq(n,500))',setpts='if(eq(N,0),PTS,PTS+{hold})'", '-vsync', '0',
                '-c:v', 'libx264', '-threads', '2', '-g', '40', '-sc_threshold', '0', '-bf', '0',
                '-af', f"asetpts='PTS+if(gte(N,160000),{jump}/TB,0)+0.064/TB'", '-c:a', 'aac',
                '-movflags', '+frag_keyframe+empty_moov+default_base_moof', '-f', 'mp4', 'pipe:1'], timeout=20)
        source = movie(59.5, .128)
        fix = self.inspect(source, 64250)
        self.assertIsNotNone(fix)
        self.assertTrue(fix.verified_lead)
        self.assertEqual((fix.duration_ms, fix.shift_ms), (60000, 4250))
        self.assertEqual(fix, self.inspect(source))
        corrected = apply(source, fix)
        self.assertIsNone(self.inspect(corrected))
        def packets(data):
            return json.loads(subprocess.check_output([
                C.FFPROBE, '-v', 'error', '-show_entries', 'packet=stream_index,pts_time,pos,size',
                '-of', 'json', 'pipe:0'], input=data, timeout=10))['packets']
        before, after = packets(source), packets(corrected)
        self.assertEqual([p for p in before if p['stream_index']], [p for p in after if p['stream_index']])
        self.assertEqual([round(float(p['pts_time'])*1000) for p in after if not p['stream_index']],
                         [n*50 for n in range(1200) if n != 500])
        for p in before:
            pos, size = int(p['pos']), int(p['size'])
            self.assertEqual(source[pos:pos+size], corrected[pos:pos+size])
        # Do not relax checks on short holds, actual elapsed time, large
        # sound gaps, or a track whose timestamps disagree with its length.
        for seconds, jump, hold in [(59.5, .128, 16), (59.5, 0, 85), (59.5, .32, 85),
                                    (59.32, .128, 85), (64.2, 0, 85)]:
            with self.subTest(seconds=seconds, jump=jump, hold=hold):
                self.assertIsNone(self.inspect(movie(seconds, jump, hold), 60000+hold*50))

    @unittest.skipUnless(shutil.which(C.FFMPEG) and shutil.which(C.FFPROBE), 'requires FFmpeg')
    def test_short_lead_needs_independent_audio_and_preserves_a_later_frame_gap(self):
        def movie(length, drop):
            return subprocess.check_output([
                C.FFMPEG, '-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=128x72:rate=20:duration=60',
                '-f', 'lavfi', '-i', f'sine=sample_rate=16000:duration={length}',
                '-vf', f"select='not(eq(n,{drop}))',setpts='if(eq(N,0),PTS,PTS+16)'", '-vsync', '0',
                '-c:v', 'libx264', '-threads', '2', '-g', '40', '-sc_threshold', '0', '-bf', '0',
                '-af','asetpts=PTS+0.064/TB', '-c:a', 'aac', '-movflags', '+frag_keyframe+empty_moov+default_base_moof',
                '-f', 'mp4', 'pipe:1'], timeout=20)
        def packets(data):
            rows = json.loads(subprocess.check_output([
                C.FFPROBE,'-v','error','-of','json','-show_entries',
                'packet=stream_index,pts_time,size,pos','pipe:0'], input=data, timeout=10))['packets']
            return [[row for row in rows if row['stream_index']==i] for i in (0,1)]
        for drop in (-1,500):
            with self.subTest(drop=drop):
                self.assertIsNone(self.inspect(movie(60.8,drop),60800))
                source = movie(60,drop)
                fix = self.inspect(source,60800)
                self.assertTrue(fix.verified_lead)
                self.assertFalse(fix.rebuilt)
                self.assertEqual((fix.duration_ms,fix.shift_ms),(60000,800))
                self.assertEqual(fix,self.inspect(source,60000))
                result = apply(source,fix)
                self.assertIsNone(self.inspect(result))
                before, sound = packets(source)
                video, audio = packets(result)
                self.assertEqual(audio,sound)
                self.assertEqual(len(before),len(video))
                self.assertEqual([round(float(p['pts_time'])*1000) for p in video],
                                 [50*i for i in range(1200) if i!=drop])
                for packet in video+audio:
                    pos,size = int(packet['pos']),int(packet['size'])
                    self.assertEqual(source[pos:pos+size],result[pos:pos+size])

    @unittest.skipUnless(shutil.which(C.FFMPEG) and shutil.which(C.FFPROBE), 'requires FFmpeg')
    def test_real_fragmented_mp4_all_1200_frames_and_audio_preserved(self):
        source = subprocess.check_output([
            C.FFMPEG, '-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=96x64:rate=20:duration=60',
            '-f', 'lavfi', '-i', 'sine=sample_rate=48000:duration=60',
            '-vf', "setpts='if(eq(N,0),PTS,PTS+180/TB)'", '-vsync', '0',
            '-c:v', 'libx264', '-threads', '2', '-g', '40', '-sc_threshold', '0', '-bf', '0',
            '-c:a', 'aac', '-movflags', '+frag_keyframe+empty_moov+default_base_moof',
            '-f', 'mp4', 'pipe:1'], timeout=20)
        fix = self.inspect(source, 240000)
        self.assertEqual(fix.duration_ms, 60000)
        corrected = apply(source, fix)
        self.assertIsNone(self.inspect(corrected))

        def packets(data):
            info = subprocess.check_output([C.FFPROBE, '-v', 'error', '-of', 'json',
                                            '-show_entries', 'packet=stream_index,pts_time,size,pos',
                                            'pipe:0'], input=data, timeout=10)
            rows = json.loads(info)['packets']
            return [[row for row in rows if row['stream_index'] == i] for i in (0, 1)]

        damaged, original_audio = packets(source)
        video, audio = packets(corrected)
        self.assertGreater(float(damaged[1]['pts_time']), 180)
        self.assertEqual(len(video), 1200)
        self.assertEqual(audio, original_audio)
        for i, frame in enumerate(video):
            self.assertAlmostEqual(float(frame['pts_time']), i/20, places=5)
        for packet in video+audio:
            pos, size = int(packet['pos']), int(packet['size'])
            self.assertEqual(source[pos:pos+size], corrected[pos:pos+size])


if __name__ == '__main__':
    unittest.main()
