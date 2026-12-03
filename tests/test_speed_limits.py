import copy
import json
from pathlib import Path
import struct
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from car_base.controller import BaseController
from car_base.hardware import Hardware, SimulatedHardware
from car_base.model import Geometry, action_velocity, load_config
from car_base.operator import PRESETS, SpeedSession
from car_base.web_server import WEB_PRESETS


class SpeedLimitsTests(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config(ROOT/"config/base_controller.json")
        self.g = Geometry.from_config(self.cfg)

    def test_operator_and_web_gear_values(self):
        for presets, turns in ((PRESETS, (0.20, 0.30, 0.60)),
                               (WEB_PRESETS, (0.20, 0.40, 0.70))):
            for key, linear, angular in zip(("l", "m", "h"), (0.05, 0.15, 0.30), turns):
                speed = presets[key][1].checked(self.cfg)
                self.assertEqual((speed.linear, speed.angular), (linear, angular))

    def test_gears_keep_curvature_and_respect_the_wheel_limit(self):
        cap = self.cfg["limits"]["wheel_rpm"]
        for presets in (PRESETS, WEB_PRESETS):
            for key, (_, speed) in presets.items():
                for name in ("forward", "backward", "spin_left", "spin_right", "arc_left", "arc_right"):
                    with self.subTest(presets=presets, gear=key, action=name):
                        req = speed.action_request(name, self.cfg)
                        v, w = action_velocity(name, req["speed"], req["turn_rate"])
                        requested = self.g.wheel_rpm(v, w)
                        limited = self.g.limited_rpm(v, w, self.cfg["limits"])
                        self.assertLessEqual(max(map(abs, limited)), cap + 1e-9)
                        self.assertAlmostEqual(requested[0] * limited[1], requested[1] * limited[0])
                        if not name.startswith("arc_"):
                            self.assertAlmostEqual(self.g.body_velocity(*limited)[0], v)
                            self.assertAlmostEqual(self.g.body_velocity(*limited)[1], w)

    def test_config_rejects_limits_outside_new_debug_caps(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"config.json"
            for key, value in (("wheel_rpm", 41), ("linear_mps", 0.31), ("angular_radps", 0.81)):
                cfg = copy.deepcopy(self.cfg)
                cfg["limits"][key] = value
                path.write_text(json.dumps(cfg))
                with self.subTest(key=key), self.assertRaises(ValueError):
                    load_config(path)

    def test_maximum_turning_command_still_saturates_jointly(self):
        actual = self.g.limited_rpm(0.30, 0.80, self.cfg["limits"])
        raw = self.g.wheel_rpm(0.30, 0.80)
        self.assertAlmostEqual(max(map(abs, actual)), 40)
        self.assertAlmostEqual(actual[0]/actual[1], raw[0]/raw[1])

    def test_max_speed_timeout_stops_within_existing_stop_budget(self):
        hw = SimulatedHardware(self.cfg, self.g)
        c = BaseController(self.cfg, hw, True)
        now = 0
        c.tick(now)
        c.velocity(0.3, 0.8, "test", now)
        for _ in range(30):
            now += 0.1
            c.heartbeat("test", now)
            c.tick(now)
        self.assertEqual(c.state, "RUNNING", c.reason)
        self.assertEqual(max(map(abs, c.commanded)), 40)
        start = now
        for _ in range(35):
            now += 0.1
            c.tick(now)
            if c.state in ("FAULT", "DISABLED"):
                break
        self.assertEqual(c.state, "DISABLED", c.reason)
        self.assertLess(now-start, 0.3+self.cfg["control"]["stop_timeout_s"])
        self.assertEqual(hw.rpm, [0, 0])
        self.assertIsNone(c.owner)
        self.assertFalse(c.enabled)

    def test_new_gears_are_restored_only_after_explicit_selection(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"prefs.json"
            path.write_text(json.dumps({"version": 1, "linear_mps": 0.06, "angular_radps": 0.22}))
            session = SpeedSession(self.cfg, path=path)
            session.load()
            self.assertEqual(session.speed.linear, 0.06)
            session.key("h")
            session.save()
            again = SpeedSession(self.cfg, path=path)
            again.load()
            self.assertEqual(again.speed, PRESETS["h"][1])
            self.assertEqual(again.label, "高速")

    def test_hardware_maximum_is_read_without_any_write(self):
        for maximum in (20, 1000):
            with self.subTest(maximum=maximum):
                port = Mock()
                port.__enter__ = Mock(return_value=types.SimpleNamespace(fd=1))
                port.__exit__ = Mock()
                bus = Mock()
                bus.read.side_effect = lambda name: {"mode_sync": [3, 0, 1], "resolution": [1], "ramps": [0]*6}[name]
                bus.exchange.return_value = [maximum]
                value = {"fault_left_hex": "0x0000", "fault_right_hex": "0x0000",
                         "status_hex": "0x0000", "speed_left_rpm": 0, "speed_right_rpm": 0}
                with patch("car_base.hardware.Port", return_value=port), patch("car_base.hardware.Bus", return_value=bus), patch.object(Hardware, "read", return_value=value):
                    if maximum < 40:
                        with self.assertRaisesRegex(RuntimeError, "0x2008"):
                            Hardware(self.cfg, self.g).__enter__()
                        port.__exit__.assert_called_once()
                    else:
                        with Hardware(self.cfg, self.g) as hw:
                            self.assertEqual(hw.max_rpm, maximum)
                bus.exchange.assert_called_once_with(struct.pack(">BBHH", 1, 3, 0x2008, 1), read_count=1)
                bus.write_register.assert_not_called()
                bus.speeds.assert_not_called()


if __name__ == "__main__":
    unittest.main()
