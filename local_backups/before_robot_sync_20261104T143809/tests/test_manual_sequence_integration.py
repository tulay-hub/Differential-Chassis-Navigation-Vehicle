import time
import unittest

from car_base.api_client import ApiError, CarClient
from tests.web_test_support import Simulation


class ManualSequenceIntegrationTests(unittest.TestCase):
    def test_soft_stop_rearm_over_http_and_ipc_and_explicit_stop_revokes_recovery(self):
        with Simulation() as sim:
            client=CarClient(sim.url,timeout=2)
            try:
                self.assertTrue(client.login('norco',sim.password)['manual_hold_recovery_supported'])
                end=time.monotonic()+3
                while client.status()['status']['state']!='DISABLED':
                    self.assertLess(time.monotonic(),end);time.sleep(.03)
                grant=client.acquire(manual_sequence=True)
                def command(grant,sequence):
                    return client.request('/api/v1/control/command',{
                        'lease':grant['lease'],'token':grant['token'],'sequence':sequence,'action':'forward',
                        'linear_mps':.13,'angular_radps':.2,'linear_accel_mps2':.12,'angular_accel_radps2':.4})
                for sequence in range(8):command(grant,sequence);time.sleep(.08)
                replacement=client.request('/api/v1/control/acquire',{'manual_sequence':True,
                    'recovery_epoch':grant['recovery_epoch'],'recover_lease':grant['lease']})
                self.assertNotEqual(replacement['lease'],grant['lease'])
                self.assertTrue(command(replacement,0)['accepted'])
                with self.assertRaises(ApiError):command(grant,9)
                client.lease=replacement['lease'];client.token=replacement['token'];grant=replacement
                client.release()
                # Resume before the controller completes its three zero-speed samples.
                newer=client.acquire(manual_sequence=True,recovery_epoch=grant['recovery_epoch'])
                self.assertIn('lease',newer)
                self.assertEqual(command(newer,0)['status']['state'],'RUNNING')
                client.request('/api/v1/control/stop',{})
                with self.assertRaisesRegex(ApiError,'明确停车'):
                    client.request('/api/v1/control/acquire',{'manual_sequence':True,'recovery_epoch':newer['recovery_epoch']})
                with self.assertRaises(ApiError):command(grant,9)
            finally:client.close()

    def test_five_metre_boundaries_and_sequence_deadman(self):
        with Simulation() as sim:
            client = CarClient(sim.url, timeout=2)
            try:
                metadata = client.login('norco', sim.password)
                self.assertEqual(metadata['max_point_distance_m'], 5)
                self.assertTrue(metadata['manual_sequence_supported'])
                self.assertEqual([metadata['presets'][k]['linear_mps'] for k in ('l','m','h')], [.03,.13,.25])
                self.assertEqual([metadata['presets'][k]['angular_radps'] for k in ('l','m','h')], [.12,.4,.7])
                deadline = time.monotonic()+3
                while client.status()['status']['state'] != 'DISABLED':
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(.05)

                client.acquire(target={'x_m': 5, 'y_m': 0})
                client.release()
                with self.assertRaisesRegex(ApiError, '不能超过5'):
                    client.acquire(target={'x_m': 5.01, 'y_m': 0})
                client.acquire(route=[{'x_m': 0, 'y_m': 0}, {'x_m': 5, 'y_m': 0}], loops=2)
                client.release()
                with self.assertRaisesRegex(ApiError, '闭合.*5'):
                    client.acquire(route=[{'x_m': 0, 'y_m': 0}, {'x_m': 4, 'y_m': 0}, {'x_m': 8, 'y_m': 0}], loops=2)

                grant = client.acquire(manual_sequence=True)
                self.assertTrue(grant['manual_sequence'])
                request = {'lease': grant['lease'], 'token': grant['token'], 'action': 'forward',
                           'linear_mps': .02, 'angular_radps': .08,
                           'linear_accel_mps2': .12, 'angular_accel_radps2': .4}
                self.assertTrue(client.request('/api/v1/control/command', {**request, 'sequence': 0})['accepted'])
                self.assertTrue(client.request('/api/v1/control/command', {**request, 'sequence': 2})['accepted'])
                self.assertFalse(client.request('/api/v1/control/command', {**request, 'sequence': 1})['accepted'])
                time.sleep(.5)
                with self.assertRaises(ApiError):
                    client.request('/api/v1/control/command', {**request, 'sequence': 3})
                deadline = time.monotonic()+3
                while True:
                    state = client.status()['status']
                    if state['state'] == 'DISABLED' and all(abs(v) < .1 for v in state['physical_target_rpm']):
                        break
                    self.assertLess(time.monotonic(), deadline, state)
                    time.sleep(.05)
                self.assertIsNone(state['owner'])
            finally:
                client.close()


if __name__ == '__main__':
    unittest.main()
