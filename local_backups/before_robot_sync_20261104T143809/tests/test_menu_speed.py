import contextlib
import io
import math
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from car_base import cli
from car_base.model import Geometry, action_velocity, load_config


class FakeClient:
    def __init__(self):
        self.calls = []

    def call(self, op, **args):
        self.calls.append((op, args))
        return {"state": "DISABLED", "enabled": False}


class MenuSpeedTests(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config(ROOT/"config/base_controller.json")
        self.client = FakeClient()

    def run_menu(self, inputs):
        output = io.StringIO()
        with patch("builtins.input", side_effect=inputs), patch.object(cli, "run_command") as run:
            with contextlib.redirect_stdout(output):
                cli.menu(self.client, self.cfg)
        return run, output.getvalue()

    def test_settings_apply_to_action_distance_and_angle(self):
        run, output = self.run_menu(["v", "0.05", "0.12", "1", "1", "7", "0.1", "8", "30", "9"])
        self.assertEqual(len(run.call_args_list), 3)
        action, distance, angle = [c.args[1] for c in run.call_args_list]
        self.assertEqual(action["speed"], 0.05)
        self.assertEqual(action["turn_rate"], 0.12)
        self.assertEqual(distance["speed"], 0.05)
        self.assertEqual(angle["speed"], 0.12)
        self.assertIn("0.05 m/s", output)

    def test_invalid_second_value_keeps_both_old_values(self):
        run, _ = self.run_menu(["v", "0.05", "nan", "1", "1", "9"])
        action = run.call_args.args[1]
        self.assertEqual(action["speed"], 0.03)
        self.assertEqual(action["turn_rate"], 0.1)

    def test_blank_values_keep_current_settings(self):
        run, _ = self.run_menu(["v", "0.05", "0.12", "v", "", "", "1", "1", "9"])
        self.assertEqual(run.call_args.args[1]["speed"], 0.05)
        self.assertEqual(run.call_args.args[1]["turn_rate"], 0.12)

    def test_plus_minus_updates_action_parameters(self):
        run, _ = self.run_menu(["+", "1", "1", "-", "1", "1", "9"])
        a, b = [c.args[1] for c in run.call_args_list]
        self.assertAlmostEqual(a["speed"], 0.0375)
        self.assertAlmostEqual(a["turn_rate"], 0.125)
        self.assertAlmostEqual(b["speed"], 0.03)
        self.assertAlmostEqual(b["turn_rate"], 0.1)

    def test_settings_and_gears_never_request_motion(self):
        run, _ = self.run_menu(["v", "0.05", "0.12", "+", "-", "9"])
        run.assert_not_called()
        self.assertTrue(all(op in ("stop", "status") for op, _ in self.client.calls))

    def test_zero_negative_nonfinite_and_overlimit_rejected(self):
        for linear, angular in [(0, 0.1), (-0.01, 0.1), (self.cfg["limits"]["linear_mps"]+0.01, 0.1), (0.03, 0),
                                (0.03, self.cfg["limits"]["angular_radps"]+0.01), (math.inf, 0.1), (0.03, math.nan)]:
            with self.subTest(linear=linear, angular=angular), self.assertRaises(ValueError):
                cli.ManualSpeed(linear, angular).checked(self.cfg)

    def test_gears_preserve_ratio_and_stop_at_configured_bounds(self):
        speed = cli.ManualSpeed()
        for _ in range(30):
            speed = speed.scaled(1.25, self.cfg)
        self.assertLessEqual(speed.linear, self.cfg["limits"]["linear_mps"])
        self.assertLessEqual(speed.angular, self.cfg["limits"]["angular_radps"])
        self.assertAlmostEqual(speed.linear/speed.angular, 0.3)

    def test_arc_stays_forward_at_low_linear_high_turn_setting(self):
        cfg = self.cfg
        request = cli.ManualSpeed(0.01, 0.3).action_request("arc_left", cfg)
        v, w = action_velocity(request["name"], request["speed"], request["turn_rate"])
        left, right = Geometry.from_config(cfg).wheel_rpm(v, w)
        self.assertTrue(0 < left < right)
        spin = cli.ManualSpeed(0.01, 0.3).action_request("spin_left", cfg)
        self.assertEqual(spin["turn_rate"], 0.3)


if __name__ == "__main__":
    unittest.main()
