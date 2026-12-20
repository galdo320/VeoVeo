"""Background application update checks with a simulated clock and updater socket."""
import unittest
from unittest.mock import patch

from nvr import api, update_client as client


class UpdateNotices(unittest.TestCase):
    def setUp(self):
        self.wall = 1_700_000_000
        self.elapsed = 0
        self.watch = client.UpdateNotices()
        self.status = dict(current='0.8.9', phase='idle', checked=0, ready=True,
                           repo='example/recorder', fingerprint='a' * 64, channel='preview')
        self.requests = []
        self.enterContext(patch.object(client, 'notices', self.watch))
        clock = self.enterContext(patch.object(client, 'time'))
        clock.monotonic.side_effect = lambda: self.elapsed
        clock.time.side_effect = lambda: self.wall + self.elapsed
        self.enterContext(patch.object(client, 'rpc', side_effect=self.rpc))

    def rpc(self, request):
        if request == {'action': 'status'}:
            return dict(self.status)
        self.assertEqual(request, {'action': 'check'})
        self.requests.append(self.elapsed)
        self.status.update(phase='checking', error='')
        return dict(self.status)

    def poll(self, **changes):
        self.status.update(changes)
        self.watch.poll('0.8.9')
        return self.watch.available

    def test_initial_check_then_six_hours_without_clients(self):
        self.assertFalse(self.poll())
        self.assertEqual(self.requests, [0])
        self.assertFalse(self.poll())
        self.elapsed = 2
        self.assertEqual(self.poll(phase='available', checked=self.wall+2, latest='0.8.10'), '0.8.10')
        self.elapsed += 21600 - 1
        self.assertEqual(self.poll(), '0.8.10')
        self.elapsed += 1
        self.assertFalse(self.poll())
        self.assertEqual(self.requests, [0, 21602])
        self.assertFalse(self.poll(phase='current', checked=self.wall+self.elapsed))

    def test_respects_existing_check_and_clock_skew(self):
        self.poll(phase='current', checked=self.wall-21500)
        self.elapsed = 99
        self.poll()
        self.assertFalse(self.requests)
        self.elapsed = 100
        self.poll()
        self.poll(phase='current', checked=self.wall+500000)
        self.elapsed += 21599
        self.poll()
        self.assertEqual(self.requests, [100])
        self.elapsed += 1
        self.poll()
        self.assertEqual(self.requests, [100, 21700])

    def test_ineligible_states_do_not_submit_any_action(self):
        for changes in [dict(repo=''), dict(fingerprint=''), dict(ready=False),
                        dict(current='0.8.8'), dict(checked=None), dict(phase='unknown'),
                        dict(phase='checking'), dict(phase='downloading'), dict(phase='restarting')]:
            with self.subTest(changes=changes), patch.dict(self.status, changes):
                self.assertFalse(self.poll())
        self.assertEqual(self.requests, [])

    def test_only_a_newer_numeric_release_and_no_stale_notice_on_error(self):
        self.status.update(checked=self.wall, phase='available')
        for latest in ['0.8.8', '0.8.9', '0.8.010', '0.8.10-beta', 'tsnet-stable-1', None]:
            self.assertFalse(self.poll(latest=latest))
        self.assertEqual(self.poll(latest='0.9.0'), '0.9.0')
        with patch.object(client, 'rpc', side_effect=client.UpdateError(503, 'offline')):
            self.assertFalse(self.poll())
        self.assertEqual(self.poll(), '0.9.0')
        self.assertFalse(self.poll(phase='failed', error='bad_signature'))
        self.assertEqual(self.requests, [])

    def test_repeated_failed_checks_retry_fifteen_minutes_after_each_failure(self):
        expected = []
        for attempt_seconds in [5, 12, 7]:
            expected.append(self.elapsed)
            self.poll()
            self.assertEqual(self.requests, expected)
            self.elapsed += attempt_seconds
            self.poll(phase='failed', error='unavailable')
            self.elapsed += 899
            self.assertFalse(self.poll())
            self.assertEqual(self.requests, expected)
            self.elapsed += 1
        self.poll()
        self.assertEqual(self.requests, [0, 905, 1817, 2724])
        self.elapsed += 2
        published = dict(phase='available', checked=self.wall+self.elapsed, latest='0.8.10')
        self.assertEqual(self.poll(**published), '0.8.10')
        self.elapsed += 21599
        self.assertEqual(self.poll(), '0.8.10')
        self.elapsed += 1
        self.assertFalse(self.poll())
        self.assertEqual(self.requests[-1], 24326)

    def test_rollback_and_install_failures_survive_at_least_a_day(self):
        for phase, code in [('rolled_back', ''), ('failed', 'unavailable'), ('failed', 'health_failed')]:
            self.watch = client.UpdateNotices()  # Newly started web process after each switch.
            self.requests.clear()
            self.assertFalse(self.poll(phase=phase, error=code, latest='0.8.10'))
            self.elapsed += 86399
            self.poll()
            self.assertFalse(self.requests)
            self.elapsed += 1
            self.poll()
            self.assertEqual(self.requests, [self.elapsed])

    def test_manual_check_wins_over_in_flight_status_and_clears_notice(self):
        self.assertEqual(self.poll(phase='available', checked=self.wall, latest='0.8.10'), '0.8.10')
        def simultaneous(request):
            stale = dict(self.status)
            with patch.object(client, 'rpc', side_effect=self.rpc):
                client.action({'action': 'check'})
            return stale
        self.elapsed = 21600
        with patch.object(client, 'rpc', side_effect=simultaneous):
            self.assertFalse(self.poll())
        self.assertEqual(self.requests, [21600])
        self.assertTrue(self.watch.wake.is_set())

    def test_manual_switch_suppresses_notice_immediately(self):
        self.assertEqual(self.poll(phase='available', checked=self.wall, latest='0.8.10'), '0.8.10')
        with patch.object(client, 'snapshot'), patch.object(client, 'rpc', return_value={'phase': 'downloading'}):
            client.action({'action': 'install', 'version': '0.8.10'})
        self.assertFalse(self.watch.available)
        self.assertTrue(self.watch.wake.is_set())

    def test_only_owner_receives_cached_version_with_no_rpc_on_state_request(self):
        handler = object.__new__(api.Handler)
        handler.path = '/api/state'
        handler.send_json = lambda response, code=200: (code, response)
        self.enterContext(patch.object(api, 'full_state', side_effect=dict))
        self.enterContext(patch.object(api.first_run, 'administrator', return_value='owner'))
        self.enterContext(patch.object(api.first_run, 'recovery_available', return_value=False))
        self.enterContext(patch.object(api.first_run, 'pending', return_value=False))
        self.watch.available = '0.8.10'
        with patch.object(client, 'rpc', side_effect=AssertionError('status on a state request')):
            handler.session = lambda: None
            self.assertEqual(handler.do_GET()[0], 401)
            handler.session = lambda: {'user': 'viewer'}
            self.assertEqual(handler.do_GET(), (200, {}))
            handler.session = lambda: {'user': 'owner'}
            self.assertEqual(handler.do_GET(), (200, {'update_available': '0.8.10'}))
            self.watch.available = ''
            self.assertEqual(handler.do_GET(), (200, {}))
