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

    @staticmethod
    def _pes(body, first=14, declared=True, extra=0):
        # One PES, TS adaptation stuffing (never payload padding), optional PTS.
        size=(len(body)+8+extra if declared else 0).to_bytes(2,'big')
        raw=b'\0\0\1\xe0'+size+b'\x80\x80\x05\x21\0\1\0\1'+body
        out=bytearray()
        for i in range(0,len(raw),184):
            part=raw[i:i+184]
            pad=184-len(part)
            out += bytes((0x47,0x41 if i==0 else 1,0,(48 if pad else 16)+((first+i//184)&15)))
            if pad:
                out += bytes((pad-1,)) + bytes(pad-1)
            out += part
        return bytes(out)

    def test_short_idr_at_confirmed_end_of_pes(self):
        head=bytes(376)
        for size in (127,128,144,166,167,182,260,511,512,513):
            payload=b'\x65'+b'w'*(size-1)
            stored=self._idr_pair(payload)[1]
            for declared in (True,False):
                with self.subTest(size=size,declared=declared):
                    pes=self._pes(b'\0\0\1'+payload,declared=declared)
                    next_pes=self._pes(b'\0\0\1\x41next',first=14+len(pes)//188)
                    end=head+pes+next_pes
                    self.assertEqual(frame_time.picture_id(end),stored)
                    self.assertEqual(frame_time.picture_id(head+pes),
                                     stored if declared or size>=512 else None)
                    tap=live_tap.LiveTap()
                    tap.remember_picture(end[:564],b'',1,False)
                    tap.remember_picture(None,end[564:].ljust(frame_time.PREFIX_BYTES,b'\x47'),1.08,False)
                    self.assertEqual([k for k,_ in tap.arrivals],[stored] if stored else [])

    def test_short_idr_needs_complete_transport(self):
        raw=b'\0\0\1\x65'+b'x'*417
        head=bytes(376)
        pes=self._pes(raw,declared=False)
        more=self._pes(b'\0\0\1\x41next',first=1)
        for group in (pes[:-188],pes+more[:93],pes+more[:5]+b'\0'*183,
                      pes[:188]+pes[376:]+more,pes+self._pes(b'x',first=2),
                      self._pes(raw,extra=20)+more,self._pes(raw,extra=-10)+more):
            self.assertIsNone(frame_time.picture_id(head+group))
        # An inspection cutoff is never the end of a slice.
        raw=b'\0\0\1\x06'+b'z'*1342+b'\0\0\1\x65'+b'x'*842
        self.assertIsNone(frame_time.picture_id(head+self._pes(raw)))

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

    def test_other_minutes_cannot_disqualify_a_unique_input_clock(self):
        # Four minutes of arrivals, with a source repeating after 144 s.
        # The previous occurrence is wholly outside this movie.
        base=1798457000000
        live=[(k%144,base+1000*k) for k in range(240)]
        frames=[((k+180)%144,1000*k) for k in range(60)]
        start=base+180000
        def estimate(data, label=start+1100):
            return frame_time.estimate(data,frames,label,60000,start+60400,ingress=True)
        self.assertEqual(estimate(live),start)
        self.assertEqual(estimate(live,label=start-5400),start)
        self.assertIsNone(estimate(live[:144]))
        # Ambiguous inside the file or its boundary guard is still unsafe.
        self.assertIsNone(estimate(live+live[-60:]))
        self.assertIsNone(estimate(live+[(key,start-1500+ms//100)for key,ms in frames]))
        self.assertIsNone(estimate(live+[(key,start+61000+ms//100)for key,ms in frames]))

    def test_short_restart_fragments_require_consistent_input_clock_evidence(self):
        base=1798457000000
        frames=[(b'a',0),(b'b',1000),(b'c',2000)]
        keys=[(k,base+t) for k,t in frames]
        def estimate(samples=keys, video=frames, duration=2950, tail=5, input_clock=True, label=460):
            return frame_time.estimate(samples,video,base+label,duration,
                                       base+duration+tail,ingress=input_clock)
        self.assertEqual(estimate(),base)
        self.assertEqual(estimate(keys[:2],frames[:2],1900),base)
        self.assertEqual(estimate(keys[:1],frames[:1],1200),base)
        self.assertIsNone(estimate(keys[:1],frames[:1],1200,230))
        self.assertIsNone(estimate(keys[:1],frames[:1],4800))
        self.assertIsNone(estimate(keys[:1],frames[:1],1200,label=2800))
        self.assertIsNone(estimate(input_clock=False))
        self.assertIsNone(estimate(keys+keys[:1]))
        self.assertIsNone(estimate(keys[1:]))
        self.assertIsNone(estimate(keys[:2]+[(b'c',base+2200)]))
        self.assertIsNone(estimate(keys[1:],frames[1:]))
        self.assertIsNone(estimate(duration=19000))
        self.assertIsNone(estimate(tail=-220))
        self.assertIsNone(estimate(label=6000))

    @staticmethod
    def _minute(clock, number, offsets, *, shift=0, length=60000):
        label=1798457000000+number*60000+shift
        frames=[(i,i*2000) for i in range(len(offsets))]
        live=[(k,label+pts+offsets[k]) for k,pts in frames]
        link=clock.follow(number,label,length)
        at=frame_time.estimate(live,frames,label,length,label+length+offsets[-1]+40,
                               ingress=True,phase=link)
        if link and link.measured is not None:
            clock.last=link
            if link.last is not None:
                raise AssertionError('retained a chain of segments')
        return None if at is None else at-label

    def test_short_regular_files_share_the_confirmed_input_clock(self):
        clock=frame_time.SourceClock()
        label=1798457000000
        # Every IDR matches, including the first and the last in each file.
        # A camera adds a queue for two complete files, then repays it.
        for i,delay in enumerate([0,0,390,390,0]):
            base=label+i*4000
            frames=[(2*i,0),(2*i+1,2000)]
            live=[(key,base+t-340+delay) for key,t in frames]
            link=clock.follow(i,base,4000)
            start=frame_time.estimate(live,frames,base,4000,base+4000-300+delay,
                                      ingress=True,phase=link)
            if link.measured is not None:
                clock.last=link
            self.assertEqual(start,base-340)

    def test_repeated_slice_requires_a_unique_leading_picture_and_an_independent_close(self):
        start=1798457000000
        frames=[(b'a',0),(b'b',2000)]
        live=[(b'a',start),(b'b',start-2000),(b'b',start+2000)]
        def run(arrivals,stored=frames,tail=40):
            return frame_time.estimate(arrivals,stored,start+350,4000,start+4000+tail,ingress=True)
        self.assertEqual(run(live),start)
        self.assertIsNone(run(live+[(b'a',start-4000)]))
        self.assertIsNone(run(live+[(b'b',start+2020)]))
        self.assertIsNone(run(live+[(b'b',start+2400)]))
        self.assertIsNone(run(live[:2]))
        self.assertIsNone(run(live,tail=300))
        self.assertIsNone(run(live,[(b'a',0),(b'a',2000)]))
        self.assertIsNone(run(live,[(b'a',0),(b'b',1500)]))

    def test_static_input_acquires_a_clock_without_an_isolated_jump(self):
        base=1798457000000
        clock=frame_time.SourceClock()
        frames=[(b'a',0),(b'b',2000)]
        last=None
        for n in range(23):
            original=base+n*4000
            phase=clock.follow(n,original,4000)
            anchor=original-340
            live=[(b'a',anchor),(b'b',anchor+2000)]
            if n!=9:
                live.insert(0,(b'b',anchor-2000))
            if n<3:
                live.append((b'a',anchor-4000))
            stamp=frame_time.estimate(live,frames,original,4000,anchor+4040,
                                      ingress=True,phase=phase)
            if n<3:
                self.assertIsNone(stamp)
            else:
                self.assertEqual(stamp,anchor)
            chosen=phase.place(original,stamp) if stamp is not None else original
            if last is not None:
                self.assertLessEqual(abs(chosen-last-4000),40)
            clock.committed(phase,original,chosen)
            last=chosen
        self.assertEqual(last,anchor)
        self.assertIsNone(clock.follow(n+2,original+8000,4000).applied)
        self.assertIsNone(clock.follow(n+1,original+4010,4000).applied)
        self.assertIsNone(frame_time.SourceClock().follow(n+1,original+4000,4000).applied)

    def test_one_doubtful_short_file_keeps_a_corroborated_position(self):
        start=1798457000000
        frames=[(b'a',0),(b'b',2000)]
        def confirm(clock, n):
            t=start+4000*n
            phase=clock.follow(n,t+396,4000)
            stamp=frame_time.estimate([(k,t+pts)for k,pts in frames],frames,t+396,4000,t+4040,
                                      ingress=True,phase=phase)
            self.assertEqual(stamp,t)
            clock.committed(phase,t+396,stamp)
        def one(clock, n, extra=(), tail=40, late=0, miss=None, shift=0):
            t=start+4000*n
            live=[(k,t+pts+(late if pts else 0)) for k,pts in frames if k!=miss]
            live.extend((k,t+pts) for k,pts in extra)
            original=t+396+shift
            phase=clock.follow(n,original,4000)
            stamp=frame_time.estimate(live,frames,original,4000,t+4000+tail,
                                      ingress=True,phase=phase)
            self.assertIsNone(phase.measured)
            clock.committed(phase,original,stamp or original)
            return stamp
        # A rolling input buffer may still include a copy of the first
        # picture many files back. It cannot belong to this fragment.
        remote=[(b'a',-16000),(b'b',-14000)]
        later=[(b'b',-2000)]
        both=later+[(b'a',-4000)]
        for args in (dict(extra=later,tail=240),dict(extra=both),
                     dict(extra=later,late=120),dict(miss=b'b'),dict(miss=b'a'),
                     dict(extra=remote+later,tail=240),dict(extra=remote,miss=b'b'),
                     dict(extra=remote+later,late=120),dict(extra=remote,miss=b'a'),
                     dict(extra=later,miss=b'b')):
            with self.subTest(**args):
                clock=frame_time.SourceClock()
                confirm(clock,0)
                confirm(clock,1)
                self.assertEqual(one(clock,2,**args),start+8000)
                # One ambiguous segment cannot vouch for the next one.
                self.assertIsNone(one(clock,3,**args))
        for args in (dict(extra=both,tail=400),dict(extra=later,tail=1300),
                     dict(extra=[(b'a',-8000)],miss=b'b'),
                     dict(extra=[(b'a',-9500)],miss=b'b'),
                     dict(extra=[(b'b',500)],miss=b'b'),
                     dict(extra=[(b'b',6000)],miss=b'b'),
                     dict(extra=later,miss=b'b',tail=240),
                     dict(extra=both,shift=50),dict(extra=both,late=405),
                     dict(extra=both+[(b'a',50)]),dict(extra=later,late=-270)):
            with self.subTest(**args):
                clock=frame_time.SourceClock()
                confirm(clock,0)
                confirm(clock,1)
                self.assertIsNone(one(clock,2,**args))
        clock=frame_time.SourceClock()
        confirm(clock,0)
        self.assertIsNone(one(clock,1,extra=both))
        confirm(clock,2)
        confirm(clock,3)
        self.assertIsNone(one(clock,5,extra=both))

    def test_delayed_leading_idr_followed_by_a_repeated_slice(self):
        # In a four-second file the opening picture was delayed by a
        # scheduler pause. The next IDR, also seen in two previous files,
        # was on time. Falling back to the label opened a false 318 ms gap.
        base=1798457000000
        frames=[(b'a',0),(b'b',2000)]
        def probe(late=124, second=-3, close=41, *, omit=False, repeat=False,
                  history=2, extra=False, renumber=False, shift=0, prev_close=40):
            clock=frame_time.SourceClock()
            for n in range(history):
                label=base+n*4000
                phase=clock.follow(n,label,4000)
                t=label-318
                stamp=frame_time.estimate([(k,t+p) for k,p in frames],frames,label,4000,t+4000+prev_close,
                                          ingress=True,phase=phase)
                self.assertEqual(stamp,t)
                clock.committed(phase,label,phase.place(label,stamp))
            label=base+history*4000+shift
            t=label-318
            samples=[(b'b',t-5993),(b'b',t-1985),(b'a',t+late)]
            if repeat:samples.insert(0,(b'a',t-4000))
            if not omit:samples.append((b'b',t+2000+second))
            if extra:samples.append((b'b',t+2010))
            phase=clock.follow(history+int(renumber),label,4000)
            stamp=frame_time.estimate(samples,frames,label,4000,t+4000+close,
                                      ingress=True,phase=phase)
            self.assertIsNone(phase.measured)
            if stamp is not None:
                self.assertEqual(phase.place(label,stamp),t)
                clock.committed(phase,label,stamp)
                self.assertIsNone(clock.follow(history+1,label+4000,4000).last)
            return stamp
        for delay in (86,107,113,124,150):
            with self.subTest(delay=delay):
                self.assertEqual(probe(late=delay),base+8000-318)
        self.assertEqual(probe(late=496,prev_close=531),base+8000-318)
        self.assertIsNone(probe(late=496,prev_close=300))
        self.assertIsNone(probe(late=496,prev_close=531,extra=True))
        for opts in (dict(omit=True),dict(repeat=True),dict(extra=True),dict(history=1),
                     dict(close=220),dict(late=151),dict(late=-125),dict(second=-104),
                     dict(renumber=True),dict(shift=7)):
            with self.subTest(**opts):
                self.assertIsNone(probe(**opts))

    def test_one_late_idr_straddling_two_short_files(self):
        # A delayed keyframe can hold the previous file open and arrive
        # late in the next. Neither event is a new source clock.
        base=1798457000000
        frames=[(b'a',0),(b'b',2000)]
        def probe(*, lead=194, close=207, second=13, tail=64, skip=0, drift=0,
                  extra=(), old_extra=(), drop=False, reset=False, late_end=0):
            clock=frame_time.SourceClock()
            for n in range(2):
                t=base+n*4000
                phase=clock.follow(n,t+385,4000)
                stamp=frame_time.estimate([(k,t+p) for k,p in frames],frames,t+385,4000,
                                          t+4040,ingress=True,phase=phase)
                clock.committed(phase,t+385,stamp)
            t=base+8000
            prior=[(b'b',t-2000),(b'a',t+2)]
            if not drop:
                prior.append((b'b',t+2008+late_end))
            prior.extend((k,t+p) for k,p in old_extra)
            phase=clock.follow(2,t+385,4000)
            stamp=frame_time.estimate(prior,frames,t+385,4000,t+4000+close,
                                      ingress=True,phase=phase)
            self.assertIsNone(phase.measured)
            clock.committed(phase,t+385,stamp or t+385)
            if reset:
                clock=frame_time.SourceClock()
            t+=4000+drift
            next_file=[(b'b',t-5992),(b'b',t-1992),(b'a',t+lead),(b'b',t+2000+second)]
            next_file.extend((k,t+p) for k,p in extra)
            phase=clock.follow(3+skip,t+385,4000)
            stamp=frame_time.estimate(next_file,frames,t+385,4000,t+4000+tail,
                                      ingress=True,phase=phase)
            self.assertIsNone(phase.measured)
            if stamp is not None:
                self.assertEqual(phase.place(t+385,stamp),t)
                clock.committed(phase,t+385,stamp)
                phase=clock.follow(4,t+4385,4000)
                third=[(k,v+4000) for k,v in next_file]
                self.assertIsNone(frame_time.estimate(third,frames,t+4385,4000,t+8040,
                                                      ingress=True,phase=phase))
            return stamp
        for lead,close in ((194,207),(140,213),(172,196),(498,541)):
            self.assertEqual(probe(lead=lead,close=close),base+12000)
        for opts in (dict(skip=1),dict(drift=4),dict(reset=True),dict(drop=True),
                     dict(old_extra=[(b'a',-4000)]),dict(old_extra=[(b'b',2100)]),
                     dict(extra=[(b'a',-4000)]),dict(extra=[(b'b',2040)]),
                     dict(close=300),dict(lead=223,close=190),dict(second=-95),
                     dict(late_end=120),dict(tail=240),dict(lead=510,close=620)):
            with self.subTest(**opts):
                self.assertIsNone(probe(**opts))

    def test_adjacent_short_files_require_observed_packet_and_close_evidence(self):
        base=1798457000000
        def run(clock,n,lead,lag,tail,*,history=(),duplicate=False,key=b'b',skip=False):
            t=base+4000*n
            frames=[(b'a',0),(key,2000)]
            live=[(k,t+delta) for k,delta in history]
            live.append((b'a',t+lead))
            live.append((key,t+2000+lag))
            if duplicate:
                live.append((key,t+2000+lag+10))
            phase=clock.follow(n+int(skip),t+328,4000)
            stamp=frame_time.estimate(live,frames,t+328,4000,t+4000+tail,
                                      ingress=True,phase=phase)
            start=phase.place(t+328,stamp) if stamp is not None else t+328
            clock.committed(phase,t+328,start)
            return stamp,phase.measured

        # The same interior slice is late twice. Keep the offset only
        # if its exact previous arrival is in the writer's input history.
        def repeated(delta=-1911,*,first_close=39,**kwargs):
            clock=frame_time.SourceClock()
            for n in range(2):
                self.assertEqual(run(clock,n,0,0,40),(base+4000*n,-328))
            self.assertEqual(run(clock,2,3,89,first_close,history=[(b'b',-2000)]),
                             (base+8000,None))
            result=run(clock,3,-4,134,48,history=[(b'b',delta)],**kwargs)
            if result[0] is not None:
                self.assertEqual(run(clock,4,2,130,45,history=[(b'b',-1866)]),(None,None))
            return result
        self.assertEqual(repeated(),(base+12000,None))
        for args in (dict(delta=-1910),dict(delta=-5900),dict(duplicate=True),dict(key=b'c'),
                     dict(first_close=130),dict(skip=True)):
            with self.subTest(**args):
                self.assertEqual(repeated(**args),(None,None))

        # The last write must agree with the new opener. No clock may
        # be inferred from the close time alone, even under heavy load.
        def slow(prior,lag=5,tail=182,**kwargs):
            clock=frame_time.SourceClock()
            self.assertEqual(run(clock,0,0,0,prior),(base,-328))
            return run(clock,1,0,lag,tail,history=[(b'b',-2000)],**kwargs)
        self.assertEqual(slow(40),(base+4000,None))
        self.assertEqual(slow(102),(None,None))
        self.assertEqual(slow(35,lag=96),(None,None))
        self.assertEqual(slow(35,tail=340),(None,None))
        self.assertEqual(slow(35,duplicate=True),(None,None))
        self.assertEqual(slow(35,skip=True),(None,None))

    def test_isolated_late_second_idr_does_not_reset_a_running_phase(self):
        # Both the unique first picture and file close stayed on time.
        # A single delayed picture inside the file must not undo the
        # correction, nor supply a new clock for the next file.
        base=1798457000000
        frames=[(b'a',0),(b'b',2000)]
        def probe(delay, *, lead=11, end=48, extra=(), offset=0, startup=False):
            clock=frame_time.SourceClock()
            if not startup:
                phase=clock.follow(1,base+307,4000)
                initial=frame_time.estimate([(k,base+p) for k,p in frames],frames,base+307,
                                             4000,base+4040,ingress=True,phase=phase)
                self.assertEqual(initial,base)
                # The index has repaid only part of its initial correction.
                clock.committed(phase,base+307,base+27)
            t=base+4000
            label=t+307+offset
            phase=clock.follow(2,label,4000)
            arrivals=[(b'b',t-5922),(b'a',t+lead),(b'b',t+2000+delay)]
            arrivals.extend((key,t+p) for key,p in extra)
            stamp=frame_time.estimate(arrivals,frames,label,4000,t+4000+end,
                                      ingress=True,phase=phase)
            self.assertIsNone(phase.measured)
            if stamp is not None:
                clock.committed(phase,label,phase.place(label,stamp))
                self.assertIsNone(clock.follow(3,label+4000,4000).last)
            return stamp
        for delay in (108,273,357,529,701,1000):
            with self.subTest(delay=delay):
                self.assertEqual(probe(delay),base+4027)
        for changes in (dict(end=340),dict(lead=-80,end=130),dict(lead=110),dict(offset=10),dict(startup=True),
                        dict(extra=[(b'a',-4000)]),dict(extra=[(b'b',2410)]),
                        dict(extra=[(b'b',5000)])):
            with self.subTest(**changes):
                self.assertIsNone(probe(701,**changes))
        self.assertIsNone(probe(-700))
        self.assertIsNone(probe(1400))

    def test_queue_midway_through_a_short_file_and_final_half_second(self):
        clock=frame_time.SourceClock()
        base=1798457000000
        # The second file adds a queue, the third drains. The last short
        # GOP following a second delay is still part of the same source.
        for n,times in enumerate(([0]*4,[0,0,460,464],[455,64,0,2],[390]*4,[390])):
            original=base+n*4000
            frames=[(i,i*1000) for i in range(len(times))]
            live=[(i,original+pts+times[i])for i,pts in frames]
            length=500 if n==4 else 4000
            phase=clock.follow(n,original,length)
            stamp=frame_time.estimate(live,frames,original,length,original+length+times[-1]+40,
                                      ingress=True,phase=phase)
            self.assertLessEqual(abs(stamp-original),10)
            if n==4:
                self.assertIsNone(phase.measured)
            clock.committed(phase,original,stamp)

    def test_short_queue_rejects_unknown_transitions(self):
        clock=frame_time.SourceClock()
        self._minute(clock,0,[0]*30)
        start=1798457060000
        frames=[(i,i*1000)for i in range(4)]
        for changes in ([0,0,0,390],[0,210,390,401],[410,410,600,600],
                        [0,0,1300,1300],[0,700,0,700]):
            live=[(i,start+pts+changes[i])for i,pts in frames]
            link=clock.follow(1,start,4000)
            self.assertIsNone(frame_time.estimate(live,frames,start,4000,start+4000+changes[-1],
                                                   ingress=True,phase=link),changes)
            self.assertIsNone(link.measured)

    def test_large_queue_needs_a_witnessed_transition(self):
        # Keep the source clock only for a measured change *inside* a
        # continuous long file, after two independent locks.
        for delay in (1400, 1700, 2000, 2120):
            for initial in (-530, -926, -80, -350):
                for split in (3, 10, 15, 24, 27):
                    clock = frame_time.SourceClock()
                    advanced = initial + delay
                    for number in range(10):
                        offsets = [initial] * 30
                        if number == 2:
                            offsets[split:] = [advanced] * (30 - split)
                        if 3 <= number <= 7:
                            offsets = [advanced] * 30
                        if number == 8 and delay > 2000:
                            # A full 2.12 s drain between two 2 s keyframes
                            # would invert their arrival order.
                            offsets[:2] = [advanced, initial + delay // 2]
                        with self.subTest(delay=delay, initial=initial, split=split, number=number):
                            self.assertEqual(self._minute(clock, number, offsets), initial)

    def test_queue_seen_through_scheduler_jitter_stays_on_source_time(self):
        for middle in ([], [365], [980], [1480]):
            clock = frame_time.SourceClock()
            initial = -725
            self._minute(clock, 0, [initial] * 30)
            self._minute(clock, 1, [initial] * 30)
            # One 1.85 s change near the end of the file. A few late
            # arrivals precede it, with a single in-flight transition.
            before = [0]*15 + [119, 24, 2, 135, 63, 66, 161, 53, 85, 1]
            jitter = before + middle + [1850]*(5-len(middle))
            self.assertEqual(self._minute(clock, 2, [initial+x for x in jitter]), initial)
            self.assertEqual(self._minute(clock, 3, [initial+1850]*30), initial)
            self.assertEqual(self._minute(clock, 4, [initial]*30), initial)

    def test_no_queue_proof_from_bad_or_repeated_transitions(self):
        for wrong in ([0]*13 + [530, 1020] + [1800]*15,
                      [0]*12 + [130]*4 + [1800]*14,
                      [0]*14 + [-400] + [1800]*15,
                      [0]*14 + [2450] + [1800]*15,
                      [0]*14 + [1220, 1800, 1220] + [1800]*13,
                      [0]*27 + [700, 1800, 1800]):
            points = [(i*2000, v) for i, v in enumerate(wrong)]
            self.assertIsNone(frame_time._step_anchor(points, 60000, 0, confirmed=True), wrong)

    def test_short_step_and_ordered_repayment_stay_on_the_same_timeline(self):
        base = 1798457000000
        for queue in (1400, 1800, 2120):
            clocks = [frame_time.SourceClock() for _ in range(2)]
            for number, offsets in enumerate(([0]*4, [0]*4, [0,0,queue,queue], [queue]*4,
                                              [queue, queue*2//3, queue//3, 0], [0]*4)):
                label = base + 4000*number
                starts = []
                for clock, changes in zip(clocks, (offsets, [0]*4)):
                    frames = [(i,i*1000) for i in range(4)]
                    live = [(i,label+t+changes[i]) for i,t in frames]
                    phase = clock.follow(number,label,4000)
                    at = frame_time.estimate(live,frames,label,4000,label+4040+changes[-1],
                                             ingress=True,phase=phase)
                    self.assertIsNotNone(at)
                    start = phase.place(label,at)
                    clock.committed(phase,label,start)
                    starts.append(start)
                self.assertEqual(starts,[label,label])

    def test_out_of_order_arrivals_do_not_inherit_or_advance_an_input_clock(self):
        clock = frame_time.SourceClock()
        self._minute(clock,0,[0]*30)
        self._minute(clock,1,[0]*30)
        self._minute(clock,2,[0]*15+[1800]*15)
        self.assertEqual(clock.last.queue,1800)
        label = 1798457180000
        frames = [(i,1000*i) for i in range(4)]
        valid = [(i,label+pts+1800) for i,pts in frames]
        for samples in ([(i,label+pts+(1800 if i==0 else 0)) for i,pts in frames],
                        valid[::-1], [(i,t-2500) for i,t in valid]):
            phase = clock.follow(3,label,4000)
            self.assertIsNone(frame_time.estimate(samples,frames,label,4000,samples[-1][1]+1040,
                                                   ingress=True,phase=phase))
            self.assertIsNone(phase.measured)

    def test_short_final_gop_retains_the_actual_indexed_position(self):
        clock = frame_time.SourceClock()
        label = 1798457000000
        first = clock.follow(0,label,4000)
        clock.committed(first,label,label)
        for i,count in ((1,4),(2,4),(3,1)):
            original = label+i*4000
            phase = clock.follow(i,original,count*1000)
            frames = [(j,j*1000) for j in range(count)]
            samples = [(j,original+pts-340) for j,pts in frames]
            at = frame_time.estimate(samples,frames,original,count*1000,original+count*1000-300,
                                     ingress=True,phase=phase)
            start = phase.place(original,at)
            clock.committed(phase,original,start)
            self.assertEqual(start-original,(-40,-80,-80)[i-1])

    def test_mixed_minute_with_uncertain_close_never_moves_its_neighbor(self):
        for tail in (-101, -100, 40, 550, 551, 800, 1300):
            for delay in (1300, 1800, 1990):
                clock = frame_time.SourceClock()
                for number, offsets in enumerate(([0]*30, [0]*30, [0]*15+[delay]*15, [0]*30)):
                    label = 1798457000000 + number*60000
                    frames = [(i, i*2000) for i in range(30)]
                    live = [(i, label+t+offsets[i]) for i,t in frames]
                    phase = clock.follow(number, label, 60000)
                    close = label + 60000 + offsets[-1] + (tail if number == 2 else 40)
                    at = frame_time.estimate(live, frames, label, 60000, close,
                                             ingress=True, phase=phase)
                    with self.subTest(tail=tail, delay=delay, number=number):
                        if number == 2 and not -100 <= tail <= 550:
                            self.assertIsNone(at)
                            self.assertIsNone(phase.measured)
                            self.assertIsNone(phase.offset)
                        else:
                            self.assertEqual(at, label)
                        start = label if at is None else phase.place(label, at)
                        self.assertEqual(start, label)
                        clock.committed(phase, label, start)

    def test_partial_drain_of_a_proven_queue_does_not_advance_a_camera(self):
        for step in (85, 86, 90, 99, 100, 150):
            reduced = 1800 - step
            clock = frame_time.SourceClock()
            for number, offsets in enumerate(([0]*4, [0]*4, [0,0,1800,1800],
                    [reduced]*4, [reduced, reduced*2//3, reduced//3, 0], [0]*4)):
                label = 1798457000000 + number*4000
                frames = [(i,i*1000) for i in range(4)]
                live = [(i,label+t+offsets[i]) for i,t in frames]
                phase = clock.follow(number,label,4000)
                at = frame_time.estimate(live,frames,label,4000,label+4040+offsets[-1],
                                         ingress=True,phase=phase)
                with self.subTest(step=step, number=number):
                    self.assertEqual(at, label)
                    self.assertEqual(phase.queue, offsets[-1])
                    start = phase.place(label,at)
                    self.assertEqual(start, label)
                    clock.committed(phase,label,start)

    def test_unproven_long_queue_cannot_inherit_a_clock(self):
        for delay in (1300, 1490, 1710, 2060, 2240):
            initial = -150
            advanced = delay + initial
            for change in ('boundary', 'host', 'loss', 'unconfirmed', 'short', 'multiple', 'late', 'weak'):
                clock = frame_time.SourceClock()
                self._minute(clock, 0, [initial] * 30)
                if change != 'unconfirmed':
                    self._minute(clock, 1, [initial] * 30)
                n, span = 2, 60000
                offsets = [initial] * 15 + [advanced] * 15
                if change == 'boundary':
                    offsets = [advanced] * 30
                if change == 'host':
                    clock.last.wall -= 290
                if change == 'loss':
                    n = 3
                if change == 'unconfirmed':
                    n = 1
                if change == 'short':
                    span = 16000
                if change == 'multiple':
                    offsets = [initial] * 10 + [advanced] * 10 + [initial] * 10
                if change == 'weak':
                    offsets = [initial] * 2 + [advanced] * 28
                original = 1798457000000 + n * 60000
                phase = clock.follow(n, original, span)
                frames = [(i, i * span // 30) for i in range(30)]
                live = [(i, original + pts + offsets[i]) for i, pts in frames]
                close = original + span + offsets[-1] + (800 if change == 'late' else 40)
                frame_time.estimate(live, frames, original, span, close, ingress=True, phase=phase)
                with self.subTest(delay=delay, change=change):
                    self.assertEqual(phase.queue, 0)

    def test_sustained_queue_does_not_shift_adjacent_pictures(self):
        clock=frame_time.SourceClock()
        self.assertEqual(self._minute(clock,0,[-142]*30),-142)
        self.assertEqual(self._minute(clock,1,[215]*30),-142)
        self.assertEqual(self._minute(clock,2,[217]*30),-140)
        self.assertEqual(self._minute(clock,3,[220]*30),-137)
        self.assertEqual(self._minute(clock,4,[-136]*30),-137)
        # The first measurement of another camera carries no offsets.
        self.assertEqual(self._minute(frame_time.SourceClock(),4,[220]*30),220)

    def test_queue_through_middle_and_clock_rate_change(self):
        clock=frame_time.SourceClock()
        for number in range(80):
            # A drifting oscillator matters even with a queued source.
            shift=4*number-800
            burst=390 if 8<=number<50 else 0
            offsets=[shift+burst]*30
            if number==8:offsets[:14]=[shift]*14
            if number==50:offsets[:12]=[shift+390]*12
            self.assertAlmostEqual(self._minute(clock,number,offsets),shift,delta=9)
        # Without an earlier anchor, or with multiple shifts, the uncertain
        # file still goes through the original conservative fallback.
        self.assertIsNone(self._minute(frame_time.SourceClock(),0,[0]*14+[390]*16))
        self.assertIsNone(self._minute(clock,80,[0]*10+[380]*10+[720]*10))

    def test_last_two_images_can_report_a_queue_before_it_drains(self):
        clock=frame_time.SourceClock()
        base=1798457000000
        frames=[(i,i*1000) for i in range(16)]
        for i,shift in enumerate(([0]*16,[0]*14+[460]*2,[460]*13+[0]*3,[0]*16)):
            start=base+i*16000
            live=[(n,start+t+shift[n]) for n,t in frames]
            phase=clock.follow(i,start,16000)
            wall=frame_time.estimate(live,frames,start,16000,start+16000+shift[-1]+40,
                                     ingress=True,phase=phase)
            self.assertEqual(wall,start)
            self.assertEqual(phase.queue,shift[-1])
            clock.last=phase

    def test_never_carry_a_phase_past_missing_data_or_a_host_clock_jump(self):
        history=frame_time.InputTimes()
        for change in ('missing','writer','wall','media','large','corrupt'):
            clock=history.clock
            self._minute(clock,0,[0]*30)
            self._minute(clock,1,[410]*30)
            after,shift,delay=2,0,412
            if change=='missing':after=3
            if change=='writer':
                history.discontinuity()
                self.assertIsNot(history.clock,clock)
            if change=='wall':clock.last.wall-=180
            if change=='media':shift=50
            if change=='large':delay=1710
            if change=='corrupt':
                self.assertIsNone(self._minute(clock,2,[110]*15+[680]*6+[380]*9))
                after=3
            with self.subTest(change=change):
                self.assertEqual(self._minute(history.clock,after,[delay]*30,shift=shift),delay)

    def test_retained_input_clock_is_bounded_and_loss_is_a_boundary(self):
        with patch.object(record.health,'read',return_value=record.health.empty()):
            writer=record.Recorder({'id':'east','recording':True})
        writer.stats['rtp_monitor']=True
        history=writer.input_times=frame_time.InputTimes()
        for line in ['VeoVeo resync V','VeoVeo clock change V','RTP: missed 3 packets']:
            clock=history.clock
            history.append((b'x'*32,1798456900000))
            writer.progress(line)
            self.assertIsNot(history.clock,clock)
            self.assertFalse(history)
        key=('east','1'*16,'input')
        history.append((b'z'*32,1798457000000))
        with patch.object(record,'_arrivals',{key:history}),patch.object(record,'_recent_arrivals',{}):
            self.assertIs(record._arrival_snapshot(key)[1],history.clock)
            with record._writers_lock:
                record._retire_arrivals(key)
            self.assertIs(record._arrival_snapshot(key)[1],history.clock)
            with patch.object(record.time,'monotonic',return_value=float('inf')):
                self.assertEqual(record._arrival_snapshot(key),([],None))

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
    def test_input_clock_uses_only_current_private_writer_reports(self):
        from collections import deque
        with patch.object(record.health, 'read', return_value=record.health.empty()):
            writer = record.Recorder({'id': 'east', 'recording': True})
        writer.stats['rtp_monitor'] = True
        writer.input_times = deque(maxlen=512)
        wall = 1798457000000
        key = 'ace1' * 16
        marker = f'VeoVeo picture {wall} {key}'
        with patch.object(C, 'now_ms', return_value=wall+12), patch.object(C, 'log') as log:
            writer.progress(marker[:-1])
            writer.progress(marker + ' extra')
            writer.progress('other ' + marker)
            writer.progress(f'VeoVeo picture {wall+200} {key}')
            writer.progress(f'VeoVeo picture {wall-7000} {key}')
            self.assertFalse(writer.input_times)
            writer.progress('[in#0/rtsp @ 0x11ab] ' + marker)
            self.assertEqual(list(writer.input_times), [(bytes.fromhex(key), wall)])
            self.assertNotIn(key, repr(writer.stats))
            log.assert_not_called()
            writer.input_times = None
            writer.progress(marker)
            self.assertIsNone(writer.input_times)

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
        # A backed-up output changes the FIFO's observation by 320 ms.
        # Prefer independently matched input times. Never use a stray
        # input mark or an unconfirmed clock, even on another camera.
        for number, count, bias in [(1, len(tap.arrivals), 0), (2, 3, 320), (3, 0, 320)]:
            session = f'{number:016x}'
            later = base + number * 120000
            dst = folder/f'{later+3300}-{session}-00000001.mp4'
            dst.write_bytes(original)
            stamp = (later+20500)*1000000
            os.utime(dst, ns=(stamp,stamp))
            ingress = [(key, wall-base+later) for key,wall in tap.arrivals]
            egress = [(key, wall+320) for key,wall in ingress]
            clocks = {('east',session,'input'): ingress[:count],
                      ('east',session): egress, ('west',session,'input'): ingress}
            with patch.object(record, '_arrivals', clocks):
                record.Indexer().index_one({'id':'east'},dst)
            times = viewer.db.execute('SELECT start_ms,dur_ms FROM segments WHERE path=?',(str(dst),)).fetchone()
            self.assertEqual(tuple(times), (later+bias,20000))
            self.assertEqual(dst.read_bytes(),original)
            self.assertEqual(dst.stat().st_mtime_ns,stamp)
        # An input clock can happen to agree exactly with the file label.
        # It must survive a later history pass like any nonzero adjustment.
        label=base+510000
        peer='9'*16
        dst=folder/f'{label}-{peer}-00000001.mp4'
        dst.write_bytes(original)
        stamp=(label+20500)*1000000
        os.utime(dst,ns=(stamp,stamp))
        samples=[(token,ms-base+label) for token,ms in tap.arrivals]
        with patch.object(record, '_arrivals', {('east',peer,'input'):samples}):
            record.Indexer().index_one({'id':'east'},dst)
        verified=viewer.db.execute(
            'SELECT s.start_ms,c.old_start_ms FROM segments s LEFT JOIN recording_clock c '
            'ON c.segment_id=s.id WHERE s.path=?',(str(dst),)).fetchone()
        self.assertEqual(tuple(verified),(label,label))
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
