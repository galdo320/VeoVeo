"""Closed-file timestamps from a single live writer, without camera access."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from nvr import common as C, frame_time, live_tap, record, storage
from testlab import test_playback


class FrameTime(unittest.TestCase):
    @staticmethod
    def _idr_pair(payload):
        # These helpers only inspect TS payloads and length-prefixed AVC data.
        # Stuff a distinct following unit so the digest can't silently straddle it.
        following = b'\x06' + b'\x9a'*600
        avc = len(payload).to_bytes(4, 'big') + payload + len(following).to_bytes(4, 'big') + following
        raw = b'\x00\x00\x01' + payload + b'\x00\x00\x00\x01' + following
        packets = b''.join(b'\x47\x01\x00\x10' + raw[i:i+184].ljust(184,b'\xff')
                           for i in range(0,len(raw),184))
        return frame_time.picture_id(bytes(376)+packets), frame_time._mp4_id(avc,len(avc))

    def test_different_pictures_with_a_shared_top_edge(self):
        # The first macroblocks are often static. The clock must not require
        # the moving subject to be in the first 128 bytes.
        frames = []
        for i in range(30):
            payload = b'\x65' + b'@'*380 + bytes([20+i]) + b'Q'*1100
            key, stored = self._idr_pair(payload)
            self.assertIsNotNone(stored)
            self.assertEqual(key,stored)
            frames.append((key,2000*i))
        self.assertEqual(len({k for k,_ in frames}),30)
        live = [(k,1700000000000+pts) for k,pts in frames]
        self.assertEqual(frame_time.estimate(live,frames,1700000000450,60000,1700000060200),
                         1700000000000)
        # Actual duplicate pictures are still ambiguous.
        same = [(frames[0][0],t) for _,t in frames]
        self.assertIsNone(frame_time.estimate([(k,1700000000000+t) for k,t in same],
                                              same,1700000000450,60000,1700000060200))

    def test_small_first_slice_and_incomplete_sample(self):
        for size in (128,180,256,511,512,800):
            with self.subTest(size=size):
                live, recorded = self._idr_pair(b'\x65'+b'A'*(size-1))
                self.assertIsNotNone(recorded)
                self.assertEqual(live,recorded)
        self.assertEqual(self._idr_pair(b'\x65'+b'A'*126),(None,None))

    def test_tap_discards_a_stale_or_unsafe_partial_prefix(self):
        tap = live_tap.LiveTap()
        sample = b'x'*564
        with patch.object(frame_time,'picture_id',return_value=b'k') as identify:
            tap.remember_picture(sample,b'',10,False)
            tap.remember_picture(None,b'x'*3000,11,False)
            self.assertIsNone(tap.stamp_prefix)
            tap.remember_picture(sample,b'',12,False)
            tap.remember_picture(None,b'x'*3000,12.1,True)
            self.assertIsNone(tap.stamp_prefix)
            self.assertFalse(tap.arrivals)
            identify.assert_not_called()

    def test_index_accepts_redundant_composition_offsets_only_in_decode_order(self):
        # Some writers include a composition column even with no B frames.
        # Only use it to date a fragment whose first picture starts on time.
        import struct
        from nvr import filmstrip
        def box(name, data):
            return struct.pack('>I4s', len(data)+8, name) + data
        def fragment(a,b,version=0):
            header = box(b'tfhd',struct.pack('>IIIII',0x20038,1,7500,1000,0))
            stamp = box(b'tfdt',struct.pack('>IQ',0x1000000,90000))
            run = struct.pack('>IIII',0xb05|version,2,200,0)
            run += struct.pack('>IIIIII',7500,1000,a,7500,1200,b)
            return header+stamp+box(b'trun',run)
        good=fragment(0,5319)
        # The clock-repair path must still reject every composition table.
        with self.assertRaises(ValueError):
            filmstrip._run(good,0)
        self.assertEqual(filmstrip._run(good,0,match_picture=True)[:5],
                         (1,90000,[7500,7500],200,2200))
        for a,b,version in ((1,0,0),(0,7500,0),(0,0xffffffff,0),(0,0,0x01000000)):
            with self.assertRaises(ValueError):
                filmstrip._run(fragment(a,b,version),0,match_picture=True)

    def test_two_clocks_and_conservative_fallback(self):
        nominal = 1700000000000
        stamps = [(str(i),i*2000) for i in range(30)]
        live = [(key, nominal+t-round(t*.003)) for key,t in stamps]
        def estimate(samples, frames=stamps, end=nominal+60300, label=nominal+1900):
            return frame_time.estimate(samples,frames,label,60000,end)
        self.assertEqual(estimate(live),nominal-90)
        # A single burst should not move the entire segment.
        noisy = live[:12]+[('12',nominal+25800)]+live[13:]
        self.assertAlmostEqual(estimate(noisy),nominal-90,delta=6)
        self.assertIsNone(estimate(live[:9]))
        self.assertIsNone(estimate(live[12:]))
        self.assertIsNone(estimate(live*2))
        self.assertIsNone(estimate(live,stamps*2))
        self.assertIsNone(estimate(live,[(str(i+100),t) for i,(_,t) in enumerate(stamps)]))
        self.assertIsNone(estimate(live,end=nominal+65500))
        self.assertIsNone(estimate(live,label=nominal+5900))
        self.assertIsNone(estimate(live[:16]+[(k,t+1000) for k,t in live[16:]]))
        self.assertIsNone(estimate([(k,t+1200) for k,t in live]))

    def test_ignore_incomplete_video_and_non_picture_headers(self):
        for data in (bytes(10), b'\x47'*564, b'\x00\x00\x01\x65', bytes(2048),
                     b'\0\0\x02\x01\x67'+b'\xff'*715):
            self.assertIsNone(frame_time.picture_id(data))
            self.assertIsNone(frame_time._mp4_id(data,len(data)))
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/'bad.mp4'
            p.write_bytes(b'bad')
            self.assertIsNone(frame_time.matched_start(p,p.stat(),[(b'empty',1200)]*8,22,60000))

    @unittest.skipUnless(shutil.which(C.FFMPEG) and shutil.which(C.FFPROBE), 'requires FFmpeg')
    def test_match_ts_and_mp4_when_fifo_reads_split_packets_and_writer_waits_for_audio(self):
        viewer = test_playback.PlaybackTests()
        self.addCleanup(viewer.doCleanups)
        viewer.setUp()
        base = viewer.start
        folder = viewer.root/'east'/'2023-11-15'/'02'
        folder.mkdir(parents=True,exist_ok=True)
        ident = 'f'*16
        path = folder/f'{base+3300}-{ident}-00000001.mp4'
        subprocess.run([C.FFMPEG,'-nostdin','-v','error','-f','lavfi','-i',
                        'testsrc2=size=128x72:rate=20:duration=20','-f','lavfi','-i',
                        'sine=sample_rate=16000:duration=20','-vf','noise=alls=25:allf=t',
                        '-c:v','libx264','-threads','2',
                        '-g','40','-sc_threshold','0','-bf','0','-c:a','aac','-af','asetpts=PTS+0.064/TB',
                        '-movflags','+frag_keyframe+empty_moov+default_base_moof',str(path)],
                       timeout=20,check=True)
        original = path.read_bytes()
        wire = subprocess.check_output([C.FFMPEG,'-nostdin','-v','error','-i',str(path),
                        '-map','0:v:0','-map','0:a:0','-c','copy',
                        '-bsf:v','h264_mp4toannexb,dump_extra=freq=keyframe',
                        '-mpegts_flags','+pat_pmt_at_frames','-f','mpegts','pipe:1'],timeout=15)
        tap = live_tap.LiveTap()
        with patch.object(C,'now_ms',side_effect=(base+2000*i for i in range(12))):
            for offset in range(0,len(wire),509):
                tap.forward(wire[offset:offset+509])
        self.assertGreaterEqual(len(tap.arrivals),8)
        self.assertTrue(all(len(token)==32 for token,_ in tap.arrivals))
        # High-bitrate groups are too large to use as a join buffer. The
        # clock still has the same bounded prefix, even with split reads.
        large = live_tap.LiveTap()
        with patch.object(live_tap,'MAX_GOP',2048), patch.object(
                C,'now_ms',side_effect=(base+2000*i for i in range(12))):
            for offset in range(0,len(wire),377):
                large.forward(wire[offset:offset+377])
        self.assertFalse(large.gop)
        self.assertEqual(large.arrivals,tap.arrivals)
        self.assertIsNone(large.stamp_prefix)
        delay = (base+20500)*1000000
        os.utime(path,ns=(delay,delay))
        self.assertEqual(frame_time.matched_start(path,path.stat(),list(tap.arrivals),base+3300,20000),base)
        with patch.object(record,'_arrivals',{('east',ident):tap.arrivals}):
            record.Indexer().index_one({'id':'east'},path)
        result = viewer.db.execute('SELECT start_ms,dur_ms FROM segments WHERE path=?',(str(path),)).fetchone()
        self.assertEqual(tuple(result),(base,20000))
        self.assertEqual(path.read_bytes(),original)
        self.assertEqual(path.stat().st_mtime_ns,delay)
        # The last segment can be indexed after the writer disconnects.
        closed = 'd'*16
        last = folder/f'{base+63300}-{closed}-00000001.mp4'
        last.write_bytes(original)
        stamp = delay + 60000*1000000
        os.utime(last,ns=(stamp,stamp))
        samples = [(token,ms+60000) for token,ms in tap.arrivals]
        key = ('east',closed)
        with patch.object(record,'_arrivals',{key:samples}), patch.object(record,'_recent_arrivals',{}):
            with record._writers_lock:
                record._retire_arrivals(key)
            record.Indexer().index_one({'id':'east'},last)
        result = viewer.db.execute('SELECT start_ms,dur_ms FROM segments WHERE path=?',(str(last),)).fetchone()
        self.assertEqual(tuple(result),(base+60000,20000))
        self.assertEqual(last.read_bytes(),original)
        self.assertEqual(last.stat().st_mtime_ns,stamp)
        # Another writer using the same camera must not inherit this match.
        other = folder/f'{base+40000}-{"b"*16}-00000000.mp4'
        other.write_bytes(original)
        with patch.object(record,'_arrivals',{('east',ident):tap.arrivals}):
            with patch.object(frame_time,'matched_start') as spy:
                record.Indexer().index_one({'id':'east'},other)
                spy.assert_not_called()


if __name__ == '__main__':
    unittest.main()
