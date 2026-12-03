import os
from pathlib import Path
import pty
import select
import struct
import tempfile
import termios
import threading
import time
import unittest
from unittest.mock import patch

from car_base import ultrasonic_data
from scripts import ultrasonic_bridge, ultrasonic_group_probe, ultrasonic_monitor


def reply(address, values):
    body = bytes((address, 3, len(values) * 2)) + b''.join(struct.pack('>H', v) for v in values)
    return body + struct.pack('<H', ultrasonic_monitor.crc16(body))


class GroupEmulator:
    """Minimal E09 protocol emulator, including fragmented replies and a lost group."""
    def __init__(self, master, drop_second_first_group=False):
        self.master = master
        self.drop_second_first_group = drop_second_first_group
        self.requests = []
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join(2)

    def run(self):
        pending = bytearray()
        while not self.stop.is_set():
            if not select.select([self.master], [], [], .05)[0]:
                continue
            try:
                pending.extend(os.read(self.master, 4096))
            except OSError:
                return
            while len(pending) >= 8:
                packet = bytes(pending[:8])
                del pending[:8]
                address, function, register, count = struct.unpack('>BBHH', packet[:6])
                if function != 3 or ultrasonic_monitor.crc16(packet[:6]) != int.from_bytes(packet[6:], 'little'):
                    continue
                self.requests.append((register, count, time.monotonic()))
                if self.drop_second_first_group and register == 0x0106 and sum(r == 0x0106 for r, _, _ in self.requests) == 2:
                    continue
                values = {0x0200: 1, 0x0201: 3, 0x0202: 0,
                          0x0106: 510, 0x0107: 620, 0x0109: 740,
                          0x010A: 850, 0x010C: 0xFFFD, 0x010D: 0xFFFE}
                answer = reply(address, [values[register+i] for i in range(count)])
                try:
                    os.write(self.master, answer[:3])
                    time.sleep(.002)
                    os.write(self.master, answer[3:])
                except OSError:
                    return


class GroupedUltrasonicTests(unittest.TestCase):
    def test_group_reply_crc_fragmentation_and_exception(self):
        frame = reply(1, [510, 620])
        buffer = bytearray(frame[:4])
        self.assertIsNone(ultrasonic_monitor.take_reply(buffer, 1, 2))
        buffer.extend(frame[4:])
        self.assertEqual(ultrasonic_monitor.take_reply(buffer, 1, 2), [510, 620])
        corrupted = bytearray(frame)
        corrupted[-1] ^= 1
        self.assertIsNone(ultrasonic_monitor.take_reply(corrupted, 1, 2))
        body = bytes((1, 0x83, 2))
        exception = bytearray(body + struct.pack('<H', ultrasonic_monitor.crc16(body)))
        with self.assertRaises(ultrasonic_monitor.ProtocolError):
            ultrasonic_monitor.take_reply(exception, 1, 2)
        with self.assertRaises(ValueError):
            ultrasonic_monitor.read_request(1, 0x0106, 4)

    def test_api_rejects_electrical_group_conflicts_before_any_io(self):
        port = ultrasonic_monitor.SerialPort('/dev/unused')
        for register, count in ((0x0107, 3), (0x010B, 3)):
            with self.assertRaisesRegex(ValueError, '同一硬件组'):
                port.read_registers(1, register, count, .1)
        with self.assertRaisesRegex(ValueError, '范围无效'):
            port.read_registers(1, 0x010D, 2, .1)

    def test_groups_respect_e09_hardware_pairs_and_exclude_empty_ports(self):
        blocked_pairs = ({1, 5}, {2, 4}, {3, 7}, {6, 8})
        channels = []
        for group in ultrasonic_bridge.GROUPS:
            numbers = [channel for _, channel in group]
            self.assertEqual(numbers, list(range(numbers[0], numbers[0] + len(numbers))))
            self.assertLessEqual(len(numbers), 3)
            self.assertFalse(any(pair <= set(numbers) for pair in blocked_pairs))
            channels.extend(numbers)
        self.assertEqual(sorted(channels), [1, 2, 4, 5, 7, 8])

    def test_group_collection_uses_real_pty_and_keeps_same_channel_spacing(self):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        original = termios.tcgetattr(slave)
        with tempfile.TemporaryDirectory() as directory, GroupEmulator(master) as sensor:
            path = Path(directory)/'status.json'
            ultrasonic_bridge.collect(os.ttyname(slave), path, cycles=2, timeout=.25, interval=0, grouped=True)
            snapshot = ultrasonic_data.read_snapshot(path)
        self.assertEqual(termios.tcgetattr(slave), original)
        self.assertEqual([(r, n) for r, n, _ in sensor.requests],
                         [(0x0200, 1), (0x0201, 1), (0x0202, 1),
                          (0x0106, 2), (0x0109, 2), (0x010C, 2)] * 1 +
                         [(0x0106, 2), (0x0109, 2), (0x010C, 2)])
        for register in (0x0106, 0x0109, 0x010C):
            times = [t for r, _, t in sensor.requests if r == register]
            self.assertGreaterEqual(times[1] - times[0], .190)
        rows = {row['id']: row for row in snapshot['sensors']}
        self.assertEqual(rows['right_front']['raw'], 510)
        self.assertEqual(rows['front']['raw'], 620)
        self.assertEqual(rows['left_front']['raw'], 740)
        self.assertEqual(rows['left_rear']['raw'], 850)
        self.assertEqual(rows['rear']['state'], 'no_echo')
        self.assertEqual(rows['right_rear']['state'], 'interference')
        self.assertIsNone(rows['rear']['distance_cm_estimate'])
        self.assertIsNone(rows['right_rear']['distance_cm_estimate'])

    def test_group_timeout_replaces_both_old_values(self):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        with tempfile.TemporaryDirectory() as directory, GroupEmulator(master, True):
            path = Path(directory)/'status.json'
            ultrasonic_bridge.collect(os.ttyname(slave), path, cycles=2, timeout=.06, interval=0, grouped=True)
            snapshot = ultrasonic_data.read_snapshot(path)
        rows = {row['id']: row for row in snapshot['sensors']}
        self.assertEqual(rows['right_front']['state'], 'timeout')
        self.assertEqual(rows['front']['state'], 'timeout')
        self.assertIsNone(rows['right_front']['raw'])
        self.assertIsNone(rows['front']['distance_cm_estimate'])
        self.assertEqual(rows['left_front']['raw'], 740)

    def test_bounded_probe_reports_rate_and_status_without_touching_services(self):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        original = termios.tcgetattr(slave)
        with tempfile.TemporaryDirectory() as directory, GroupEmulator(master):
            # The test process itself holds the PTY slave; a local fake fuser
            # makes this simulated owner invisible to the child test process.
            fake_fuser = Path(directory)/'fuser'
            fake_fuser.write_text('#!/bin/sh\nexit 1\n')
            fake_fuser.chmod(0o755)
            env = {'PATH': directory + os.pathsep + os.environ.get('PATH', '')}
            with patch.dict(os.environ, env):
                result = ultrasonic_group_probe.probe(os.ttyname(slave), seconds=1.2)
        self.assertEqual(termios.tcgetattr(slave), original)
        rows = {row['id']: row for row in result['channels']}
        self.assertEqual(len(rows), 6)
        self.assertTrue(all(0 < row['update_hz'] <= 5.1 for row in rows.values()))
        self.assertGreater(rows['front']['states'].get('ok', 0), 0)
        self.assertEqual(rows['front']['raw_median'], 620)
        self.assertGreater(rows['rear']['states'].get('no_echo', 0), 0)
        self.assertGreater(rows['right_rear']['states'].get('interference', 0), 0)


if __name__ == '__main__':
    unittest.main()
