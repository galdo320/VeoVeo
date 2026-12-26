"""Exercise the production handlers and retention using an isolated database."""
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from nvr import ai_worker, api, common as C, event_video, protection, storage
from testlab.test_ai_vision import header


class EventHolds(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        db = sqlite3.connect(':memory:', isolation_level=None)
        db.row_factory = sqlite3.Row
        self.addCleanup(db.close)
        override = patch.multiple(C, db=lambda: db, now_ms=Mock(return_value=1_800_000_000_000),
                                  log=Mock(), LIVE_DIR=str(self.root/'live'), ALLOWED_ROOTS=[str(self.root)])
        (self.root/'live').mkdir()
        override.start()
        self.addCleanup(override.stop)
        C.init_db()
        C.set_setting('root', str(self.root))
        C.set_setting('retention_mode', 'days')
        for cam in ('door', 'gate'):
            db.execute('INSERT INTO cameras (id, name) VALUES (?, ?)', (cam, cam))
        self.handler = Mock()
        self.handler.command = 'PATCH'
        self.handler.session.return_value = {'user': 'admin'}
        self.handler.send_json.side_effect = lambda result: result
        self.handler.send_error_json.side_effect = lambda status, message: status

    def segment(self, start, dur=10000, cam='door'):
        path = self.root / cam / '2026-12-14' / '09' / f'{start:013d}-0123456789abcdef-00000000.mp4'
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(b'video')
        C.db().execute('INSERT INTO segments(cam, path, start_ms, dur_ms, size) VALUES(?,?,?,?,5)',
                       (cam, str(path), start, dur))
        return path

    def event(self, start, end):
        thumb = self.root / C.THUMB_DIRNAME / 'door' / f'{start}.jpg'
        thumb.parent.mkdir(exist_ok=True, parents=True)
        thumb.write_bytes(b'thumbnail')
        cur = C.db().execute("INSERT INTO events(cam,start_ms,end_ms,thumb) VALUES('door',?,?,?)",
                             (start, end, str(thumb)))
        return cur.lastrowid, thumb

    def hold(self, event_id, state=True):
        self.handler.path = f'/api/events/{event_id}'
        self.handler.body_json.return_value = {'protected': state}
        return api.Handler.do_PATCH(self.handler)

    def events(self, locked=False):
        return api.Handler.api_get(self.handler, '/api/events', {'protected': [str(int(locked))]})

    def pending(self):
        start = C.now_ms()-5000
        event, photo = self.event(start, start+4000)
        job = ai_worker.Event(labels={'car'}, best=header(), best_ms=start+2000,
                              subject={'label':'car', 'box':[.3,.4,.2,.2]})
        with patch.object(event_video, 'save_reference', side_effect=AssertionError('read-only web')):
            self.assertTrue(job.store((event, 'door', start)))
        self.assertEqual(photo.read_bytes(), b'thumbnail')
        self.assertNotIn('frame_ms',self.events()[0])
        self.assertEqual(self.events()[0]['ai']['labels'],['car'])
        inbox = Path(C.LIVE_DIR)/event_video._INBOX
        return event, photo, next(inbox.glob('*.ready'))

    def test_independent_preview_writer_selects_one_photo_and_keeps_recording(self):
        media = self.segment(C.now_ms()-10000)
        event, photo, ready = self.pending()
        data = ready.read_bytes()
        self.assertNotIn(str(self.root).encode(),data)
        self.assertEqual(ready.stat().st_mode & 0o777, 0o600)
        event_video.collect_references()
        self.assertFalse(ready.exists())
        self.assertEqual(photo.read_bytes(),header())
        self.assertEqual(self.events()[0]['frame_ms'],C.now_ms()-3000)
        self.assertEqual(self.events()[0]['region'],[.3,.4,.2,.2])
        ready.write_bytes(data.replace(header(),header(640,480)))
        ready.chmod(0o600)
        event_video.collect_references()
        self.assertEqual(photo.read_bytes(),header())
        self.assertEqual(media.read_bytes(),b'video')
        self.assertFalse(ready.exists())

    def test_expired_invalid_and_retired_samples_are_discarded(self):
        event, photo, ready = self.pending()
        data = ready.read_bytes()
        os.utime(ready,(1,1))
        event_video.collect_references()
        self.assertFalse(ready.exists())
        for altered in (b'none', b'[]\n'+header(), data.replace(b'door',b'../x'),
                        data.replace(header(),b'bad'), data.replace(header(),header(960,540)),
                        data.replace(b'0.3',b'NaN'), data.replace(b'0.3',b'0.95'),
                        b'x'*(event_video._MAX_FRAME+1024)):
            ready.write_bytes(altered)
            ready.chmod(0o600)
            event_video.collect_references()
            self.assertFalse(ready.exists())
            self.assertEqual(photo.read_bytes(),b'thumbnail')
        ready.symlink_to(photo)
        event_video.collect_references()
        self.assertFalse(ready.is_symlink())
        self.assertEqual(photo.read_bytes(),b'thumbnail')
        C.db().execute('DELETE FROM events WHERE id=?',(event,))
        new_id,other = self.event(C.now_ms()-4500,C.now_ms()-1000)
        self.assertEqual(event,new_id)
        ready.write_bytes(data)
        ready.chmod(0o600)
        event_video.collect_references()
        self.assertFalse(ready.exists())
        self.assertEqual(other.read_bytes(),b'thumbnail')
        self.assertNotIn('frame_ms',self.events()[0])

    def test_preview_inbox_rejects_symlink_full_disk_and_queue(self):
        args = ((1,'door',1000),header(),2500,[.2,.2,.2,.2])
        directory = Path(C.LIVE_DIR)/event_video._INBOX
        directory.symlink_to(self.root)
        self.assertFalse(event_video.offer_reference(*args))
        directory.unlink()
        with patch.object(C,'disk_usage',return_value=(100,1,99)):
            self.assertFalse(event_video.offer_reference(*args))
        for _ in range(event_video._CAPACITY):
            self.assertTrue(event_video.offer_reference(*args))
        self.assertFalse(event_video.offer_reference(*args))
        event_video.collect_references()
        self.assertFalse(list(directory.iterdir()))

    def test_late_vehicle_alert_includes_earlier_pass_and_protects_it(self):
        self.segment(10000, 19950)
        self.segment(30000, 60000)
        event, _ = self.event(43500,47000)
        key = (event,'door',43500)
        def plan():
            return event_video.window(*key,api._clip_interval)
        self.assertEqual(plan()['start_ms'],38500)
        with patch.object(C, 'now_ms', return_value=50000):
            C.set_setting('ai_enabled','1')
            self.assertEqual(plan()['start_ms'],23500)
        self.assertTrue(ai_worker.Event(labels={'car'}).store(key))
        self.assertEqual(plan(),dict(start_ms=23500,dur_ms=43500,focus_ms=43500))
        self.hold(event)
        self.assertEqual(C.db().execute('SELECT start_ms,end_ms FROM event_protection').fetchone()[:],
                         (23500,67000))
        C.db().execute("INSERT INTO gaps(cam,start_ms,end_ms) VALUES('door',24900,30400)")
        self.assertEqual(plan()['start_ms'],30400)
        C.db().execute('DELETE FROM gaps')
        C.db().execute('UPDATE segments SET dur_ms=18000 WHERE start_ms=10000')
        self.assertEqual(plan()['start_ms'],30000)

    def test_reference_and_archive_window_with_pre_roll_across_segment_boundary(self):
        from nvr import event_video
        first=self.segment(10000)
        second=self.segment(20000)
        eid,thumb=self.event(22000,26000)
        key=(eid,'door',22000)
        with patch.object(C,'ALLOWED_ROOTS',[str(self.root)]):
            event_video.save_reference(key,b'picture',24444,[.1,.1,.4,.3])
        self.assertEqual(thumb.read_bytes(),b'picture')
        self.assertEqual([first.read_bytes(),second.read_bytes()],[b'video']*2)
        ev=self.events()[0]
        self.assertEqual(ev['frame_ms'],24444)
        self.assertEqual(ev['region'],[.1,.1,.4,.3])
        def get(cam='door',start='22000'):
            return api.Handler.api_get(self.handler,f'/api/events/{eid}/window',{'cam':[cam],'start':[start]})
        self.assertEqual(get(),dict(start_ms=17000,dur_ms=29000,focus_ms=24444))
        self.assertIsNone(get('gate')['start_ms'])
        self.assertIsNone(get(start='22001')['start_ms'])
        self.assertEqual(get('../'),400)
        first.unlink()
        self.assertEqual(get()['start_ms'],20000)
        C.db().execute('DELETE FROM events WHERE id=?',(eid,))
        self.assertEqual(C.db().execute('SELECT COUNT(*) FROM event_frame').fetchone()[0],0)
        self.assertIsNone(get()['start_ms'])

    def test_event_window_does_not_cross_gaps_or_fake_an_early_clip(self):
        from nvr import event_video
        self.segment(10000)
        self.segment(21000)
        eid,thumb=self.event(22000,27000)
        key=(eid,'door',22000)
        def plan():
            return event_video.window(*key,api._clip_interval)
        self.assertEqual(plan()['start_ms'],21000)
        C.db().execute("INSERT INTO gaps(cam,start_ms,end_ms) VALUES('door',19000,21500)")
        C.db().execute("INSERT INTO gaps(cam,start_ms,end_ms) VALUES('door',28000,30000)")
        self.assertEqual(plan(),dict(start_ms=21500,dur_ms=6500,focus_ms=22000))
        C.db().execute("INSERT INTO gaps(cam,start_ms,end_ms) VALUES('door',21900,NULL)")
        self.assertIsNone(plan())
        self.assertNotIn('frame_ms',self.events()[0])
        self.assertTrue(thumb.exists())

    def test_preview_collision_leaves_other_pending_sample_intact(self):
        from nvr import event_video
        eid,thumb=self.event(22000,27000)
        foreign=thumb.parent/'.sample-already'
        foreign.write_bytes(b'other pending picture')
        with patch.object(C,'ALLOWED_ROOTS',[str(self.root)]), \
                patch.object(event_video.secrets,'token_hex',return_value='already'):
            event_video.save_reference((eid,'door',22000),b'picture',23000,[.1,.1,.2,.2])
        self.assertEqual(foreign.read_bytes(),b'other pending picture')
        self.assertEqual(thumb.read_bytes(),b'thumbnail')
        self.assertNotIn('frame_ms',self.events()[0])

    def test_preview_replacement_refuses_bad_links_and_event_identity(self):
        from nvr import event_video
        eid,thumb=self.event(22000,27000)
        source=self.segment(20000)
        with patch.object(C,'ALLOWED_ROOTS',[str(self.root)]):
            event_video.save_reference((eid,'door',21999),b'other',23000,[.1,.1,.2,.2])
            self.assertEqual(thumb.read_bytes(),b'thumbnail')
            thumb.unlink()
            thumb.symlink_to(source)
            event_video.save_reference((eid,'door',22000),b'other',23000,[.1,.1,.2,.2])
            self.assertTrue(thumb.is_symlink())
            self.assertEqual(source.read_bytes(),b'video')
            self.assertNotIn('frame_ms',self.events()[0])

    def test_api_and_expiry(self):
        event, thumb = self.event(25000, 35000)
        self.assertEqual(self.hold(event, 'false'), 400)
        self.assertEqual(self.hold(999), 404)
        self.handler.session.return_value = None
        self.assertEqual(self.hold(event), 401)
        self.handler.session.return_value = {'user': 'viewer', 'viewer': True}
        self.assertEqual(self.hold(event), 403)
        self.assertFalse(C.db().execute('SELECT 1 FROM event_protection').fetchone())
        self.handler.session.return_value = {'user': 'admin'}
        expires = C.now_ms() + 60 * 86400000
        self.assertEqual(self.hold(event)['protected_until_ms'], expires)
        C.init_db()  # another worker can initialize without disturbing existing holds
        self.assertEqual(self.events(True)[0]['protected_until_ms'], expires)
        self.assertEqual(self.events(True)[0]['dur'],10)
        self.assertEqual(self.events(True)[0]['clip_ms'],30000)
        # Keep the four segments overlapping [20s,55s) plus newest per camera.
        clips = [self.segment(i * 10000) for i in range(1, 8)]
        other = self.segment(20000, cam='gate')
        self.segment(30000, cam='gate')
        C.now_ms.return_value = expires - 1
        storage.run_once()
        self.assertEqual([p.exists() for p in clips], [False, True, True, True, True, False, True])
        self.assertFalse(other.exists())
        self.assertTrue(thumb.exists())
        C.now_ms.return_value = expires
        self.assertEqual(self.events(True), [])
        self.assertEqual(self.events()[0]['protected_until_ms'], 0)
        storage.run_once()
        self.assertFalse(thumb.exists())
        self.assertFalse(clips[1].exists())
        self.assertEqual(self.events(), [])

    def test_free_space_skips_held_batches(self):
        event, thumb = self.event(14000, 276000)
        self.hold(event)
        kept = [self.segment(i * 10000) for i in range(1, 30)]
        stale, latest = self.segment(300000), self.segment(310000)
        _, old_thumb = self.event(301000, 302000)
        C.set_setting('retention_mode', 'free')
        with patch.object(C, 'disk_usage', return_value=(1000 * storage.GB, 0, 1000 * storage.GB)):
            storage.run_once()
        self.assertFalse(stale.exists())
        self.assertFalse(old_thumb.exists())
        self.assertTrue(all(p.exists() for p in kept + [latest, thumb]))
        self.assertEqual([event], [e['id'] for e in self.events()])

    def test_late_hold_and_overlapping_events(self):
        clip = self.segment(10000)
        self.segment(20000)
        event, thumb = self.event(23000, 24000)  # pre-roll extends to 18s
        event2, _ = self.event(6000, 7000)  # post-roll extends to 27s
        row = protection.candidates(1)[0]
        self.hold(event)
        self.assertEqual(storage.delete_segment(row, set()), 0)
        self.hold(event2)
        self.assertEqual(self.hold(event, False)['protected_until_ms'], 0)
        storage.run_once()
        self.assertTrue(clip.exists())
        self.hold(event2, False)
        storage.run_once()
        self.assertFalse(clip.exists())
        self.assertTrue(thumb.exists())

    def test_thumbnail_without_recording(self):
        event, thumb = self.event(500, 2500)
        self.hold(event)
        self.segment(100000)
        storage.run_once()
        self.assertTrue(thumb.exists())
        self.hold(event, False)
        storage.run_once()
        self.assertFalse(thumb.exists())
        self.assertEqual(self.events(), [])

    def test_expiration_does_not_force_removal(self):
        event, thumb = self.event(11000, 12000)
        clip = self.segment(10000)
        self.segment(20000)
        C.now_ms.return_value = self.hold(event)['protected_until_ms']
        C.set_setting('retention_mode', 'never')
        storage.run_once()
        self.assertTrue(thumb.exists() and clip.exists())
        self.assertFalse(self.events(True))
        self.assertEqual(len(self.events()), 1)


if __name__ == '__main__':
    unittest.main()
