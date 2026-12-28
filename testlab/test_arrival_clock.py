"""Playback-only tests for bursty arrival clocks. Uses synthetic metadata and one-byte samples."""
from io import BytesIO
import json
import os
from pathlib import Path
import shlex
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from nvr import api, filmstrip
from testlab import test_playback
from testlab.test_recording_timing import apply, box, fixture

TAG = box(b'udta', box(b'meta', bytes(4)+box(b'ilst', box(b'\xa9cmt', box(
    b'data', struct.pack('>II', 1, 0)+b'VeoVeo-arr-v1')))))


def recording(*, marker=TAG, audio=True, video_burst=True, sound_burst=True, lost=None,
              missed=None, displaced=False, reverse=False, footer=True, cross=False,
              startup=None, later=False, paced=False, slow_recovery=False, extra=None,
              queued_ms=0, audio_first=0, stacked=False, implicit=None):
    """16 s, video at 20 fps and AAC-LC at 16 kHz, 8 fragments with random access."""
    def track(kind, ident, scale, description):
        header = box(b'tkhd', bytes(12)+struct.pack('>I', ident)+bytes(68))
        clock = box(b'mdhd', bytes(12)+struct.pack('>I', scale)+bytes(8))
        handler = box(b'hdlr', bytes(8)+kind+bytes(12))
        table = box(b'stsd', struct.pack('>II', 0, 1)+description)
        return box(b'trak', header+box(b'mdia', clock+handler+box(b'minf', box(b'stbl', table))))

    def descriptor(n, payload):
        return bytes([n, len(payload)])+payload

    def traf(t, stamp, samples, offset):
        hd = box(b'tfhd', struct.pack('>5I', 0x20038, t, samples[0], 1, 0))
        base = box(b'tfdt', struct.pack('>IQ', 1 << 24, stamp))
        if t == implicit and len(set(samples)) == 1:
            run = struct.pack('>4I', 0x205, len(samples), offset, 0x02000000)
            return box(b'traf', hd+base+box(b'trun', run+struct.pack('>I', 1)*len(samples)))
        run = struct.pack('>4I', 0x305, len(samples), offset, 0x02000000)
        return box(b'traf', hd+base+box(b'trun', run+b''.join(struct.pack('>II', d, 1) for d in samples)))

    tracks = track(b'vide', 1, 10000, box(b'avc1', bytes(78)))
    if audio:
        asc = descriptor(5, struct.pack('>H', 2 << 11 | 8 << 7 | 1 << 3))
        dec = descriptor(4, b'\x40'+bytes(12)+asc)
        esds = box(b'esds', bytes(4)+descriptor(3, bytes(3)+dec))
        tracks += track(b'soun', 2, 16000, box(b'mp4a', bytes(24)+struct.pack('>I', 16000 << 16)+esds))
    data = box(b'ftyp', b'iso5'+bytes(4))+box(b'moov', tracks+marker)
    video, sound = [500]*320, [1024]*250
    for t, entries, point, burst in ((1, video, 118 if cross else 96, video_burst),
                                     (2, sound, 92 if cross else 75+(14 if displaced else 0), sound_burst)):
        step = entries[0]
        if later:
            point += 120 if t == 1 else 94
        if startup:
            # The sender catches up at connection time, before the
            # deliberate hold. Keep both endpoints of this prefix.
            change = startup[t-1]
            for j in range(0, 70, 5):
                entries[j] -= change
        if burst and stacked:
            # Two separate, time-matched holds with only one release.
            n = 9 if t == 1 else 7
            entries[point] += n*(step-1)
            entries[point+2] += n*(step-1)
            delay = 13 if slow_recovery else 0
            for delta in range(1,2*n+1):
                entries[point+(-delta if reverse else 2+delta)+delay] = 1
        elif burst and queued_ms:
            n = round(queued_ms / (50 if t == 1 else 64))
            for delta in range(1, n+1):
                entries[point+(-delta if reverse else delta)+(13 if slow_recovery else 0)] = 1
            entries[point] += n*(step-1)
        elif burst and paced:
            # A TCP reader can catch up over several shorter intervals.
            # Each track keeps six original samples, with only one nearly simultaneous pair.
            ms = [225, 25, 15, 1, 8, 26] if t == 1 else [280, 39, 1, 15, 30, 19]
            entries[point:point+6] = [v*(10 if t == 1 else 16) for v in ms]
        elif burst:
            for delta in range(1, 6):
                entries[point+(-delta if reverse else delta)+(13 if slow_recovery else 0)] = 1
            entries[point] += 5*(step-1)
        if extra == t:
            # An independent, unmatched hold in the same fragment must be kept.
            entries[point-7] += 4*(step-1)
            for j in range(point-6, point-2):
                entries[j] = 1
        if missed == t:
            entries[point+7] += 5*step
        if lost == t:
            # A real missing sample with an otherwise continuous track clock.
            entries[point+9] += entries.pop(point+10)
    if audio_first:
        video[0] += audio_first*640
        sound[:0] = [1024]*audio_first
    index = {1: [], 2: []}
    vpos = apos = 0
    for i in range(8):
        video_chunk = video[i*40:(i+1)*40]
        begin = i*125//4 + (audio_first if i else 0)
        sound_chunk = sound[begin:(i+1)*125//4+audio_first] if audio else []
        def moof(offset):
            parts = traf(1, vpos, video_chunk, offset)
            if audio:
                parts += traf(2, apos, sound_chunk, offset+len(video_chunk))
            return box(b'moof', parts)
        index[1].append((vpos, len(data)))
        if audio:
            index[2].append((apos, len(data)))
        data += moof(len(moof(0))+8)+box(b'mdat', b'v'*len(video_chunk)+b'a'*len(sound_chunk))
        vpos += sum(video_chunk)
        apos += sum(sound_chunk)
    if footer:
        tables = b''
        for t, positions in index.items():
            if positions:
                entries = b''.join(struct.pack('>QQBBB', s, p, 1, 1, 1) for s, p in positions)
                tables += box(b'tfra', struct.pack('>4I', 1 << 24, t, 0, len(positions))+entries)
        data += box(b'mfra', tables)
    return data


class ArrivalClock(unittest.TestCase):
    def correction(self, data, duration=16000, playback=True):
        with tempfile.TemporaryFile() as f:
            f.write(data)
            f.seek(9)
            result = filmstrip.timing_fix(f.fileno(), duration, playback=playback)
            self.assertEqual(f.tell(), 9)
            self.assertEqual(os.pread(f.fileno(), len(data), 0), data)
            return result

    def test_implicit_durations_leave_an_unconfirmed_hold_unchanged(self):
        for track in (1, 2):
            with self.subTest(implicit=track):
                self.assertIsNone(self.correction(recording(
                    implicit=track, video_burst=track != 1, sound_burst=track != 2)))

    def test_only_annotated_playback_has_a_clock_overlay(self):
        data = recording()
        self.assertIsNone(self.correction(data, playback=False))
        result = self.correction(data)
        self.assertIsNotNone(result)
        self.assertEqual((result.duration_ms, result.shift_ms, result.rebuilt), (16000, 0, False))
        self.assertEqual(apply(data, result), recording(video_burst=False, sound_burst=False))
        self.assertIsNone(self.correction(apply(data, result)))

    def test_burst_across_keyframe_keeps_random_access_and_payload(self):
        data = recording(cross=True)
        fix = self.correction(data)
        self.assertIsNotNone(fix)
        self.assertEqual(apply(data, fix), recording(video_burst=False, sound_burst=False))

    def test_partial_catchup_on_both_tracks(self):
        for across in (True, False):
            data = recording(paced=True, cross=across)
            fix = self.correction(data)
            self.assertIsNotNone(fix)
            self.assertEqual(apply(data, fix), recording(video_burst=False, sound_burst=False))
            self.assertIsNone(self.correction(data, playback=False))
        for case in (dict(lost=1), dict(lost=2), dict(missed=1), dict(missed=2),
                     dict(displaced=True), dict(sound_burst=False), dict(video_burst=False)):
            with self.subTest(case=case):
                self.assertIsNone(self.correction(recording(paced=True, **case)))

    def test_long_repaid_burst_requires_both_clocks(self):
        reference = recording(video_burst=False, sound_burst=False)
        for delay in (800, 1150, 1310, 1640, 1860):
            for cross in (False, True):
                with self.subTest(delay=delay, cross=cross):
                    data = recording(queued_ms=delay, cross=cross)
                    self.assertIsNone(self.correction(data, playback=False))
                    self.assertEqual(apply(data, self.correction(data)), reference)
        for other in (dict(lost=1), dict(lost=2), dict(missed=1), dict(missed=2),
                      dict(extra=1), dict(extra=2), dict(audio=False), dict(sound_burst=False),
                      dict(marker=b''), dict(slow_recovery=True), dict(displaced=True),
                      dict(reverse=True)):
            with self.subTest(**other):
                self.assertIsNone(self.correction(recording(queued_ms=1640, **other)))
        self.assertIsNone(self.correction(recording(queued_ms=2300)))

    def test_two_overlapping_holds_share_the_same_recovery_on_both_clocks(self):
        healthy = recording(video_burst=False, sound_burst=False)
        for cross in (False, True):
            source = recording(stacked=True, cross=cross)
            self.assertIsNone(self.correction(source, playback=False))
            self.assertEqual(apply(source, self.correction(source)), healthy)
        for other in (dict(lost=1), dict(lost=2), dict(missed=1), dict(missed=2),
                      dict(extra=1), dict(extra=2), dict(audio=False), dict(sound_burst=False),
                      dict(video_burst=False), dict(marker=b''), dict(displaced=True),
                      dict(slow_recovery=True), dict(reverse=True), dict(footer=False)):
            with self.subTest(**other):
                self.assertIsNone(self.correction(recording(stacked=True, **other)))

    def test_eight_second_window_uses_sample_count_at_the_rounding_edge(self):
        # Four groups align on the last one. Several milliseconds of jitter
        # in the last packet must not invalidate the whole eight seconds.
        def timeline(n, step, hold, count, bias):
            durations = [step]*n
            durations[hold] += count*(step-1)
            durations[hold+1:hold+1+count] = [1]*count
            durations[-1] += bias
            return (0, 0, 0, durations)

        def closed(v=160, a=125, vo=30, ao=60):
            groups = [(timeline(v, 500, 38, 33, vo), timeline(a, 1024, 30, 26, ao))]
            return filmstrip._closed_burst(groups, (10000, 16000), (500, 1024))

        self.assertTrue(closed())
        self.assertTrue(closed(vo=-30, ao=-60))
        self.assertFalse(closed(v=161))
        self.assertFalse(closed(a=126))
        self.assertFalse(closed(vo=301))
        self.assertFalse(closed(ao=615))

    def test_distant_catchup_or_unmatched_hold_is_preserved(self):
        for case in (dict(slow_recovery=True), dict(extra=1), dict(extra=2)):
            with self.subTest(case=case):
                self.assertIsNone(self.correction(recording(**case)))

    def test_actual_loss_or_ambiguous_evidence_is_left_alone(self):
        for options in (dict(marker=b''), dict(marker=TAG[:-1]+b'2'), dict(audio=False),
                        dict(sound_burst=False), dict(video_burst=False), dict(displaced=True),
                        dict(reverse=True), dict(lost=1), dict(lost=2), dict(missed=1),
                        dict(missed=2), dict(footer=False)):
            with self.subTest(options=options):
                self.assertIsNone(self.correction(recording(**options)))
        self.assertIsNone(self.correction(recording(), 17000))
        self.assertIsNone(self.correction(recording()[:-4]))

    def test_earlier_startup_compression_does_not_hide_a_later_confirmed_burst(self):
        # 280 ms caught up on each clock. The first two groups are
        # not a hold. They must remain byte-for-byte identical.
        options = dict(startup=(200, 320), later=True)
        exact = recording(**options, video_burst=False, sound_burst=False)
        source = recording(**options)
        fix = self.correction(source, 15720)
        self.assertIsNotNone(fix)
        self.assertEqual(apply(source, fix), exact)
        self.assertIsNone(self.correction(exact, 15720))
        self.assertIsNone(self.correction(source, 15720, playback=False))
        for more in (dict(lost=1), dict(lost=2), dict(audio=False), dict(missed=1),
                     dict(sound_burst=False), dict(displaced=True), dict(marker=b'')):
            with self.subTest(more=more):
                self.assertIsNone(self.correction(recording(**options, **more), 15720))

    def test_sound_before_first_keyframe_and_a_later_repaid_burst(self):
        # The first picture has to wait for a random access point. The
        # audio has 24 extra real samples. Neither of these may move.
        options = dict(startup=(200,320), later=True, audio_first=24)
        exact = recording(**options, video_burst=False, sound_burst=False)
        data = recording(**options)
        fix = self.correction(data, 17256)
        self.assertIsNotNone(fix)
        self.assertEqual(apply(data, fix), exact)
        self.assertIsNone(self.correction(data, 17256, playback=False))
        for item in (dict(sound_burst=False), dict(lost=1), dict(missed=2),
                     dict(audio=False), dict(marker=b''), dict(startup=(200,200))):
            with self.subTest(item=item):
                self.assertIsNone(self.correction(recording(**(options|item)), 17256))

    def test_uneven_or_longer_startup_clock_is_not_retimed(self):
        for compression, ms in [((0, 80), 15965), ((50, 0), 15965),
                                ((-200, -320), 16280), ((350, 560), 15510)]:
            with self.subTest(compression=compression):
                self.assertIsNone(self.correction(recording(startup=compression, later=True), ms))

    def test_clock_marker_does_not_override_proven_leading_shift(self):
        src = fixture(footer=False)
        pos = src.index(b'moov')-4
        n, = struct.unpack_from('>I', src, pos)
        data = src[:pos]+box(b'moov', src[pos+8:pos+n]+TAG)+src[pos+n:]
        old = self.correction(data, 60000, False)
        self.assertIsNotNone(old)
        self.assertGreater(old.shift_ms, 1000)
        self.assertEqual(self.correction(data, 60000), old)

    def test_hover_activity_and_review_clip_share_one_clock_without_retiming_source(self):
        viewer = test_playback.PlaybackTests()
        self.addCleanup(viewer.doCleanups)
        viewer.setUp()
        original = recording(cross=True)
        expected = recording(video_burst=False, sound_burst=False)
        path = viewer.index(data=original, duration=16000)
        row, sample = filmstrip._segment('east', viewer.start+6300)
        saved = path.stat()
        calls = []

        def remux(cmd, **kw):
            manifest = Path(cmd[cmd.index('-i')+1]).read_text().splitlines()
            source = Path(shlex.split(manifest[0])[1])
            calls.append(source.read_bytes())
            Path(cmd[-1]).write_bytes(calls[-1])
            return api.subprocess.CompletedProcess(cmd, 0)

        def clip(query, authenticated=True):
            req = object.__new__(api.Handler)
            req.command = 'GET'
            req.path = '/api/clip.mp4?cam=east&dur=16000&start=' + str(viewer.start) + query
            req.headers = {'Cookie': viewer.cookie} if authenticated else {}
            req.wfile = BytesIO()
            req.send_response = lambda code: setattr(req, 'code', code)
            req.send_header = lambda *args: None
            req.end_headers = lambda: None
            req.do_GET()
            return req.code, req.wfile.getvalue()

        def frame(fd, offset):
            self.assertEqual(offset, sample-viewer.start)
            self.assertEqual(os.pread(fd, len(expected), 0), expected)
            return b'preview'

        with patch.object(api.subprocess, 'run', remux):
            self.assertEqual(clip('&clock=review', False)[0], 401)
            self.assertEqual(clip('&download=1'), (200, original))
            self.assertEqual(clip('&clock=review'), (200, expected))
            self.assertEqual(clip('&clock=review&download=1'), (200, expected))
            self.assertEqual(clip(''), (200, original))
            self.assertEqual(calls, [original, expected])
        with patch.object(filmstrip, '_decode', frame), patch.object(filmstrip, '_next_start', 0), \
                patch.dict(filmstrip._cache, clear=True):
            self.assertEqual(filmstrip._frame(row, sample), b'preview')
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(path.stat().st_mtime_ns, saved.st_mtime_ns)
        self.assertFalse(viewer.db.execute('SELECT * FROM segment_readers').fetchall())

    @unittest.skipUnless(shutil.which(api.C.FFMPEG) and shutil.which(api.C.FFPROBE), 'requires FFmpeg')
    def test_h264_aac_review_mirrors_the_wall_at_a_repaid_hold(self):
        viewer = test_playback.PlaybackTests()
        self.addCleanup(viewer.doCleanups)
        viewer.setUp()
        root = Path(api.C.DATA_DIR)
        good, uneven = root/'good.mp4', root/'burst.mp4'
        cmd = [api.C.FFMPEG, '-nostdin', '-v', 'error']
        subprocess.run(cmd+['-f', 'lavfi', '-i', 'testsrc2=size=128x72:rate=20:duration=16',
                            '-f', 'lavfi', '-i', 'aevalsrc=0.15*sin(2*PI*(500+t*50)*t):s=16000:d=15.936',
                            '-c:v', 'libx264', '-threads', '1', '-g', '40', '-sc_threshold', '0',
                            '-bf', '0', '-af', 'asetpts=PTS+1024', '-c:a', 'aac', str(good)],
                       check=True, timeout=15)

        def burst(n):
            return f"setts=ts='if(between(N,{n+1},{n+5}),PTS+({n+6}-N)*(DURATION-1),PTS)'"

        # The same H.264 and AAC access units. At 4.800 s each clock holds
        # for 6 packets, then the 5 queued samples arrive one tick apart.
        subprocess.run(cmd+['-i', str(good), '-c', 'copy', '-bsf:v', burst(96), '-bsf:a', burst(75),
                            '-metadata', 'comment=VeoVeo-arr-v1', '-movflags',
                            '+frag_keyframe+empty_moov+default_base_moof', str(uneven)], check=True, timeout=15)
        src = uneven.read_bytes()
        path = viewer.index(data=src, duration=16000)
        wall = root/'wall.mp4'
        code, content, _ = viewer.request(media=True)
        self.assertEqual(code, 200)
        wall.write_bytes(content)
        self.assertNotEqual(content, src)
        offset = viewer.start+3000
        archived = api.build_clip('east', offset, 5000)
        aligned = api.build_clip('east', offset, 5000, playback=True)
        self.assertTrue(archived and aligned and archived != aligned)

        def packets(source, stream):
            out = subprocess.check_output([api.C.FFPROBE, '-v', 'error', '-select_streams', stream,
                    '-show_packets', '-show_entries', 'packet=pts_time,data_hash',
                    '-show_data_hash', 'sha256', '-of', 'json', str(source)], timeout=10)
            return {p['data_hash']: float(p['pts_time']) for p in json.loads(out)['packets']}

        for kind, expected in [('v', 39), ('a', 31)]:
            refs = packets(good, kind)
            original = packets(archived, kind)
            review = packets(aligned, kind)
            rendered = packets(wall, kind)
            # Concatenation may prepend H.264 parameter sets to each IDR.
            # Compare every packet strictly between the two keyframes.
            focus = {key: t for key, t in refs.items() if 4 < t < 6}
            self.assertEqual(len(focus), expected)
            for key, t in focus.items():
                self.assertAlmostEqual(rendered[key], t, delta=.002)
                self.assertAlmostEqual(review[key]+3, t, delta=.002)
            self.assertGreater(max(abs(original[k]+3-t) for k, t in focus.items()), .225)
        self.assertEqual(path.read_bytes(), src)

    def test_playback_ranges_do_not_pollute_export_or_rewrite_disk(self):
        viewer = test_playback.PlaybackTests()
        self.addCleanup(viewer.doCleanups)
        viewer.setUp()
        original = recording(cross=True)
        expected = recording(video_burst=False, sound_burst=False)
        path = viewer.index(data=original, duration=16000)
        with path.open('rb') as f:
            self.assertIsNone(api._timing(f.fileno(), 16000))
            fix = api._timing(f.fileno(), 16000, playback=True)
            self.assertIsNotNone(fix)
            first, last = fix.patches[0][0]+1, fix.patches[-1][0]+3
            code, body, _ = viewer.request(media=True, rng=f'bytes={first}-{last}')
            self.assertEqual(code, 206)
            self.assertEqual(body, expected[first:last+1])
            self.assertEqual(viewer.request(media=True)[:2], (200, expected))
            self.assertIsNone(api._timing(f.fileno(), 16000))
        self.assertEqual(path.read_bytes(), original)
