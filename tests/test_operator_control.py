import copy
import json
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from car_base.controller import BaseController
from car_base.hardware import SimulatedHardware
from car_base.model import Geometry, Odometry, load_config
from car_base.operator import ManualSpeed, SpeedSession, dashboard, PRESETS
from car_base import cli


class OperatorTests(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config(ROOT/"config/base_controller.json")
        self.hw = SimulatedHardware(self.cfg, Geometry.from_config(self.cfg))
        self.c = BaseController(self.cfg, self.hw, True)
        self.c.tick(0)

    def test_goal_speed_keeps_progress_and_origin(self):
        self.c.start_goal("distance", 0.5, 0.03, "operator", 0.01)
        before = copy.deepcopy(self.c.goal)
        self.c.goal_speed(0.05, "operator", 0.02)
        self.assertEqual(self.c.goal["speed"], 0.05)
        for key in ("x", "y", "yaw", "start_time", "value", "progress_time"):
            self.assertEqual(self.c.goal[key], before[key])
        with self.assertRaises(ValueError):
            self.c.goal_speed(0.06, "other", 0.03)
        with self.assertRaises(ValueError):
            self.c.goal_speed(float("nan"), "operator", 0.03)
        with self.assertRaises(ValueError):
            self.c.goal_speed(self.cfg["limits"]["linear_mps"]+0.01, "operator", 0.03)

    def test_continuation_cannot_restart_after_stop_or_timeout(self):
        self.c.velocity(0.03, 0, "operator", 0.01)
        self.c.request_stop(0.02)
        with self.assertRaises(ValueError):
            self.c.velocity(0.03, 0, "operator", 0.03, continuation=True)
        self.assertEqual(self.c.state, "DISABLED")
        self.assertEqual(self.hw.enable_calls, 0)

    def test_physical_feedback_sign_and_age_visible(self):
        self.c.velocity(0.03, 0, "operator", 0.01)
        self.c.tick(0.1)
        self.c.heartbeat("operator", 0.2)
        self.c.tick(0.2)
        status = self.c.snapshot(0.2)
        self.assertTrue(all(x > 0 for x in status["physical_feedback_rpm"]))
        text = dashboard(status)
        for label in ("RUNNING", "operator", "目标", "实际", "母线", "故障", "指令剩余"):
            self.assertIn(label, text)

    def test_presets_saved_atomically_without_any_motion(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"prefs.json"
            session = SpeedSession(self.cfg, path=path)
            for key in ("l", "m", "h", "+", "-"):
                self.assertTrue(session.key(key))
            session.save()
            second = SpeedSession(self.cfg, path=path)
            second.load()
            self.assertEqual(second.speed, session.speed)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(list(Path(folder).glob(".speed-*")), [])
            self.assertEqual(self.hw.enable_calls, 0)

    def test_corrupt_and_overlimit_preferences_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"prefs.json"
            for value in ("{broken", json.dumps({"version": 1, "linear_mps": 9, "angular_radps": 0.1})):
                path.write_text(value)
                session = SpeedSession(self.cfg, path=path)
                with self.assertRaises(ValueError):
                    session.load()
                self.assertEqual(session.speed, ManualSpeed())

    def test_presets_respect_stricter_limits(self):
        self.cfg["limits"]["linear_mps"] = 0.01
        self.cfg["limits"]["angular_radps"] = 0.05
        session = SpeedSession(self.cfg, ManualSpeed(0.01, 0.05))
        session.key("h")
        self.assertEqual(session.speed, ManualSpeed(0.01, 0.05))

    def test_session_speed_keys_do_not_emit_motion(self):
        session = SpeedSession(self.cfg)
        self.assertFalse(session.key("w"))
        self.assertEqual(self.hw.enable_calls, 0)

    def test_unknown_telemetry_has_no_fabricated_values(self):
        text = dashboard({"state": "DISABLED", "feedback": None})
        self.assertIn("[过期]", text)
        self.assertIn("-- V", text)

    def test_round_trip_total_distance_not_net_displacement(self):
        odom = Odometry(Geometry.from_config(self.cfg))
        odom.update([0, 0], 0)
        odom.update([16384, -16384], 10)
        odom.update([0, 0], 20)
        self.assertAlmostEqual(odom.x, 0)
        self.assertGreater(odom.snapshot()["distance_total_m"], 1)

    def test_ssh_board_self_heartbeat_cli_is_rejected(self):
        env = dict(os.environ, SSH_CONNECTION="test-only")
        result = subprocess.run([sys.executable, "-B", str(ROOT/"scripts/car_base_controller.py"),
                                 "--no-save", "action", "forward"], env=env,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn("禁止主控板自行续发", result.stderr)

    def test_loading_preferences_does_not_acquire_motion(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"prefs.json"
            first = SpeedSession(self.cfg, PRESETS["h"][1], path)
            first.save()
            second = SpeedSession(self.cfg, path=path)
            second.load()
            self.assertEqual(second.label, "高速")
            self.assertFalse(self.hw.enabled)
            self.assertIsNone(self.c.owner)


if __name__ == "__main__":
    unittest.main()
