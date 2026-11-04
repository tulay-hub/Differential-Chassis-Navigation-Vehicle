import contextlib
import importlib.util
import pathlib
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
import zlac_wheel_control as c


class Clock:
    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        self.now += 0.001
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class FakeBus:
    def __init__(self, fail=None):
        self.calls = []
        self.enabled = False
        self.control = 0
        self.watchdog = 0
        self.targets = [0, 0]
        self.position = [52278, -15093]
        self.fail = fail
        self.failed = False
        self.initial_running = False
        self.extra_right_motion = False

    def read(self, name):
        self.calls.append(("read", name))
        if name == "feedback":
            moving = self.enabled and any(self.targets)
            if self.fail == "feedback" and moving and not self.failed:
                self.failed = True
                raise c.ControlError("injected feedback timeout")
            rpm = list(self.targets) if self.enabled else [0, 0]
            if self.initial_running:
                rpm[0] = 3
            if self.extra_right_motion and moving:
                rpm[1] = 2
            for i in range(2):
                self.position[i] += rpm[i] * 3
            state = 0x4040 if self.enabled else 0
            state |= (0x100 if rpm[0] else 0) | (1 if rpm[1] else 0)
            v = [26057, 5296, state, 0x0605, 0x1717, 0, 0]
            for pos in self.position:
                v += [(pos >> 16) & 65535, pos & 65535]
            return v + [round(rpm[0]*10) & 65535, round(rpm[1]*10) & 65535, 0, 0, 0, 261]
        return {"mode_sync": [3, self.control, 1], "resolution": [1],
                "ramps": [100]*6, "watchdog": [self.watchdog],
                "targets": [v & 65535 for v in self.targets]}[name]

    def write_register(self, addr, value):
        self.calls.append(("write", addr, value))
        if addr == 0x2000:
            self.watchdog = value
        elif addr == 0x200E:
            self.control = value
            self.enabled = value == 8
        # Simulate the drive accepting the command but losing its acknowledgement.
        if ((self.fail == "enable_ack" and addr == 0x200E and value == 8) or
                (self.fail == "watchdog_ack" and addr == 0x2000)) and not self.failed:
            self.failed = True
            raise c.ControlError("injected acknowledgement loss")

    def speeds(self, left, right):
        self.calls.append(("speeds", left, right))
        self.targets = [left, right]
        if self.fail == "zero_ack" and left == right == 0 and not self.failed:
            self.failed = True
            raise c.ControlError("injected zero-speed acknowledgement loss")


class WheelControlTest(unittest.TestCase):
    def setUp(self):
        self.context = contextlib.ExitStack()
        self.addCleanup(self.context.close)
        self.events = []
        self.context.enter_context(patch.object(c, "emit", side_effect=lambda **x: self.events.append(x)))
        clock = Clock()
        self.context.enter_context(patch.object(c.time, "monotonic", side_effect=clock.monotonic))
        self.context.enter_context(patch.object(c.time, "sleep", side_effect=clock.sleep))

    def assert_stopped(self, bus):
        self.assertEqual(bus.targets, [0, 0])
        self.assertEqual(bus.control, 7)
        self.assertFalse(bus.enabled)
        self.assertTrue(any(e.get("event") == "stop_result" and e["verified"] for e in self.events))

    def test_normal_left_jog_and_verified_stop(self):
        bus = FakeBus()
        c.jog(bus, 5, 0, 0.3)
        self.assert_stopped(bus)
        self.assertEqual(bus.watchdog, 500)
        commands = [x for x in bus.calls if x[0] == "speeds"]
        self.assertTrue(any(x == ("speeds", 5, 0) for x in commands))
        self.assertTrue(all(x[2] == 0 for x in commands))
        self.assertGreater(self.events[-1]["delta_left_counts"], 0)
        self.assertEqual(self.events[-1]["delta_right_counts"], 0)

    def test_negative_right_jog(self):
        bus = FakeBus()
        c.jog(bus, 0, -5, 0.3)
        self.assert_stopped(bus)
        self.assertLess(self.events[-1]["delta_right_counts"], 0)
        self.assertEqual(self.events[-1]["delta_left_counts"], 0)

    def test_lost_enable_ack_still_stops(self):
        bus = FakeBus("enable_ack")
        with self.assertRaises(c.ControlError):
            c.jog(bus, 5, 0, 0.3)
        self.assert_stopped(bus)
        self.assertFalse(any(x == ("speeds", 5, 0) for x in bus.calls))

    def test_first_write_ack_loss_still_stops(self):
        bus = FakeBus("watchdog_ack")
        with self.assertRaises(c.ControlError):
            c.jog(bus, 5, 0, 0.3)
        self.assert_stopped(bus)

    def test_feedback_timeout_stops(self):
        bus = FakeBus("feedback")
        with self.assertRaises(c.ControlError):
            c.jog(bus, 5, 0, 0.3)
        self.assert_stopped(bus)

    def test_unselected_wheel_motion_stops(self):
        bus = FakeBus()
        bus.extra_right_motion = True
        with self.assertRaisesRegex(c.ControlError, "right wheel"):
            c.jog(bus, 5, 0, 0.3)
        self.assert_stopped(bus)

    def test_stop_ack_loss_does_not_skip_disable(self):
        bus = FakeBus("zero_ack")
        bus.enabled = True
        bus.targets = [5, 0]
        c.stop(bus)
        self.assert_stopped(bus)

    def test_status_never_enables_or_writes(self):
        bus = FakeBus()
        c.status(bus)
        self.assertTrue(all(x[0] == "read" for x in bus.calls))

    def test_already_moving_refused_without_writes(self):
        bus = FakeBus()
        bus.initial_running = True
        with self.assertRaises(c.ControlError):
            c.jog(bus, 5, 0, 0.3)
        self.assertTrue(all(x[0] == "read" for x in bus.calls))

    def test_limits_and_nonfinite_input(self):
        for args in [(11, 0, 2), (5, 0, 6), (0, 0, 2), (5, 0, 0),
                     (float("nan"), 0, 2), (5, 0, float("inf"))]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                c.validate_jog(*args)

    def test_register_whitelist(self):
        bus = c.Bus(-1)
        for addr, value in [(0x2010, 1), (0x200E, 6), (0x2000, 0), (0x2009, 1)]:
            with self.assertRaises(ValueError):
                bus.write_register(addr, value)

    def test_write_frame_matches_manufacturer_vectors(self):
        bus = c.Bus(-1)
        frames = []
        def capture(body):
            frames.append((body + c.struct.pack("<H", c.crc16(body))).hex())
        with patch.object(bus, "exchange", side_effect=capture):
            bus.write_register(0x200E, 8)
            bus.write_register(0x200E, 7)
            bus.speeds(100, 100)
        self.assertEqual(frames, ["0106200e0008e20f", "0106200e0007a20b", "0110208800020400640064239c"])


if __name__ == "__main__":
    unittest.main()
