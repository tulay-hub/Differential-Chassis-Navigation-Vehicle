import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from car_base.model import action_velocity, load_config
from car_base.web_server import WebApp, WEB_PRESETS

ROOT = Path(__file__).resolve().parents[1]


class FakeClient:
    def __init__(self):
        self.owner_id = 'simulated-owner'
        self.operations = []
        self.status = {'allow_motion': True, 'motion_profile': None, 'feedback_age_s': .01,
                       'state': 'DISABLED', 'owner': None, 'process_id': 1,
                       'odometry': {'x_m': 0, 'y_m': 0, 'yaw_rad': 0}}

    def call(self, op, **kwargs):
        self.operations.append((op, kwargs))
        if op == 'velocity':
            self.status.update(state='RUNNING', owner=self.owner_id)
        elif op == 'stop':
            self.status.update(state='DISABLED', owner=None)
        return copy.deepcopy(self.status)

    def __exit__(self, *args):
        pass


class ManualSequenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='manual_sequence_')
        self.addCleanup(self.temp.cleanup)
        self.app = WebApp(load_config(ROOT/'config/base_controller.json'), {}, map_store=Path(self.temp.name)/'maps')
        self.client = FakeClient()
        self.app.read_status = lambda: copy.deepcopy(self.client.status)
        self.now = 100.0
        self.clock = patch('car_base.web_server.time.monotonic', side_effect=lambda: self.now)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.client_patch = patch('car_base.web_server.Client', return_value=self.client)
        self.client_patch.start()
        self.addCleanup(self.client_patch.stop)

    def request(self, grant, sequence=None, action='forward'):
        value = {'lease': grant['lease'], 'token': grant['token'], 'action': action,
                 'linear_mps': .02, 'angular_radps': .08,
                 'linear_accel_mps2': .12, 'angular_accel_radps2': .4}
        if sequence is not None:
            value['sequence'] = sequence
        return value

    def test_out_of_order_and_duplicate_commands_do_not_move_or_renew(self):
        grant = self.app.acquire('test', manual_sequence=True)
        self.assertTrue(grant['manual_sequence'])
        self.now = 100.1
        self.assertTrue(self.app.command('test', self.request(grant, 2))['accepted'])
        deadline = self.app.lease['deadline']
        self.now = 100.2
        self.assertFalse(self.app.command('test', self.request(grant, 1, 'backward'))['accepted'])
        self.assertFalse(self.app.command('test', self.request(grant, 2, 'backward'))['accepted'])
        self.assertEqual(self.app.lease['deadline'], deadline)
        self.assertEqual(len([op for op, _ in self.client.operations if op == 'velocity']), 1)
        self.now = 100.3
        self.assertTrue(self.app.command('test', self.request(grant, 3, 'backward'))['accepted'])
        self.assertLess(self.client.operations[-1][1]['v'], 0)

    def test_only_held_manual_acquires_during_resumable_stopping(self):
        self.client.status.update(state='STOPPING',manual_resume_allowed=True)
        self.assertTrue(self.app.acquire('test',manual_sequence=True)['manual_sequence'])
        self.app.command('test',self.request({'lease':self.app.lease['id'],'token':self.app.lease['token']},0))
        self.assertTrue(self.client.operations[-1][1]['manual_rearm'])
        self.app.operation('test','release',{'lease':self.app.lease['id']})
        self.client.status.update(state='STOPPING',manual_resume_allowed=True)
        self.assertTrue(self.app.acquire('test',duration_s=1,manual_sequence=True)['waiting'])
        self.assertTrue(self.app.acquire('test',target={'x_m':.2,'y_m':0})['waiting'])
        self.client.status['manual_resume_allowed']=False
        self.assertTrue(self.app.acquire('test',manual_sequence=True)['waiting'])

    def test_global_stop_invalidates_held_recovery_but_allows_new_explicit_input(self):
        grant=self.app.acquire('test',manual_sequence=True)
        self.app.command('test',self.request(grant,0))
        self.app.observer=self.client
        self.app.operation('test','stop',{})
        with self.assertRaisesRegex(ValueError,'明确停车'):
            self.app.acquire('test',manual_sequence=True,recovery_epoch=grant['recovery_epoch'])
        self.assertIn('lease',self.app.acquire('test',manual_sequence=True))

    def test_atomic_held_recovery_replaces_only_matching_session_and_lease(self):
        grant=self.app.acquire('test',manual_sequence=True)
        self.app.command('test',self.request(grant,0))
        for identity,lease in [('other',grant['lease']),('test','wrong')]:
            with self.assertRaisesRegex(ValueError,'已有网页'):
                self.app.acquire(identity,manual_sequence=True,recovery_epoch=grant['recovery_epoch'],recover_lease=lease)
            self.assertEqual(self.app.lease['id'],grant['lease'])
        newer=self.app.acquire('test',manual_sequence=True,recovery_epoch=grant['recovery_epoch'],recover_lease=grant['lease'])
        self.assertNotEqual(newer['lease'],grant['lease'])
        with self.assertRaisesRegex(ValueError,'已失效'):self.app.command('test',self.request(grant,1))
        self.app.operation('test','release',{'lease':grant['lease']})
        self.assertEqual(self.app.lease['id'],newer['lease'])
        self.assertTrue(self.app.command('test',self.request(newer,0))['accepted'])

    def test_expired_or_released_lease_cannot_restart_from_delayed_command(self):
        grant = self.app.acquire('test', manual_sequence=True)
        self.now = 100.1
        self.app.command('test', self.request(grant, 0))
        self.now = 100.36
        with self.assertRaisesRegex(ValueError, '过期'):
            self.app.command('test', self.request(grant, 1))
        self.assertIsNone(self.app.lease)
        with self.assertRaisesRegex(ValueError, '已失效'):
            self.app.command('test', self.request(grant, 2))
        self.assertEqual(len([op for op, _ in self.client.operations if op == 'velocity']), 1)
        self.assertIn('stop', [op for op, _ in self.client.operations])

    def test_release_rejects_inflight_commands_and_bad_sequence_stops(self):
        grant = self.app.acquire('test', manual_sequence=True)
        self.now = 100.1
        self.app.command('test', self.request(grant, 0))
        self.app.operation('test', 'release', {'lease': grant['lease']})
        with self.assertRaisesRegex(ValueError, '已失效'):
            self.app.command('test', self.request(grant, 1))
        self.assertEqual(len([op for op, _ in self.client.operations if op == 'velocity']), 1)

    def test_legacy_one_time_token_remains_compatible(self):
        grant = self.app.acquire('test')
        self.now = 100.1
        reply = self.app.command('test', self.request(grant))
        self.assertNotEqual(reply['token'], grant['token'])
        with self.assertRaisesRegex(ValueError, '过期'):
            self.app.command('test', self.request(grant))

    def test_sequence_protocol_rejected_for_point_goals(self):
        with self.assertRaisesRegex(ValueError, '仅适用于'):
            self.app.acquire('test', target={'x_m': .1, 'y_m': 0}, manual_sequence=True)

    def test_invalid_sequence_stops_the_existing_lease(self):
        grant = self.app.acquire('test', manual_sequence=True)
        self.now = 100.1
        self.app.command('test', self.request(grant, 0))
        with self.assertRaisesRegex(ValueError, '序号'):
            self.app.command('test', self.request(grant, -1))
        self.assertIsNone(self.app.lease)
        self.assertIn('stop', [op for op, _ in self.client.operations])

    def test_web_presets_obey_body_and_wheel_limits(self):
        for key, (_, speed) in WEB_PRESETS.items():
            speed.checked(self.app.cfg)
            for action in ('forward','backward','spin_left','spin_right','arc_left','arc_right'):
                with self.subTest(preset=key, action=action):
                    requested=speed.action_request(action,self.app.cfg)
                    v,w=action_velocity(action,requested['speed'],requested['turn_rate'])
                    rpm=self.app.geometry.limited_rpm(v,w,self.app.cfg['limits'])
                    self.assertLessEqual(max(map(abs,rpm)),40)


if __name__ == '__main__':
    unittest.main()
