import contextlib
import io
import os
import pty
import select
import struct
import termios
import threading
import time
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from scripts import ultrasonic_monitor as monitor


def response(address, value):
    body = struct.pack(">BBBH", address, 3, 2, value)
    return body + struct.pack("<H", monitor.crc16(body))


class SensorEmulator:
    """Fake E09 over a PTY: exercises the real serial and frame parser."""
    def __init__(self, master, drop_second_channel_7=False):
        self.master = master
        self.requests = []
        self.drop_second_channel_7 = drop_second_channel_7
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join(2)

    def run(self):
        buf = bytearray()
        while not self.stop.is_set():
            if not select.select([self.master], [], [], .05)[0]:
                continue
            try:
                buf.extend(os.read(self.master, 4096))
            except OSError:
                return
            while len(buf) >= 8:
                request = bytes(buf[:8])
                del buf[:8]
                address, function, register, count = struct.unpack(">BBHH", request[:6])
                if function != 3 or count != 1 or monitor.crc16(request[:6]) != int.from_bytes(request[6:], "little"):
                    continue
                self.requests.append(register)
                if self.drop_second_channel_7 and register == 0x010C and self.requests.count(register) == 2:
                    continue
                values = {0x0200: 1, 0x0201: 3, 0x0202: 0,
                          0x0106: 500, 0x0107: 600, 0x0109: 700,
                          0x010A: 800, 0x010C: 0xFFFD, 0x010D: 900}
                answer = response(address, values[register])
                # Exercise partial frame reads rather than assuming one read per reply.
                os.write(self.master, answer[:3])
                time.sleep(.002)
                os.write(self.master, answer[3:])


class UltrasonicMonitorTests(unittest.TestCase):
    def test_known_read_frame_and_fragmented_crc_checked_reply(self):
        self.assertEqual(monitor.read_request(1, 0x0200).hex(), "01030200000185b2")
        frame = response(1, 775)
        partial = bytearray(frame[:3])
        self.assertIsNone(monitor.take_reply(partial, 1))
        partial.extend(frame[3:])
        self.assertEqual(monitor.take_reply(partial, 1), 775)
        corrupted = bytearray(frame)
        corrupted[-1] ^= 0x10
        self.assertIsNone(monitor.take_reply(corrupted, 1))

    def test_exception_and_invalid_values_never_become_distances(self):
        body = bytes((1, 0x83, 2))
        frame = bytearray(body + struct.pack("<H", monitor.crc16(body)))
        with self.assertRaisesRegex(monitor.ProtocolError, "0x02"):
            monitor.take_reply(frame, 1)
        for value in (0, 0xFFFD, 0xFFFE, 0xFFFF):
            self.assertNotIn(" cm", monitor.reading_text(value, "mm"))
        self.assertIn("无回波", monitor.reading_text(0xFFFD, "mm"))
        self.assertIn("同频干扰", monitor.reading_text(0xFFFE, "us"))
        self.assertIn("50.0 cm", monitor.reading_text(500, "mm"))
        self.assertIn("50.0 cm", monitor.reading_text(2875, "us"))

    def test_stale_values_are_not_displayed_as_current(self):
        page = monitor.format_page({2: {"value": 500, "at": 1, "error": None}}, "/dev/test", "mm", now=5)
        self.assertIn("数据过期", page)
        self.assertNotIn("50.0 cm", page)

    def test_motor_port_is_never_opened(self):
        with self.assertRaisesRegex(ValueError, "电机控制器串口"):
            with monitor.SerialPort("/dev/ttyVIZ1"):
                self.fail("motor port must not be opened")

    def test_connected_wifi_is_selected_without_changing_routes(self):
        reply = SimpleNamespace(stdout="enp1s0:ethernet:connected\nwlo1:wifi:connected\np2p-dev-wlo1:wifi-p2p:disconnected\n")
        with patch.object(monitor.subprocess, "run", return_value=reply) as run:
            self.assertEqual(monitor.connected_wifi_interface(), "wlo1")
        self.assertEqual(run.call_args.args[0][0], "nmcli")
        self.assertNotIn("modify", run.call_args.args[0])

    def test_real_serial_loop_reads_confirmed_channels_only_and_restores_settings(self):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        original = termios.tcgetattr(slave)
        output = io.StringIO()
        with SensorEmulator(master) as sensor, contextlib.redirect_stdout(output):
            monitor.monitor(os.ttyname(slave), 1, 9600, .25, 0, "raw", 1, False)
        self.assertEqual(termios.tcgetattr(slave), original)
        self.assertEqual(sensor.requests, [0x0200, 0x0201, 0x0202, 0x0107, 0x010C,
                                           0x0109, 0x010A, 0x0106, 0x010D])
        for label in ("前中", "后中", "左前", "左后", "右前", "右后"):
            self.assertIn(label, output.getvalue())
        self.assertIn("0xFFFD 无回波", output.getvalue())

    def test_timeout_replaces_previous_sample_instead_of_reusing_it(self):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        output = io.StringIO()
        with SensorEmulator(master, drop_second_channel_7=True), contextlib.redirect_stdout(output):
            monitor.monitor(os.ttyname(slave), 1, 9600, .25, 0, "raw", 2, False)
        pages = output.getvalue().strip().split("\n\n")
        self.assertIn("0xFFFD 无回波", pages[0])
        self.assertIn("通信超时", pages[-1])
        self.assertNotIn("0xFFFD 无回波", pages[-1])

    def test_interrupt_restores_serial_settings(self):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        original = termios.tcgetattr(slave)
        with self.assertRaises(KeyboardInterrupt):
            with monitor.SerialPort(os.ttyname(slave)):
                raise KeyboardInterrupt
        self.assertEqual(termios.tcgetattr(slave), original)


if __name__ == "__main__":
    unittest.main()
