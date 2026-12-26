"""Local caption lifecycle with four simulated writers, an in-memory DB and no media."""
import json
import sqlite3
import threading
import unittest
from unittest.mock import Mock, patch

from nvr import ai, ai_gemma, ai_worker as worker, common as C


class CaptionHealth(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:', isolation_level=None, check_same_thread=False)
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(C.SCHEMA + ai.SCHEMA)
        self.db.executemany('INSERT INTO cameras(id,name,motion_enabled) VALUES(?,?,0)',
                            [(str(i),'Camera') for i in range(4)])
        self.db.execute("INSERT INTO events(id,cam,start_ms,end_ms) VALUES(1,'1',100,1000)")
        self.db.execute("INSERT INTO event_ai(event_id,labels,description) VALUES(1,'[]','')")
        self.clock = Mock()
        self.clock.monotonic.return_value = 100.
        self.reserve = Mock(return_value=10 << 30)
        self.entered, self.release = threading.Event(), threading.Event()
        self.analysis = worker.Analysis(Mock(), 'models', 'runner')
        self.analysis.count = 1
        self.job = (100, (1, '1', 100), [b'sample'])
        for p in (patch.object(C, 'db', return_value=self.db), patch.object(C, 'close_db'),
                  patch.object(C, 'now_ms', return_value=100000),
                  patch.object(worker, 'sys', Mock(platform='test')),
                  patch.object(worker, 'time', self.clock),
                  patch.object(worker, 'reserve', self.reserve),
                  patch.object(ai_gemma, 'describe', side_effect=self.describe)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.finish)
        for i in range(4):
            self.writer(i)

    def writer(self, camera, age=1000, valid=True):
        C.set_setting('recorder_health_' + str(camera), json.dumps(dict(
            heartbeat_ms=99500, last_write_ms=100000-age, last_frame_ms=99000,
            valid=valid, active=True, state='recording')))

    def describe(self, *args, **kwargs):
        self.options = kwargs
        self.entered.set()
        if not self.release.wait(3):
            raise RuntimeError('test deadline')
        if kwargs['cancel']():
            raise ai_gemma.GemmaError('cancelled')
        return 'Sample.'

    def finish(self):
        self.release.set()
        if self.analysis.task:
            self.analysis.task.join(2)
            self.assertFalse(self.analysis.task.is_alive())

    def poll(self, now=100):
        return self.analysis.progress(self.analysis.step(now))

    def start(self):
        self.analysis.jobs.append(self.job)
        self.poll()
        self.assertTrue(self.entered.wait(2))
        self.assertEqual(self.options['timeout'], 300)

    def test_brief_delay_pauses_same_job_without_losing_queue_or_timer(self):
        self.assertEqual(self.poll()['caption_state'], 'idle')
        self.start()
        self.analysis.jobs.append(self.job)
        self.writer(3, 6000)
        self.assertEqual(self.poll()['caption_state'], 'running')
        self.writer(3, 6001)
        self.clock.monotonic.return_value = 107.1
        paused = self.poll()
        self.assertEqual((paused['caption_state'], paused['caption_reason']), ('paused','write'))
        self.assertEqual((paused['caption_ms'], paused['caption_pending']), (7000,1))
        self.assertTrue(self.options['pause']())
        self.assertFalse(self.options['cancel']())
        self.clock.monotonic.return_value = 107.9
        self.assertEqual(paused, self.poll())
        self.writer(3)
        self.analysis.cpu = .9
        self.assertEqual(self.poll()['caption_reason'], 'cpu')
        self.assertTrue(self.options['pause']())
        self.analysis.cpu = .1
        self.assertEqual(self.poll()['caption_state'], 'running')
        self.assertFalse(self.options['pause']())
        self.clock.monotonic.return_value = 111.375
        self.finish()
        self.assertEqual(self.poll()['caption_state'], 'queued')
        self.analysis.jobs.clear()
        result = self.poll()
        self.assertEqual((result['caption_state'], result['caption_count']), ('completed',1))
        self.assertEqual(result['caption_ms'], 11375)
        self.assertEqual(result['caption_last_ms'], 11375)
        self.assertEqual(self.db.execute('SELECT description FROM event_ai').fetchone()[0], 'Sample.')
        ai_gemma.describe.assert_called_once()

    def cancel_and_check(self, reason):
        self.analysis.jobs.append(self.job)
        self.clock.monotonic.return_value = 123.25
        sample = self.poll()
        self.assertEqual(sample['status'], 'paused')
        self.assertTrue(self.options['cancel']())
        self.assertEqual(sample['caption_pending'], 0)
        self.finish()
        for i in range(4):
            self.writer(i)
        self.reserve.return_value = 10 << 30
        sample = self.poll()
        self.assertEqual((sample['caption_state'], sample['caption_reason']), ('cancelled',reason))
        self.assertEqual((sample['caption_count'], sample['caption_ms']), (0,23250))
        self.assertEqual(self.db.execute('SELECT description FROM event_ai').fetchone()[0], '')

    def test_caption_survives_repeated_writer_reconnects(self):
        self.start()
        self.analysis.jobs.append(self.job)
        for i in range(4):
            self.writer(i, 12000)
            self.assertEqual(self.poll()['caption_reason'], 'write')
            self.writer(i, valid=False)
            self.assertEqual(self.poll()['caption_reason'], 'recording')
            self.assertTrue(self.options['pause']())
            self.assertFalse(self.options['cancel']())
            self.writer(i)
            self.assertEqual(self.poll()['caption_state'], 'running')
            self.assertFalse(self.options['pause']())
        self.assertEqual(self.poll(309)['caption_pending'], 1)
        self.finish()
        self.assertEqual(self.poll(310)['caption_count'], 1)
        self.assertEqual(self.db.execute('SELECT description FROM event_ai').fetchone()[0], 'Sample.')
        ai_gemma.describe.assert_called_once()

    def test_no_launch_until_all_four_writers_recover(self):
        self.analysis.jobs.append(self.job)
        self.writer(0, 7000)
        self.writer(3, valid=False)
        self.assertEqual(self.poll()['caption_reason'], 'write')
        self.writer(0)
        self.assertEqual(self.poll()['caption_reason'], 'recording')
        self.assertEqual(self.poll(311)['caption_pending'], 1)
        ai_gemma.describe.assert_not_called()
        self.writer(3)
        self.poll(312)
        self.assertTrue(self.entered.wait(2))
        self.finish()
        ai_gemma.describe.assert_called_once()
        self.assertEqual(self.poll()['caption_count'], 1)

    def test_critical_memory_cancels_inflight_caption(self):
        self.start()
        self.writer(0, valid=False)
        self.assertEqual(self.poll()['caption_state'], 'paused')
        self.reserve.return_value = (1 << 30) - 1
        self.cancel_and_check('memory')

    def test_queued_work_expires_under_pressure(self):
        self.analysis.jobs.extend([self.job] * 8)
        self.reserve.return_value = 5 << 30
        sample = self.poll()
        self.assertEqual((sample['caption_state'], sample['caption_reason']), ('queued','memory'))
        self.assertEqual(sample['caption_pending'], 4)
        self.analysis.cpu = .95
        sample = self.poll(100 + worker.MAX_WAIT + 1)
        self.assertEqual((sample['caption_state'], sample['caption_reason']), ('cancelled','timeout'))
        self.assertEqual(sample['caption_pending'], 0)
        ai_gemma.describe.assert_not_called()

    def test_larger_model_resumes_same_pending_event_when_memory_recovers(self):
        self.analysis.model = 'gemma4b'
        self.analysis.jobs.append(self.job)
        self.reserve.return_value = 9 << 30
        for now in (100, 200, 305):
            self.clock.monotonic.return_value = now
            sample = self.poll(now)
            self.assertEqual((sample['caption_state'], sample['caption_reason'], sample['caption_pending']),
                             ('queued', 'memory', 1))
            ai_gemma.describe.assert_not_called()
        self.reserve.return_value = 10 << 30
        self.clock.monotonic.return_value = 310
        self.poll(310)
        self.assertTrue(self.entered.wait(2))
        self.finish()
        self.assertEqual(self.poll(311)['caption_count'], 1)
        self.assertEqual(self.db.execute('SELECT description FROM event_ai WHERE event_id=1').fetchone()[0],
                         'Sample.')
        ai_gemma.describe.assert_called_once()

    def test_camera_burst_refreshes_its_slot_without_starving_other_cameras(self):
        def add(when, camera):
            self.analysis.enqueue(when, (when, camera, 100), [b'sample'], False)
        for n in range(4):
            add(100 + n, 'one')
        for camera in ('two', 'three', 'four'):
            add(105, camera)
        for n in range(10):
            add(200 + n, 'one')
        self.assertEqual([j[1][1] for j in self.analysis.jobs], ['one', 'two', 'three', 'four'])
        self.writer(0, valid=False)
        self.assertEqual(self.poll(100 + 3 * 208)['caption_pending'], 4)
        self.assertEqual(self.poll(106 + worker.MAX_WAIT)['caption_pending'], 1)
        self.assertEqual(self.analysis.jobs[0][0], 209)
        ai_gemma.describe.assert_not_called()

    def test_busy_database_retries_only_save(self):
        self.start()
        busy = sqlite3.OperationalError()
        busy.sqlite_errorcode = sqlite3.SQLITE_BUSY
        with patch.object(C, 'db', side_effect=[busy, self.db]):
            self.finish()
        self.assertEqual(self.poll()['caption_count'], 1)
        self.assertEqual(self.db.execute('SELECT description FROM event_ai').fetchone()[0], 'Sample.')
        ai_gemma.describe.assert_called_once()

    def test_storage_failure_is_sanitized(self):
        self.start()
        with patch.object(C, 'db', side_effect=sqlite3.OperationalError('test path')):
            self.finish()
        sample = self.poll()
        self.assertEqual((sample['caption_state'], sample['caption_reason']), ('error', 'storage'))
        self.assertNotIn('test path', json.dumps(sample))
        self.assertEqual(self.db.execute('SELECT description FROM event_ai').fetchone()[0], '')

    def test_deleted_queued_event_skips_inference(self):
        self.analysis.jobs.append(self.job)
        self.db.execute('DELETE FROM events')
        self.assertEqual(self.poll()['caption_pending'], 0)
        ai_gemma.describe.assert_not_called()

    def test_worker_reports_only_fixed_error_categories(self):
        for code in ('inference', 'output', 'timeout', 'unexpected detail'):
            ai_gemma.describe.side_effect = ai_gemma.GemmaError(code)
            self.analysis.caption(*self.job[1:])
            sample = self.poll()
            self.assertEqual((sample['status'], sample['caption_state']), ('error','error'))
            self.assertEqual(sample['caption_reason'], 'other' if code == 'unexpected detail' else code)
            self.assertNotIn('unexpected detail', json.dumps(sample))

    def test_reused_event_id_is_not_counted_as_a_success(self):
        self.start()
        self.db.execute('UPDATE events SET start_ms=101')
        self.finish()
        sample = self.poll()
        self.assertEqual((sample['caption_state'], sample['caption_count']), ('cancelled',0))
        self.assertEqual(self.db.execute('SELECT description FROM event_ai').fetchone()[0], '')
