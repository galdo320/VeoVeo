"""The isolated Mac performance test must respect the same recorder priorities."""
import unittest
from unittest.mock import Mock, patch

from macos.Service.benchmark import TrialLoad


class MacTrialLoadTests(unittest.TestCase):
    def test_brief_cpu_or_camera_pressure_suspends_and_resumes_the_same_caption(self):
        sample = Mock()
        cameras = [dict(id='sample' + str(i), recording=True) for i in range(4)]
        readings = ['', 'cpu', 'recording', 'write', '']
        sample.pressure.side_effect = readings
        load = TrialLoad(sample, cameras)
        for reason in readings:
            self.assertFalse(load.cancel())
            self.assertEqual(load.pause(), bool(reason))
            sample.pressure.assert_called_with(cameras)
        self.assertEqual(sample.pressure.call_count, len(readings))

    def test_low_memory_cancels_even_when_already_suspended(self):
        sample = Mock()
        sample.pressure.side_effect = ['cpu', 'memory']
        load = TrialLoad(sample, [])
        self.assertFalse(load.cancel())
        self.assertTrue(load.pause())
        self.assertTrue(load.cancel())

    def test_total_wait_is_bounded_even_if_recording_never_recovers(self):
        sample = Mock()
        sample.pressure.return_value = 'recording'
        with patch('macos.Service.benchmark.time.monotonic', side_effect=[10, 154, 155]):
            load = TrialLoad(sample, [])
            self.assertFalse(load.cancel())
            self.assertTrue(load.pause())
            self.assertTrue(load.cancel())
