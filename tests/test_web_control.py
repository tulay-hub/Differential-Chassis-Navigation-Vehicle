import copy
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from car_base.controller import BaseController
from car_base.hardware import SimulatedHardware
from car_base.model import Geometry, load_config
from car_base.web_server import password_record, verify_password, point_velocity
from car_base.operator import ManualSpeed


class WebControlTests(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config(ROOT/"config/base_controller.json")
        self.g = Geometry.from_config(self.cfg)
        self.hw = SimulatedHardware(self.cfg, self.g)
        self.c = BaseController(self.cfg, self.hw, True)
        self.c.tick(0)
        self.now = 0

    def step(self, count, renew=True):
        for _ in range(count):
            self.now += 0.1
            if renew and self.c.owner:
                self.c.heartbeat(self.c.owner, self.now)
            self.c.tick(self.now)

    def test_password_hash_correct_and_wrong_password(self):
        record = password_record("test-password-123")
        self.assertNotIn("test-password-123", str(record))
        self.assertTrue(verify_password(record, "norco", "test-password-123"))
        self.assertFalse(verify_password(record, "norco", "incorrect"))
        self.assertFalse(verify_password(record, "other", "test-password-123"))

    def test_weak_web_password_rejected(self):
        with self.assertRaises(ValueError):
            password_record("short")

    def test_point_behind_turns_before_translation(self):
        v, w, distance, error = point_velocity({"x_m":0,"y_m":0,"yaw_rad":0},
                                              {"x_m":-0.5,"y_m":0}, ManualSpeed(.1,.3), .005)
        self.assertEqual(v, 0)
        self.assertAlmostEqual(abs(w), .3)
        self.assertAlmostEqual(distance, .5)

    def test_point_approach_slows_and_stops_at_tolerance(self):
        speed = ManualSpeed(.1,.3)
        v, w, distance, error = point_velocity({"x_m":0,"y_m":0,"yaw_rad":0},
                                              {"x_m":.02,"y_m":0}, speed, .005)
        self.assertGreater(v, 0)
        self.assertLess(v, .1)
        self.assertEqual(w, 0)
        self.assertEqual(point_velocity({"x_m":0,"y_m":0,"yaw_rad":0},
                                       {"x_m":.004,"y_m":0}, speed, .005)[:2], (0, 0))

    def test_acceleration_validation_does_not_acquire_motion(self):
        for profile in ({}, {"linear_accel_mps2": 1, "angular_accel_radps2": 1},
                        {"linear_accel_mps2": float("nan"), "angular_accel_radps2": 0.2}):
            with self.assertRaises(ValueError):
                self.c.velocity(0.1, 0, "web", 0.01, motion_profile=profile)
            self.assertIsNone(self.c.owner)
            self.assertEqual(self.hw.enable_calls, 0)

    def test_small_acceleration_eventually_moves_despite_rpm_quantization(self):
        self.c.velocity(0.2, 0, "web", 0.01, motion_profile={"linear_accel_mps2": 0.01, "angular_accel_radps2": 0.1})
        self.step(30)
        self.assertGreater(self.hw.rpm[0], 0)
        self.assertLessEqual(self.g.body_velocity(*self.hw.rpm)[0], 0.04)
        self.assertEqual(self.c.state, "RUNNING", self.c.reason)

    def test_custom_slow_acceleration_does_not_slow_emergency_stop_budget(self):
        self.c.velocity(0.2, 0, "web", 0.01, motion_profile={"linear_accel_mps2": 0.04, "angular_accel_radps2": 0.2})
        self.step(60)
        self.c.request_stop(self.now)
        self.assertIsNone(self.c.motion_profile)
        self.step(30, renew=False)
        self.assertEqual(self.c.state, "DISABLED", self.c.reason)
        self.assertEqual(self.hw.rpm, [0, 0])

    def test_profile_is_cleared_when_plain_velocity_source_starts(self):
        self.c.velocity(0.1, 0, "web", 0.01, motion_profile={"linear_accel_mps2": 0.02, "angular_accel_radps2": 0.2})
        self.c.velocity(0.1, 0, "web", 0.02)
        self.assertIsNone(self.c.motion_profile)

    def test_custom_profile_timeout_stops_and_discards_old_command(self):
        profile={"linear_accel_mps2": 0.12, "angular_accel_radps2": 0.4}
        self.c.velocity(0.2, 0, "web", 0.01, motion_profile=profile)
        self.step(20)
        self.step(30, renew=False)
        self.assertEqual(self.c.state, "DISABLED")
        self.assertIsNone(self.c.motion_profile)
        with self.assertRaises(ValueError):
            self.c.velocity(0.2, 0, "web", self.now, continuation=True, motion_profile=profile)


if __name__ == "__main__":
    unittest.main()
