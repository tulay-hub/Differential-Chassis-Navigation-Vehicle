"""Failed navigation is explained without silently revoking a healthy localization."""
from copy import deepcopy
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from h7_web_gateway.h7_gateway_core import JobRegistry
from h7_web_gateway.h7_gateway_runtime import GatewayRuntime


class NavigationEndStateTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.snapshot = {'data_ready': True,
                         'pose': {'frame_id': 'map', 'x_m': 3., 'y_m': 2., 'yaw_rad': .2}}
        self.jobs = JobRegistry()
        self.ros = SimpleNamespace(unresolved=lambda: False)
        self.manager = SimpleNamespace(log_directory=self.folder.name, running=lambda _: True)
        self.runtime = GatewayRuntime(None, SimpleNamespace(snapshot=lambda: deepcopy(self.snapshot)),
                                      self.ros, self.manager, SimpleNamespace(stop=lambda _: None),
                                      self.jobs, None)
        self.runtime.localization.update(initialized=True, covariance_ok=True,
                                         operator_confirmed=True, stable=True)
        self.runtime.confirmed_pose = {'x_m': 1., 'y_m': 2., 'yaw_rad': .2}
        self.state = {'readiness': {'inputs_ready': True, 'map_loaded': True, 'velocity_bridge_ready': True},
                      'base_control': {'state': 'DISABLED', 'allow_motion': True, 'owner': None,
                                       'feedback_age_s': .05},
                      'bridge': {'source_id': 'bridge', 'age_s': .1}}
        self.runtime.status = lambda: {**deepcopy(self.state),
                                      'localization': deepcopy(self.runtime.localization)}

    def tearDown(self):
        self.runtime.pool.shutdown(wait=True)
        self.jobs.close()
        self.folder.cleanup()

    def test_aborted_job_keeps_verified_session_but_requires_new_parked_window(self):
        self.ros.navigate = lambda *args: 'ABORTED'
        job, _ = self.jobs.create('navigate', 'test_request_001', {})
        self.runtime.active_job = job['job_id']
        self.runtime._motion_worker(job['job_id'], 1, [{}], 600, 120)
        self.assertEqual(self.jobs.get(job['job_id'])['state'], 'ABORTED')
        self.assertTrue(self.runtime.localization['operator_confirmed'])
        self.assertEqual(self.runtime.confirmed_pose, self.snapshot['pose'])
        self.assertFalse(self.runtime.localization['stable'])
        self.assertEqual(len(self.runtime.poses), 0)

    def test_localization_loss_does_not_retain_confirmation(self):
        for kind in ('data', 'covariance', 'input', 'base', 'owner'):
            with self.subTest(kind=kind):
                self.runtime.localization.update(operator_confirmed=True, covariance_ok=True)
                self.snapshot['data_ready'] = kind != 'data'
                self.runtime.localization['covariance_ok'] = kind != 'covariance'
                self.state['readiness']['inputs_ready'] = kind != 'input'
                self.state['base_control']['feedback_age_s'] = .4 if kind == 'base' else .05
                self.state['base_control']['owner'] = 'foreign' if kind == 'owner' else None
                self.assertFalse(self.runtime._settle_localization_after_motion())
                self.assertFalse(self.runtime.localization['operator_confirmed'])

    def test_successful_job_keeps_verified_session(self):
        self.ros.navigate = lambda *args: 'SUCCEEDED'
        self.runtime.interlock.hold = lambda *args: True
        job, _ = self.jobs.create('navigate', 'test_request_002', {})
        self.runtime.active_job = job['job_id']
        self.runtime._motion_worker(job['job_id'], 1, [{}], 600, 120)
        self.assertEqual(self.jobs.get(job['job_id'])['state'], 'SUCCEEDED')
        self.assertTrue(self.runtime.localization['operator_confirmed'])
        self.assertFalse(self.runtime.localization['stable'])

    def test_missing_confirmation_is_never_created_automatically(self):
        self.runtime.localization['operator_confirmed'] = False
        self.assertFalse(self.runtime._settle_localization_after_motion())

    def test_manual_control_still_revokes_confirmation(self):
        self.runtime.dispatch('manual_control', {})
        self.assertFalse(self.runtime.localization['operator_confirmed'])

    def test_failure_reason_uses_current_leg_not_old_collision(self):
        path = Path(self.folder.name)/'navigation.log'
        path.write_text('[controller_server-1] [WARN] [1793620000.123] [controller_server]: '
                        'RegulatedPurePursuitController detected collision ahead!\n'
                        '[controller_server-1] [ERROR] [1793621000.123] [controller_server]: '
                        'Controller patience exceeded\n')
        self.assertIn('无法生成有效速度', self.runtime._navigation_failure_reason(1793620500))
        self.assertIn('碰撞', self.runtime._navigation_failure_reason(1793619999))

    def test_control_failures_report_feedback_and_bridge_separately(self):
        self.state['base_control']['feedback_age_s'] = .31
        self.assertEqual(self.runtime._control_issue(self.state)[0], 'BASE_FEEDBACK_STALE')
        self.state['base_control']['feedback_age_s'] = .05
        self.state['readiness']['velocity_bridge_ready'] = False
        self.assertEqual(self.runtime._control_issue(self.state)[0], 'VELOCITY_BRIDGE_STALE')
        self.state['readiness']['velocity_bridge_ready'] = True
        self.state['base_control']['owner'] = 'foreign'
        self.assertEqual(self.runtime._control_issue(self.state)[0], 'FOREIGN_OWNER')


if __name__ == '__main__':
    unittest.main(verbosity=2)
