import errno
import os
from pathlib import Path
import pty
import tempfile
import termios
import unittest
from unittest.mock import patch

from car_base import ultrasonic_data as data
from scripts import ultrasonic_bridge
from test_ultrasonic_monitor import SensorEmulator


class UltrasonicWebTests(unittest.TestCase):
    def test_cli_applies_poll_gap_and_preserves_the_default(self):
        for arguments, expected in (([], .020), (['--poll-gap-ms', '5'], .005)):
            with self.subTest(arguments=arguments):
                with patch('sys.argv', ['ultrasonic_bridge.py', *arguments]):
                    with patch.object(ultrasonic_bridge, 'collect') as collect:
                        ultrasonic_bridge.main()
                self.assertEqual(collect.call_args.kwargs['interval'], expected)
                self.assertFalse(collect.call_args.kwargs['grouped'])

    def test_six_confirmed_channels_and_exception_values(self):
        self.assertEqual([(key, ch) for key, _, ch in data.SENSORS], [
            ('front', 2), ('rear', 7), ('left_front', 4), ('left_rear', 5),
            ('right_front', 1), ('right_rear', 8)])
        for raw, expected in [(500, 'ok'), (None, 'timeout'), (0, 'invalid'),
                              (0xFFFD, 'no_echo'), (0xFFFE, 'interference'), (0xFFFF, 'invalid')]:
            self.assertEqual(data.classify(raw), expected)

    def test_snapshot_returns_estimate_and_never_returns_stale_or_invalid_distance(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'status.json'
            rows = {'front': data.sample(500, now=10), 'rear': data.sample(0xFFFD, now=10),
                    'left_front': data.sample(None, now=10), 'left_rear': data.sample(900, now=1)}
            data.write_snapshot(path, 'online', rows, now=10)
            value = data.read_snapshot(path, now=10.5)
            result = {row['id']: row for row in value['sensors']}
            self.assertFalse(value['unit_confirmed'])
            self.assertEqual(result['front']['distance_cm_estimate'], 50.0)
            self.assertEqual(result['rear']['state'], 'no_echo')
            self.assertEqual(result['left_front']['state'], 'timeout')
            self.assertEqual(result['left_rear']['state'], 'stale')
            for key in ('rear', 'left_front', 'left_rear'):
                self.assertIsNone(result[key]['distance_cm_estimate'])
            expired = data.read_snapshot(path, now=15)
            self.assertEqual(expired['state'], 'stale')
            self.assertTrue(all(row['distance_cm_estimate'] is None for row in expired['sensors']))

    def test_missing_or_malformed_snapshot_is_offline(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'status.json'
            self.assertEqual(data.read_snapshot(path)['state'], 'offline')
            path.write_text('{')
            self.assertEqual(data.read_snapshot(path)['state'], 'offline')

    def test_busy_port_is_reported_and_retried_without_old_readings(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'status.json'
            with patch.object(ultrasonic_bridge, 'SerialPort', side_effect=OSError(errno.EBUSY, 'busy')) as port:
                with patch.object(ultrasonic_bridge.time, 'sleep', side_effect=KeyboardInterrupt) as wait:
                    with self.assertRaises(KeyboardInterrupt):
                        ultrasonic_bridge.collect('/dev/example', path)
            value = data.read_snapshot(path)
            self.assertEqual(value['state'], 'offline')
            self.assertIn('串口正被其他程序使用', value['message'])
            self.assertTrue(all(row['distance_cm_estimate'] is None for row in value['sensors']))
            self.assertEqual(port.call_count, 1)
            wait.assert_called_once_with(3.0)

    def test_collector_recovers_when_busy_port_becomes_available(self):
        class Port:
            reads = 0
            def __enter__(self):
                return self
            def __exit__(self, *_):
                pass
            def read_register(self, address, register, timeout):
                if self.reads >= 6:
                    raise KeyboardInterrupt
                self.reads += 1
                return 500
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'status.json'
            with patch.object(ultrasonic_bridge, 'SerialPort', side_effect=[OSError(errno.EBUSY, 'busy'), Port()]) as port:
                with patch.object(ultrasonic_bridge.time, 'sleep') as wait, patch.object(ultrasonic_bridge, 'check_identity'):
                    with self.assertRaises(KeyboardInterrupt):
                        ultrasonic_bridge.collect('/dev/example', path, interval=0)
            value = data.read_snapshot(path)
            self.assertEqual(port.call_count, 2)
            wait.assert_called_once_with(3.0)
            self.assertEqual(value['state'], 'online')
            self.assertTrue(all(row['distance_cm_estimate'] == 50 for row in value['sensors']))

    def test_collector_reads_each_channel_through_serial_and_restores_port(self):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        original = termios.tcgetattr(slave)
        with tempfile.TemporaryDirectory() as directory, SensorEmulator(master) as sensor:
            path = Path(directory)/'status.json'
            ultrasonic_bridge.collect(os.ttyname(slave), path, cycles=1, timeout=.25, interval=0)
            value = data.read_snapshot(path)
        self.assertEqual(termios.tcgetattr(slave), original)
        self.assertEqual(sensor.requests, [0x0200, 0x0201, 0x0202, 0x0107, 0x010C,
                                           0x0109, 0x010A, 0x0106, 0x010D])
        self.assertEqual(len(value['sensors']), 6)
        result = {row['id']: row for row in value['sensors']}
        self.assertEqual(result['front']['distance_cm_estimate'], 60.0)
        self.assertEqual(result['rear']['state'], 'no_echo')
        self.assertIsNone(result['rear']['distance_cm_estimate'])


if __name__ == '__main__':
    unittest.main()
