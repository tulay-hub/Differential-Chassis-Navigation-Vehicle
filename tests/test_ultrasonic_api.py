"""Exercise authenticated ultrasonic HTTP access against the simulated chassis."""

import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from car_base.ultrasonic_data import sample, write_snapshot
from integration_web_control import Browser
from web_test_support import Simulation


class UltrasonicApiTests(unittest.TestCase):
    def test_authenticated_live_snapshot_then_stale_without_chassis_motion(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'status.json'
            now = time.monotonic()
            readings = {'front': sample(520, now), 'rear': sample(0xFFFD, now)}
            write_snapshot(path, 'online', readings, now=now)
            with patch.dict(os.environ, {'CAR_ULTRASONIC_SNAPSHOT': str(path)}), Simulation() as sim:
                browser = Browser(sim.url)
                self.assertEqual(browser.call('/api/v1/ultrasonic')[0], 401)
                browser.login(sim.password)
                code, result = browser.call('/api/v1/ultrasonic')
                self.assertEqual(code, 200)
                sensors = {row['id']: row for row in result['sensors']}
                self.assertEqual(sensors['front']['distance_cm_estimate'], 52.0)
                self.assertEqual(sensors['rear']['state'], 'no_echo')
                self.assertFalse(result['unit_confirmed'])
                code, base = browser.call('/api/status')
                self.assertEqual(code, 200)
                self.assertEqual(base['status']['state'], 'DISABLED')
                write_snapshot(path, 'online', readings, now=time.monotonic()-10)
                code, expired = browser.call('/api/v1/ultrasonic')
                self.assertEqual(expired['state'], 'stale')
                self.assertTrue(all(row['distance_cm_estimate'] is None for row in expired['sensors']))


if __name__ == '__main__':
    unittest.main()
