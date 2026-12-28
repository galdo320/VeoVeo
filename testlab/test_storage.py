"""Exercise FIFO decisions and file safety in a disposable local recording folder."""
import errno
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from nvr import bookmarks, common as C, storage, protection, record_health


class Volume(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / 'video'
        self.root.mkdir()
        self.db = sqlite3.connect(':memory:', isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        self.now = 1_800_000_000_000
        self.disk = (1000 * storage.GB, 750 * storage.GB, 250 * storage.GB)
        overrides = patch.multiple(C, db=lambda: self.db, now_ms=lambda: self.now,
                                   log=lambda *a: None, disk_usage=lambda p: self.disk)
        overrides.start()
        self.addCleanup(overrides.stop)
        C.init_db()
        C.set_setting('root', self.root)
        self.db.executemany('INSERT INTO cameras (id,name) VALUES(?,?)', [('a','Gate'), ('b','Entry')])

    def clip(self, camera, order, days=0, size=10**6):
        start = self.now - days*storage.DAY - (20-order)*60000
        name = f'{start}-0123456789abcdef-{order:08d}.mp4'
        path = self.root / camera / '2026-12-14' / '09' / name
        path.parent.mkdir(exist_ok=True, parents=True)
        with path.open('wb') as handle:
            handle.truncate(size)
        self.db.execute('INSERT INTO segments(cam,path,start_ms,dur_ms,size) VALUES(?,?,?,?,?)',
                        (camera,str(path),start,60000,size))
        storage.remember_file(path)
        return path

    def policy(self, value=4, unit='MB', **kwargs):
        policy = dict(retention_mode='capacity', retention_free_gb=0,
                      retention_limit={'value': value,'unit': unit})
        policy.update(kwargs)
        storage.apply_settings(policy)

    def test_fifo_existing_holds_and_active_files(self):
        clips = [self.clip('a' if i % 2 else 'b',i,days=4) for i in range(6)]
        future = clips[1].with_suffix('.part')
        future.write_bytes(b'active')
        stamp = int(clips[0].name.split('-')[0])
        bookmarks.change('b', dict(start_ms=stamp,protected=True))
        self.policy()
        result = storage.run_once()
        self.assertEqual(result['removed'],2)
        self.assertEqual([f.exists() for f in clips],[True,False,False,True,True,True])
        self.assertEqual(storage.usage()['recordings'],4*10**6)
        self.assertEqual(future.read_bytes(),b'active')
        self.assertIsNotNone(self.db.execute('SELECT 1 FROM event_protection WHERE event_id<0').fetchone())
        self.assertEqual(storage.run_once()['removed'],0)

    def test_one_camera_budget_does_not_delete_the_others(self):
        oldest = self.clip('b',0,10)
        b = self.clip('b',1,10)
        clips = [self.clip('a',i,2) for i in range(2,6)]
        self.policy(20,'TB',camera_limits={'a':{'value':2,'unit':'MB'}})
        self.assertEqual(storage.run_once()['removed'],2)
        self.assertEqual([p.exists() for p in clips],[False,False,True,True])
        self.assertTrue(oldest.exists() and b.exists())

    def test_oldest_first_with_age_and_capacity(self):
        expired = self.clip('a',1,15)
        old = self.clip('b',2,8)
        keep = [self.clip('a',3,7),self.clip('b',4,2)]
        self.policy(2,retention_mode='combined',retention_days=10)
        self.assertEqual(storage.run_once()['removed'],2)
        self.assertFalse(expired.exists() or old.exists())
        self.assertTrue(all(f.exists() for f in keep))

    def test_everything_protected_or_newest(self):
        first = self.clip('a',1,2)
        latest = self.clip('a',2,2)
        stamp = int(first.name.split('-')[0])
        bookmarks.change('a',dict(start_ms=stamp,protected=True))
        self.policy(1)
        result = storage.run_once()
        self.assertEqual(result['status'],'blocked')
        self.assertEqual(result['removed'],0)
        self.assertTrue(first.exists() and latest.exists())
        bookmarks.change('a',dict(start_ms=stamp,protected=False))
        self.assertEqual(storage.run_once()['removed'],1)
        self.assertTrue(latest.exists())

    def test_invalid_budgets_are_atomic(self):
        old = storage.settings()
        for n,unit in [(0,'GB'),(-1,'MB'),(101,'%'),(1,'B'),(None,'TB'),(float('nan'),'GB'),(True,'%')]:
            with self.assertRaises(ValueError):
                self.policy(n,unit)
            self.assertEqual(storage.settings(),old)
        for kwargs in [dict(retention_mode='other'),dict(retention_free_gb=1500),
                       dict(camera_limits={'bad':{'value':1,'unit':'GB'}})]:
            with self.assertRaises(ValueError):
                self.policy(**kwargs)
            self.assertEqual(storage.settings(),old)

    def test_metrics_rates_thresholds_and_restart(self):
        self.clip('a',1)
        self.clip('a',2)
        self.clip('b',1,size=2_000_000)
        self.policy(80,'%',retention_free_gb=25,camera_limits={'a':{'value':2,'unit':'GB'}})
        C.init_db()
        self.assertEqual(storage.settings()['retention_limit'],{'value':80,'unit':'%'})
        stats=storage.usage()
        self.assertEqual(stats['recordings'],4*10**6)
        self.assertEqual(stats['limit_bytes'],int(.8*(self.disk[1]+stats['recordings']-25*storage.GB)))
        self.assertEqual(stats['per_day'],4_320_000_000)
        self.assertAlmostEqual(stats['days'],2_000_000_000/1_440_000_000)
        self.assertGreater(stats['cleanup_ms'],self.now)
        self.assertLess(stats['oldest_ms'],stats['newest_ms'])
        self.assertEqual([c['bitrate'] for c in stats['per_camera']],[133333,266667])
        self.policy(10,'TB')
        self.assertEqual(storage.usage()['limit_bytes'],10**13)

    def test_trigger_backfill_then_incremental(self):
        self.db.executescript('DROP TABLE recording_totals; DROP TRIGGER recording_added;')
        self.clip('a',1)
        C.init_db()
        C.init_db()
        self.clip('a',2)
        self.db.execute('UPDATE segments SET size=3 WHERE cam="a"')
        row = self.db.execute('SELECT count,bytes FROM recording_totals WHERE cam="a"').fetchone()
        self.assertEqual(tuple(row),(2,6))
        self.db.execute('DELETE FROM segments')
        self.assertEqual(storage.usage()['recordings'],0)

    def test_blocked_mount_and_recovery(self):
        a = self.clip('a',1,2)
        self.clip('a',2,2)
        self.policy(1)
        self.root.rename(self.base/'removed')
        self.assertEqual(storage.run_once()['status'],'offline')
        (self.base/'removed').rename(self.root)
        with patch.object(tempfile,'TemporaryFile',side_effect=OSError(errno.EROFS,'read only')):
            self.assertEqual(storage.run_once()['status'],'read_only')
        self.assertTrue(a.exists())
        self.assertEqual(storage.run_once()['removed'],1)
        self.assertFalse(a.exists())

    def test_full_volume_uses_oldest_eligible(self):
        a = self.clip('a',1,4)
        latest = self.clip('a',2,4)
        self.disk=(1000*storage.GB,0,1000*storage.GB)
        with patch.object(tempfile,'TemporaryFile',side_effect=OSError(errno.ENOSPC,'full')):
            self.assertEqual(storage.run_once()['removed'],1)
            self.assertFalse(storage.usage()['available'])
        self.assertTrue(latest.exists())
        self.assertFalse(a.exists())

    def test_no_cleanup_of_alias_replacement_or_external_files(self):
        a = self.clip('a',1,4)
        b = self.clip('a',2,4)
        self.clip('a',3,4)
        outside = self.base/'outside.mp4'
        a.rename(outside)
        a.symlink_to(outside)
        replaced = b.with_suffix('.tmp')
        replaced.write_bytes(b'Z'*10**6)
        replaced.replace(b)
        extra = self.root/'private.mp4'
        extra.write_bytes(b'other')
        self.db.execute("INSERT INTO segments(cam,path,start_ms,dur_ms,size) VALUES('a',?,1,60,5)",(str(extra),))
        self.policy(1)
        self.assertEqual(storage.run_once()['removed'],0)
        self.assertTrue(a.is_symlink() and outside.exists() and b.exists() and extra.exists())

    def test_preventive_headroom(self):
        first=self.clip('a',1)
        self.clip('a',2)
        self.policy(2.01)
        self.assertEqual(storage.run_once()['removed'],1)
        self.assertFalse(first.exists())

    def test_active_export_lease_blocks_deletion_even_after_candidates(self):
        clip=self.clip('a',1,3)
        self.clip('a',2,3)
        start=int(clip.name.split('-')[0])
        row=protection.candidates(1)[0]
        self.db.execute("INSERT INTO segment_readers VALUES('a',?,?,?,'temporary')",
                        (start+100,start+1000,self.now+5000))
        self.policy(1)
        self.assertEqual(storage.delete_segment(row,set()),0)
        self.assertEqual(storage.run_once()['removed'],0)
        self.assertTrue(clip.exists())
        self.now+=5001
        self.assertEqual(storage.run_once()['removed'],1)
        self.assertFalse(clip.exists())

    def test_malformed_config_is_not_a_zero_limit(self):
        first=self.clip('a',1,2)
        self.clip('a',2,2)
        self.policy(1)
        C.set_setting('retention_limit', '{"unit":"TB","value":-5}')
        self.assertEqual(storage.run_once()['removed'],0)
        self.assertTrue(first.exists())

    def test_delayed_reclaim_stops_cleanup_spiral(self):
        for i in range(19):
            self.clip('a',i,1)
        self.disk=(1000*storage.GB,0,1000*storage.GB)
        self.assertEqual(storage.run_once()['removed'],16)
        self.assertEqual(storage.run_once()['removed'],0)
        self.assertEqual(storage.usage()['segments'],3)

    def test_heartbeat_accounts_for_active_bytes_only_while_fresh(self):
        self.clip('a',1)
        sample=record_health.empty()
        sample.update(pending_bytes=4000,last_write_ms=self.now)
        record_health.publish('a',sample)
        self.assertEqual(storage.usage()['recordings'],1_004_000)
        self.now+=20000
        self.assertEqual(storage.usage()['recordings'],1_000_000)

    def test_storage_worker_reports_and_clears_faults(self):
        for status in ('read_only','offline','ok'):
            C.set_setting('storage_check',json.dumps(dict(status=status,root=str(self.root),ts=self.now)))
            self.assertEqual(storage.usage()['available'],status=='ok')
        self.now+=90000
        self.assertEqual(storage.usage()['status'],'stale')

    def test_unlink_interruption_repair_is_scoped_to_intent(self):
        crashed=self.clip('a',1,3)
        unrelated=self.clip('a',2,3)
        latest=self.clip('a',3,3)
        self.db.execute('INSERT INTO recording_unlink SELECT id,path,? FROM segments WHERE path=?',
                        (str(self.root),str(crashed)))
        crashed.unlink()
        unrelated.unlink()
        self.policy(50)
        storage.run_once()
        self.assertEqual(storage.usage()['segments'],2)
        self.assertTrue(latest.exists())
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM recording_unlink').fetchone()[0],0)

    def _check_blocked_camera(self, count, mode):
        # The most recent row for A is unavailable. Hairpin retries must
        # never consume the entire expiry batch before considering B.
        intact = [self.clip('a', i, 8) for i in range(count)]
        missing = self.clip('a', count, 8)
        missing.unlink()
        old, latest = self.clip('b', 1, 4), self.clip('b', 2, 4)
        if mode == 'free':
            self.disk = (1000 * storage.GB, 0, 1000 * storage.GB)
            self.policy(1, retention_mode=mode, retention_free_gb=1)
        else:
            self.policy(1, retention_mode=mode, retention_days=1)
        outcome = storage.run_once()
        self.assertEqual(outcome['removed'], 1)
        self.assertEqual(outcome['freed'], 10**6)
        self.assertFalse(old.exists())
        self.assertTrue(latest.exists())
        self.assertTrue(all(f.exists() for f in intact))
        self.assertFalse(self.db.execute("SELECT 1 FROM recording_deferred WHERE path LIKE '%/a/%'").fetchone())
        self.assertFalse(self.db.execute('SELECT 1 FROM recording_unlink').fetchone())

    def test_missing_newest_cannot_block_another_cameras_reserve(self):
        self._check_blocked_camera(16, 'free')

    def test_missing_newest_cannot_block_another_cameras_expiry(self):
        self._check_blocked_camera(storage.BATCH, 'days')

    def test_partial_measurements_recheck_changed_hours(self):
        a = [self.clip('a', i, 5) for i in range(3)]
        self.clip('b', 0, 3)
        proof = storage.QuotaProof()
        rows = storage.usage()['per_camera']
        def deadline():
            return 2 if proof.hours else 0
        with patch.object(storage.time, 'monotonic', deadline):
            self.assertIsNone(proof.measure(rows, '1', 1))
            self.assertEqual(len(proof.hours), 1)
        a[1].unlink()
        self.assertEqual(proof.measure(rows, '1', float('inf')), {'a': 2*10**6, 'b': 10**6})
        self.assertFalse(proof.hours)

    def test_resumed_measurement_does_not_trust_a_repeated_folder_stamp(self):
        clips = [self.clip('a', i, 5) for i in range(5)]
        self.clip('b', 0, 3)
        proof = storage.QuotaProof()
        rows = storage.usage()['per_camera']
        with patch.object(proof, '_stamp', return_value=(1, 2, 3, 4)):
            with patch.object(storage.time, 'monotonic', lambda: 2 if proof.hours else 0):
                self.assertIsNone(proof.measure(rows, '1', 1))
                self.assertEqual(len(proof.hours), 1)
            clips[1].unlink()
            clips[2].write_bytes(b'truncated')
            clips[3].with_suffix('.alias').hardlink_to(clips[3])
            self.assertEqual(proof.measure(rows, '1', float('inf')),
                             {'a': 2*10**6, 'b': 10**6})
            self.assertFalse(proof.hours)

    def test_never_charge_for_open_writes_or_mark_them_unavailable(self):
        first, last = [self.clip('a', i, 2) for i in range(2)]
        sample = record_health.empty()
        sample.update(pending_bytes=500000,last_write_ms=self.now)
        record_health.publish('a',sample)
        self.policy(2)
        result = storage.run_once()
        self.assertEqual(result, dict(status='ok', removed=0, freed=0))
        self.assertTrue(first.exists() and last.exists())

    def test_deferred_receipt_requires_an_existing_matching_row(self):
        self.clip('a',1,5)
        self.clip('a',2,5)
        candidate = protection.candidates(1)[0]
        self.db.execute('DELETE FROM segments WHERE id=?', (candidate['id'],))
        storage._retry_later(self.db,candidate)
        self.assertFalse(self.db.execute('SELECT 1 FROM recording_deferred').fetchone())

    def test_missing_middle_with_two_limits_counts_expired_bytes_once(self):
        a = [self.clip('a',i,5) for i in range(4)]
        b = [self.clip('b',i,6) for i in range(2)]
        a[2].unlink()
        self.policy(4,camera_limits={'a':{'value':2,'unit':'MB'}})
        self.assertEqual(storage.run_once()['removed'],1)
        self.assertFalse(a[0].exists())
        self.assertTrue(a[1].exists() and a[3].exists() and all(p.exists() for p in b))

    def test_measurement_rejects_aliases_and_unknown_filenames(self):
        clips = [self.clip('a',i,4) for i in range(5)]
        other = clips[1].with_suffix('.part')
        clips[1].rename(other)
        self.db.execute('UPDATE segments SET path=? WHERE path=?',(str(other),str(clips[1])))
        link = clips[2].with_suffix('.alias')
        link.hardlink_to(clips[2])
        clips[3].write_bytes(b'replaced')
        proof = storage.QuotaProof()
        self.assertEqual(proof.measure(storage.usage()['per_camera'], '1', float('inf')), {'a':2*10**6})
        self.policy(2)
        self.assertEqual(storage.run_once()['removed'],0)
        self.assertTrue(clips[0].exists() and clips[-1].exists())

    def test_missing_middle_cannot_force_expiry_by_size(self):
        first, gone, latest = [self.clip('a', i, 5) for i in range(3)]
        gone.unlink()
        self.policy(2)
        for _ in range(3):
            self.assertEqual(storage.run_once()['removed'], 0)
            self.assertTrue(first.exists() and latest.exists())
        self.assertEqual(storage.usage()['segments'], 3)

    def test_unavailable_interior_cannot_spend_another_cameras_quota(self):
        first, latest = self.clip('b', 1, 10), self.clip('b', 2, 10)
        stale, final = self.clip('a', 1, 4), self.clip('a', 2, 4)
        stale.unlink()
        self.policy(3)
        self.assertEqual(storage.run_once()['removed'], 0)
        self.assertTrue(first.exists() and latest.exists() and final.exists())

    def test_missing_interior_with_manual_hold_must_not_count_for_quota(self):
        first, gone, latest = [self.clip('a', i, 5) for i in (0, 4, 8)]
        stamp = int(gone.name.split('-')[0])
        bookmarks.change('a', dict(start_ms=stamp, protected=True))
        gone.unlink()
        self.policy(2)
        self.assertEqual(storage.run_once()['removed'], 0)
        self.assertTrue(first.exists() and latest.exists())

    def test_unavailable_oldest_batch_cannot_starve_eligible_fifo(self):
        missing = [self.clip('a',i,4) for i in range(18)]
        for path in missing:
            path.unlink()
        eligible, newest = self.clip('a',18,4), self.clip('a',19,4)
        self.disk = (1000*storage.GB,0,1000*storage.GB)
        self.assertEqual(storage.run_once()['removed'],0)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM recording_deferred').fetchone()[0],16)
        C.init_db()  # restarting the worker must not reset the deferrals
        self.assertEqual(storage.run_once()['removed'],1)
        self.assertFalse(eligible.exists())
        self.assertTrue(newest.exists())
        self.assertEqual(storage.usage()['segments'],19)
        self.assertFalse(protection.candidates(16))
        self.now += 600001
        self.assertEqual(len(protection.candidates(16)),16)
        self.assertEqual(storage.run_once()['removed'],0)
        retried = self.db.execute('SELECT failures,retry_ms FROM recording_deferred ORDER BY id LIMIT 1').fetchone()
        self.assertEqual(tuple(retried),(2,self.now+1200000))

    def test_replaced_files_longer_than_a_capacity_batch(self):
        rejected=[]
        for i in range(storage.BATCH+2):
            path=self.clip('a',i,4)
            path.write_bytes(b'foreign')
            rejected.append(path)
        older=self.clip('a',storage.BATCH+2,4)
        newest=self.clip('a',storage.BATCH+3,4)
        self.policy(1)
        self.assertEqual(storage.run_once()['removed'],0)
        self.assertEqual(storage.run_once()['removed'],1)
        self.assertFalse(older.exists())
        self.assertTrue(newest.exists())
        self.assertTrue(all(p.read_bytes()==b'foreign' for p in rejected))
        self.assertEqual(storage.usage()['segments'],storage.BATCH+3)

    def test_stale_size_does_not_force_removal_of_a_valid_recording(self):
        missing=self.clip('a',1,3)
        older=self.clip('a',2,3)
        newest=self.clip('a',3,3)
        missing.unlink()
        self.policy(2)
        for _ in range(3):
            self.assertEqual(storage.run_once()['removed'],0)
        self.assertTrue(older.exists() and newest.exists())
        self.assertEqual(storage.usage()['segments'],3)

    def test_a_missing_newest_row_cannot_cost_the_last_file(self):
        saved, missing = self.clip('a',1,4), self.clip('a',2,4)
        missing.unlink()
        self.policy(1)
        for _ in range(2):
            self.assertEqual(storage.run_once()['removed'],0)
            self.assertTrue(saved.exists())
            self.assertEqual(storage.usage()['segments'],2)
        self.assertFalse(self.db.execute('SELECT 1 FROM recording_unlink').fetchone())
        self.now+=600001
        self.disk=(1000*storage.GB,0,1000*storage.GB)
        self.policy(1,retention_mode='free',retention_free_gb=1)
        self.assertEqual(storage.run_once()['removed'],0)
        self.assertTrue(saved.exists())

    def test_latest_file_is_revalidated_under_lock_after_batch_selection(self):
        saved, latest = self.clip('a',1,4), self.clip('a',2,4)
        row=protection.candidates(1)[0]
        original=latest.with_suffix('.old')
        latest.rename(original)
        with latest.open('wb') as replacement:
            replacement.truncate(10**6)
        self.assertEqual(storage.delete_segment(row,set()),0)
        self.assertTrue(saved.exists() and original.exists())
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM recording_unlink').fetchone()[0],0)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM recording_deferred').fetchone()[0],0)
        latest.unlink()
        original.rename(latest)
        self.assertEqual(storage.delete_segment(row,set()),10**6)
        self.assertFalse(saved.exists())
        self.assertTrue(latest.exists())

    def test_external_or_linked_newest_cannot_authorize_age_expiry(self):
        first,latest=self.clip('a',1,10),self.clip('a',2,10)
        real=self.base/'outside.mp4'
        latest.rename(real)
        latest.symlink_to(real)
        self.policy(10,retention_mode='days',retention_days=1)
        self.assertEqual(storage.run_once()['removed'],0)
        self.assertTrue(first.exists() and real.exists())
        self.assertTrue(latest.is_symlink())

    def test_missing_latest_cannot_spend_another_cameras_quota(self):
        first, last=self.clip('a',1,10),self.clip('a',2,10)
        absent=self.clip('b',3,10)
        absent.unlink()
        self.policy(2)
        self.assertEqual(storage.run_once()['removed'],0)
        self.assertTrue(first.exists() and last.exists())

    def test_orphan_after_more_than_a_batch_of_protected_events(self):
        self.clip('a',5)
        now=self.now
        for n in range(102):
            when=now-3*storage.DAY+n*1000
            event=self.db.execute("INSERT INTO events(cam,start_ms,end_ms) VALUES ('a',?,?)",
                                  (when,when+1)).lastrowid
            if n<101:
                self.db.execute("INSERT INTO event_protection VALUES (?,'a',?,?,?)",
                                (event,when,when+1,now+storage.DAY))
        storage.drop_orphan_events()
        storage.drop_orphan_events()
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM events').fetchone()[0],101)
        self.assertFalse(self.db.execute('SELECT 1 FROM events WHERE id=?',(event,)).fetchone())

    def test_deferred_replacement_recovers_without_index_loss(self):
        old, newest = self.clip('a',1,4), self.clip('a',2,4)
        saved=old.with_suffix('.saved')
        old.rename(saved)
        old.write_bytes(b'Z'*10**6)
        self.policy(1)
        storage.run_once()
        self.assertEqual(storage.usage()['segments'],2)
        saved.replace(old)
        self.assertEqual(storage.run_once()['removed'],0)
        self.now += 600001
        self.assertEqual(storage.run_once()['removed'],1)
        self.assertTrue(newest.exists())
        self.assertFalse(old.exists())
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM recording_deferred').fetchone()[0],0)

    def test_thumbnail_must_match_camera_and_timestamp(self):
        valid = self.root/C.THUMB_DIRNAME/'a'/'1000.jpg'
        wrong_camera = self.root/C.THUMB_DIRNAME/'b'/'1000.jpg'
        alias = self.root/C.THUMB_DIRNAME/'a'/'2000.jpg'
        other = self.root/'1000.jpg'
        wrong = valid.with_name('3000.jpg')
        for path in (valid,wrong_camera,wrong,other):
            path.parent.mkdir(exist_ok=True,parents=True)
            path.write_bytes(b'jpeg')
        alias.symlink_to(other)
        for path,start in ((wrong_camera,1000),(wrong,1000),(other,1000),(alias,2000),(valid,1000)):
            row=self.db.execute("INSERT INTO events(cam,start_ms,thumb) VALUES ('a',?,?)",(start,str(path)))
            protection.delete_event(dict(id=row.lastrowid,thumb=str(path)))
            self.assertEqual(path.exists(),path!=valid)
        self.assertTrue(alias.is_symlink())

    def test_manual_cleanup_stays_manual(self):
        clips=[self.clip('a',n,10) for n in range(4)]
        self.policy(1)
        storage.apply_settings({'retention_mode':'never'})
        self.disk=(1000*storage.GB,0,1000*storage.GB)
        self.assertEqual(storage.run_once()['removed'],0)
        self.assertTrue(all(f.exists() for f in clips))


if __name__ == '__main__':
    unittest.main()
