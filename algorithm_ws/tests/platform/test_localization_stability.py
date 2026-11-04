"""Localization history must depend on elapsed time, not status query rate."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from h7_web_gateway.h7_gateway_runtime import GatewayRuntime


class LocalizationStabilityTests(unittest.TestCase):
    def setUp(self):
        ros = SimpleNamespace(localization_evidence=lambda: {
            'initialized': True, 'covariance_ok': True})
        self.runtime = GatewayRuntime(None, None, ros, None, None, None, None)
        self.runtime.resolved = {'test_map': True}
        self.snapshot = {'data_ready': True,
                         'pose': {'x_m': 1., 'y_m': 2., 'yaw_rad': .3}}
        self.base = {'state': 'DISABLED', 'owner': None, 'feedback_age_s': .05}
        self.clock = 100.
        self.time_patch = patch('h7_web_gateway.h7_gateway_runtime.time.monotonic',
                                side_effect=lambda: self.clock)
        self.scan_patch = patch('h7_web_gateway.h7_gateway_runtime.scan_alignment',
                                return_value={'passes': True, 'ratio': 1., 'samples': 100})
        self.time_patch.start()
        self.scan_patch.start()

    def tearDown(self):
        self.scan_patch.stop()
        self.time_patch.stop()
        self.runtime.pool.shutdown(wait=True)

    def observe(self, elapsed):
        self.clock = 100. + elapsed
        self.runtime._refresh_localization(self.snapshot, self.base)

    def test_stationary_pose_becomes_stable_at_low_and_high_query_rates(self):
        for hz in (5, 20, 50, 100):
            with self.subTest(hz=hz):
                self.runtime.poses.clear()
                for i in range(2*hz):
                    self.observe(i/hz)
                    self.assertFalse(self.runtime.localization['stable'])
                self.observe(2.)
                self.assertTrue(self.runtime.localization['stable'])
                for i in range(2*hz+1, 10*hz):
                    self.observe(i/hz)
                    self.assertTrue(self.runtime.localization['stable'])
                duration = self.runtime.poses[-1][0]-self.runtime.poses[0][0]
                self.assertGreaterEqual(duration, 2.)
                self.assertLessEqual(duration, 4.)

    def test_more_queries_cannot_make_less_than_two_seconds_stable(self):
        for i in range(1000):
            self.observe(i/1000.)
        self.assertFalse(self.runtime.localization['stable'])

    def test_pose_jump_remains_unstable_until_it_leaves_the_window(self):
        for i in range(251):
            self.observe(i/100.)
        self.assertTrue(self.runtime.localization['stable'])
        self.snapshot['pose']['x_m'] += .2
        self.observe(2.51)
        self.assertFalse(self.runtime.localization['stable'])
        for i in range(252, 651):
            self.observe(i/100.)
        self.assertFalse(self.runtime.localization['stable'])
        self.observe(6.51)
        self.assertTrue(self.runtime.localization['stable'])

    def test_motion_or_stale_feedback_clears_history_and_requires_new_window(self):
        for invalid in ({'state': 'RUNNING'}, {'owner': 'other'}, {'feedback_age_s': .4}):
            with self.subTest(invalid=invalid):
                self.runtime.poses.clear()
                for i in range(251):
                    self.observe(i/100.)
                self.assertTrue(self.runtime.localization['stable'])
                valid = dict(self.base)
                self.base.update(invalid)
                self.observe(2.51)
                self.assertFalse(self.runtime.localization['stable'])
                self.assertEqual(len(self.runtime.poses), 0)
                self.base = valid
                self.observe(2.52)
                self.assertFalse(self.runtime.localization['stable'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
