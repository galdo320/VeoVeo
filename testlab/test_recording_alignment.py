"""Verify cross-camera clock alignment against an isolated index."""
import os
import queue
from pathlib import Path
import unittest
from unittest.mock import patch

from nvr import common as C, protection, record, record_check, storage
from testlab import test_playback


class Alignment(unittest.TestCase):
    def setUp(self):
        self.viewer = test_playback.PlaybackTests()
        self.addCleanup(self.viewer.doCleanups)
        self.viewer.setUp()
        self.db = self.viewer.db
        self.base = self.viewer.start
        self.now = self.enterContext(patch.object(C, 'now_ms', return_value=self.base+3600000))
        self.enterContext(patch.object(C, 'SEGMENT_SECONDS', 60))
        self.enterContext(patch.object(record, '_closed', queue.Queue()))
        self.writer = record.Indexer()

    def add(self, index, shift, cam='east', *, seq=None, duration=60000, writer='a', new=False, start=None):
        start = self.base + index*60000 if start is None else start
        folder = self.viewer.root / cam / '2023-11-15' / '02'
        folder.mkdir(parents=True, exist_ok=True)
        name = f'{start}-{writer*16}-{index if seq is None else seq:08d}.mp4'
        path = folder / name
        path.write_bytes(bytes([index])*20)
        closed = (start + duration + shift)*1000000
        os.utime(path, ns=(closed, closed))
        if new:
            with patch.object(record, '_movie_timing', return_value=(duration, None)):
                self.writer.index_one({'id':cam}, path)
        else:
            self.db.execute('INSERT INTO segments(cam,path,start_ms,dur_ms,size) VALUES(?,?,?,?,?)',
                            (cam,str(path),start,duration,20))
            storage.remember_file(path)
        return path

    def idle(self):
        self.writer.clock_history = self.writer._clock_candidates()
        for _ in range(4):
            self.writer.repair_idle()

    def rows(self, cam='east'):
        return [(r[0]-self.base,r[1]) for r in self.db.execute(
            'SELECT start_ms,dur_ms FROM segments WHERE cam=? ORDER BY start_ms', (cam,))]

    def test_new_index_bounds_error_even_after_twenty_five_minutes(self):
        for i in range(25):
            self.add(i, -180*(i+1), new=True)
            self.add(i, 0, 'west', new=True)
        for i, (time, length) in enumerate(self.rows()):
            self.assertLessEqual(abs(time-i*59820),100)
            self.assertLessEqual(abs(time+length-(i+1)*59820),180)
            self.assertEqual(length,60000)
        self.assertEqual(self.rows('west'), [(i*60000,60000) for i in range(25)])
        self.assertFalse(record_check.needs_arrival_clock('east'))
        before = self.rows()
        self.idle()
        self.assertEqual(self.rows(),before)

    def test_verified_first_sample_needs_two_matching_closes_and_is_idempotent(self):
        from nvr import filmstrip
        self.add(0,-1000)
        keep = self.add(1,-1900,duration=60800)
        self.add(0,-1000,'west')
        self.add(1,-1900,'west',duration=60800,writer='b')
        self.add(1,-1900,'north',duration=60800)
        original = keep.read_bytes()
        fix = filmstrip.TimingFix(60000,(),800,verified_lead=True)
        with patch.object(filmstrip, 'timing_fix',return_value=fix):
            self.idle()
            self.idle()
            self.assertEqual(self.rows(),[(0,60000),(58950,60000)])
            self.assertEqual(self.rows('west'),[(0,60000),(60000,60800)])
            self.assertEqual(self.rows('north'),[(60000,60800)])
            self.assertFalse(record_check.needs_arrival_clock('east'))
        self.assertEqual(keep.read_bytes(),original)
        self.assertEqual(self.db.execute('SELECT count(*) FROM recording_clock').fetchone()[0],1)

    def test_recent_index_playback_identity_original_holds_and_ranges(self):
        self.add(0,-2840)
        path = self.add(1,-3020)
        self.add(2,-3200)
        expected = path.read_bytes()
        self.idle()
        self.idle()
        shifted = self.base+57070
        self.assertEqual(self.rows()[1], (57070,60000))
        self.assertEqual(self.viewer.request(offset=58000)[1],
                         {'start_ms':shifted,'end_ms':shifted+60000})
        self.assertEqual(self.viewer.request(offset=57070,media=True,rng='bytes=3-5')[:2],(206,expected[3:6]))
        self.assertEqual(self.viewer.request(offset=60000,media=True)[0],404)
        self.assertEqual(path.read_bytes(),expected)
        self.assertEqual(self.db.execute('SELECT count(*) FROM recording_clock').fetchone()[0],2)
        self.db.execute("INSERT INTO event_protection VALUES(1,'east',?,?,?)",
                        (self.base+118000,self.base+119000,self.now.return_value+60000))
        self.assertNotIn(str(path), [r['path'] for r in protection.candidates(10)])
        self.db.execute('DELETE FROM event_protection')
        self.assertIn(str(path), [r['path'] for r in protection.candidates(10)])

    def test_leave_stalls_resets_short_tails_and_separate_writers_alone(self):
        self.add(0,0)
        self.add(1,2700)
        self.add(2,-2540)
        self.add(3,-2700,writer='b')
        self.add(4,-2800,writer='b',seq=6)
        self.add(5,-3000,duration=12000)
        self.add(6,7000)
        self.add(7,7050)
        before = self.rows()
        self.idle()
        self.assertEqual(self.rows(),before)

    def test_skip_untrusted_identity_copied_files_and_remote_history(self):
        for i in range(2):
            one = self.add(i,-2600)
            two = self.add(i,2600,'west')
            self.add(i,-2900,'north')
            self.add(i,1500,'south')
        os.utime(one)
        self.db.execute("DELETE FROM recording_identity WHERE path=?", (str(two),))
        self.db.execute("UPDATE recording_identity SET inode=9 WHERE path LIKE '%/north/%00000000.mp4'")
        self.idle()
        for cam in ('east','west','north'):
            self.assertEqual(self.rows(cam),[(0,60000),(60000,60000)])
        self.assertEqual(self.rows('south')[1],(61500,60000))
        self.now.return_value += 2*86400000
        self.add(2,1600,'south')
        self.idle()
        self.assertEqual(self.rows('south')[-1],(120000,60000))
