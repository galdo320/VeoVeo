"""Global recorder preferences, alerts, timeline holds and upgrade state."""
import json
from datetime import datetime, timezone
from pathlib import Path
import unittest
from unittest.mock import patch

from nvr import api, bookmarks, common as C, monitor, screens, supervisor, updater
from testlab import test_api


class Monitoring(unittest.TestCase):
    setUp = test_api.APIContract.setUp

    def change(self, **fields):
        self.handler.path = '/api/settings'
        self.handler.body_json = lambda: fields
        return self.handler.do_PATCH()

    def test_home_name_is_shared_with_linked_screens_but_not_editable_there(self):
        self.assertEqual(monitor.preferences()['home_name'], '')
        text = 'Pine & Hill <West> 🏡'
        self.assertEqual(self.change(home_name='  '+text+'  ')[1]['home_name'], text)
        C.close_db()
        self.addCleanup(C.close_db)
        self.assertEqual(screens.public_state(api.full_state())['settings']['home_name'], text)
        with patch.object(self.handler, 'session', return_value={'user':'screen', 'viewer':True}):
            self.handler.command = 'PATCH'
            self.assertEqual(self.change(home_name='Unexpected')[0], 403)
        self.assertEqual(monitor.preferences()['home_name'], text)
        self.assertEqual(self.change(home_name='  ')[1]['home_name'], '')

    def test_invalid_home_name_does_not_change_settings(self):
        self.assertEqual(self.change(home_name='Hill')[0], 200)
        for value in [False, None, 2, [], {}, 'A'*49, 'A\nB', 'A\x00', '\ud800', '\u202er', '\u200b']:
            self.assertEqual(self.change(home_name=value)[0], 400)
        self.assertEqual(self.change(home_name='Elsewhere', alert_delay=1)[0], 400)
        self.assertEqual(monitor.preferences()['home_name'], 'Hill')

    def test_clock_and_fallback_survive_database_reopen(self):
        self.assertEqual(self.change(time_format='12', display_zone='America/Puerto_Rico',
                                     allow_fallback=True, alert_recording=False, alert_delay=8)[0], 200)
        C.close_db()
        self.addCleanup(C.close_db)
        settings = monitor.preferences()
        self.assertTrue(settings['allow_fallback'])
        self.assertFalse(settings['alert_recording'])
        self.assertEqual(settings['alert_delay'], 8)
        self.assertEqual(settings['utc_offset_seconds'], -14400)
        t = int(datetime(2026, 12, 14, 3, 30, tzinfo=timezone.utc).timestamp()*1000)
        self.assertEqual(monitor.filename('gate', t), f'gate-2026-12-13_11-30-00-PM-{t}.mp4')
        self.assertEqual(self.change(time_format='24')[0], 200)
        self.assertIn('2026-12-13_23-30-00', monitor.filename('gate', t))
        self.assertEqual(self.change(display_zone='')[1]['timezone'], C.clock.NAME)

    def test_default_is_12_hours_and_explicit_24_survives(self):
        self.assertEqual(monitor.preferences()['time_format'], '12')
        self.assertEqual(self.change(time_format='24')[0], 200)
        C.close_db()
        self.addCleanup(C.close_db)
        self.assertEqual(monitor.preferences()['time_format'], '24')

    def test_bad_settings_roll_back_together(self):
        for invalid in [dict(display_zone='Not/A_Zone'),dict(alert_delay=True),dict(alert_delay=4),
                        dict(alert_delay=3601),dict(allow_fallback='true'),dict(retention_mode='bad')]:
            self.assertEqual(self.change(time_format='24', **invalid)[0], 400)
            self.assertEqual(monitor.preferences()['time_format'], '12')
        self.assertEqual(self.change(time_format='wrong')[0], 400)

    def test_alarm_delay_count_reset_and_clear(self):
        alarms = monitor.AlarmMonitor()
        prefs = dict(monitor.preferences(),alert_delay=5)
        camera = dict(id='gate',name='Gate',status='offline',recording_enabled=True,
                      recording=False,diagnostics={'reconnects':0})
        disk = dict(available=False)
        def sample(ms):
            alarms.sample([camera], disk, prefs, ms)
        with patch.object(C, 'log') as log:
            sample(0)
            camera['diagnostics']['reconnects'] = 3
            sample(1000)
            sample(4999)
            self.assertFalse(alarms.active)
            sample(5000)
            self.assertEqual(set(alarms.active), {('storage',''), ('offline','gate'), ('recording','gate')})
            sample(6000)
            sample(6100)
            self.assertIn(('repeated','gate'), alarms.active)
            self.assertEqual(log.call_count,4)
            disk['available'] = True
            camera.update(status='online',recording=True)
            sample(6200)
            self.assertEqual(set(alarms.active), {('repeated','gate')})
            sample(608000)
            self.assertFalse(alarms.active)
            self.assertEqual(log.call_count,8)
            camera.update(enabled=False,status='offline',recording=False)
            disk['available'] = prefs['alert_storage'] = False
            sample(700000)
            sample(710000)
            self.assertFalse(alarms.active)

    def test_hold_protects_whole_segment_and_respects_boundary(self):
        start = C.now_ms()-30000
        db = C.db()
        db.execute('INSERT INTO segments(cam,path,start_ms,dur_ms,size) VALUES(?,?,?,?,?)',
                   ('gate','video',start,10000,10))
        def hold(enabled=True, offset=1000):
            return bookmarks.change('gate',dict(start_ms=start+offset,protected=enabled))
        def holds():
            return api.timeline('gate',start,start+60000)['holds']
        with self.assertRaises(ValueError):
            hold(offset=10000)
        hold()
        hold(offset=9999)
        self.assertEqual(holds(), [[start,start+10000]])
        self.assertLess(db.execute('SELECT event_id FROM event_protection').fetchone()[0],0)
        self.assertEqual(db.execute('SELECT COUNT(*) FROM events').fetchone()[0],0)
        hold(False)
        self.assertFalse(holds())
        hold()
        db.execute('UPDATE event_protection SET until_ms=0')
        self.assertFalse(holds())

    def test_active_reader_is_released_on_error(self):
        def rows():
            return list(C.db().execute('SELECT * FROM segment_readers'))
        def remux(*args):
            self.assertEqual(len(rows()),1)
            raise OSError('media error')
        with patch.object(api, '_remux', remux), self.assertRaises(OSError):
            api.build_clip('gate', 1000, 2000)
        self.assertFalse(rows())
        self.assertFalse(api._clip_lock.locked())

    def test_source_preserved_on_host_upgrade(self):
        for version in ('0.5.0', '0.6.0', '0.6.1', '0.6.2', '0.6.3', '0.6.4', '0.7.0'):
            with self.subTest(version=version):
                self.check_source(version)

    def check_source(self,version):
        store = Path(C.DATA_DIR)
        original = json.dumps(dict(current=version,repo='demo/project',fingerprint='ab'*32,latest='0.5.0',previous='0.4.0',phase='restarting',target='0.7.1'))
        path = store/'state.json'
        path.write_text(original)
        self.assertEqual(supervisor.installed(store),api.VERSION)
        coordinator = updater.Coordinator(store)
        self.assertEqual(coordinator.state['current'],api.VERSION)
        self.assertEqual(coordinator.state['previous'],'')
        self.assertEqual(coordinator.state['phase'],'idle')
        self.assertEqual(coordinator.state['target'],'')
        self.assertEqual(coordinator.state['repo'],'demo/project')
        self.assertEqual(coordinator.state['fingerprint'],'ab'*32)
        self.assertEqual(path.read_text(),original)
