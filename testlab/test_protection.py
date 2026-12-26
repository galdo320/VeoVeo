"""Exercise the production handlers and retention using an isolated database."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from nvr import api, common as C, protection, storage


class EventHolds(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        db = sqlite3.connect(':memory:', isolation_level=None)
        db.row_factory = sqlite3.Row
        self.addCleanup(db.close)
        override = patch.multiple(C, db=lambda: db, now_ms=Mock(return_value=1_800_000_000_000),
                                  log=Mock())
        override.start()
        self.addCleanup(override.stop)
        C.init_db()
        C.set_setting('root', str(self.root))
        C.set_setting('retention_mode', 'days')
        for cam in ('door', 'gate'):
            db.execute('INSERT INTO cameras (id, name) VALUES (?, ?)', (cam, cam))
        self.handler = Mock()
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
