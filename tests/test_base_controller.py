import copy
import json
import math
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from car_base.controller import BaseController
from car_base.hardware import SimulatedHardware
from car_base.model import Geometry, Odometry, action_velocity, count_delta, load_config


def config():
    return load_config(ROOT/"config/base_controller.json")


class ModelTests(unittest.TestCase):
    def setUp(self):
        self.cfg = config()
        self.g = Geometry.from_config(self.cfg)

    def test_forward_and_spin_raw_channel_signs(self):
        forward = self.g.to_channels(self.g.wheel_rpm(0.03, 0))
        left = self.g.to_channels(self.g.wheel_rpm(0, 0.1))
        self.assertGreater(forward[0], 0)
        self.assertLess(forward[1], 0)
        self.assertLess(left[0], 0)
        self.assertLess(left[1], 0)

    def test_six_actions_in_physical_wheel_frame(self):
        f = lambda name: self.g.wheel_rpm(*action_velocity(name))
        self.assertGreater(f("forward")[0], 0)
        self.assertLess(f("backward")[1], 0)
        self.assertLess(f("spin_left")[0], 0)
        self.assertGreater(f("spin_left")[1], 0)
        self.assertGreater(f("spin_right")[0], 0)
        self.assertLess(f("spin_right")[1], 0)
        self.assertTrue(0 < f("arc_left")[0] < f("arc_left")[1])
        self.assertTrue(0 < f("arc_right")[1] < f("arc_right")[0])

    def test_velocity_roundtrip(self):
        for v, w in [(0.02, 0.1), (-0.02, -0.1), (0, 0.3)]:
            actual = self.g.body_velocity(*self.g.wheel_rpm(v, w))
            self.assertAlmostEqual(actual[0], v)
            self.assertAlmostEqual(actual[1], w)

    def test_joint_saturation_preserves_curvature(self):
        original = self.g.wheel_rpm(0.5, 1)
        limited = self.g.limited_rpm(0.5, 1, self.cfg["limits"])
        self.assertLessEqual(max(map(abs, limited)), self.cfg["limits"]["wheel_rpm"])
        self.assertAlmostEqual(original[0]/original[1], limited[0]/limited[1])

    def test_incomplete_mapping_refused(self):
        self.cfg["geometry"]["mapping_confirmed"] = False
        with self.assertRaises(ValueError):
            Geometry.from_config(self.cfg)

    def test_signed_counter_wrap(self):
        self.assertEqual(count_delta(-2147483647, 2147483646), 3)
        self.assertEqual(count_delta(2147483646, -2147483647), -3)

    def test_one_physical_turn_straight(self):
        o = Odometry(self.g)
        o.update([0, 0], 0)
        o.update([16384, -16384], 6)
        self.assertAlmostEqual(o.x, math.pi*0.1653)
        self.assertAlmostEqual(o.y, 0)
        self.assertAlmostEqual(o.yaw, 0)

    def test_exact_arc_integration(self):
        o = Odometry(self.g)
        o.update([0, 0], 0)
        o.update([0, -8192], 6)
        distance_right = math.pi*self.g.right_radius
        theta = distance_right/self.g.track
        self.assertAlmostEqual(o.x, self.g.track/2*math.sin(theta))
        self.assertAlmostEqual(o.y, self.g.track/2*(1-math.cos(theta)))
        self.assertAlmostEqual(o.yaw, theta)

    def test_reset_jump_and_nonmonotonic_time_refused(self):
        o = Odometry(self.g)
        o.update([0, 0], 10)
        with self.assertRaises(ValueError):
            o.update([0, 0], 10)
        with self.assertRaises(ValueError):
            o.update([1000000, 0], 10.1)


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.cfg = config()
        self.hw = SimulatedHardware(self.cfg, Geometry.from_config(self.cfg))
        self.c = BaseController(self.cfg, self.hw, True)
        self.now = 0
        self.c.tick(self.now)

    def test_manual_spin_release_then_straight_brakes_both_wheels(self):
        profile = {"linear_accel_mps2": 0.12, "angular_accel_radps2": 0.4}
        for turn in (-0.7, 0.7):
            for straight in (-0.25, 0.25):
                with self.subTest(turn=turn, straight=straight):
                    self.setUp()
                    self.c.velocity(0, turn, "web", self.now, motion_profile=profile, manual_rearm=True)
                    self.step(25)
                    self.c.request_stop(self.now, "松开方向键", manual_resumable=True)
                    self.step()
                    self.c.velocity(straight, 0, "web", self.now, motion_profile=profile, manual_rearm=True)
                    previous = self.c.ramp_reference
                    self.assertLess(previous[0] * previous[1], 0)
                    for _ in range(15):
                        self.step()
                        current = self.c.ramp_reference
                        for a, b in zip(previous, current):
                            if self.c.g.body_velocity(*previous)[1] != 0:
                                self.assertLessEqual(abs(b), abs(a) + 1e-8)
                            self.assertLessEqual(abs(b-a), 3.0 + 1e-8)
                        previous = current
                        if abs(self.c.g.body_velocity(*current)[1]) < 1e-8:
                            break
                    else:
                        self.fail("两轮没有汇合到直行速度")
                    self.step(5)
                    v, w = self.c.g.body_velocity(*self.c.ramp_reference)
                    self.assertGreater(v * straight, 0)
                    self.assertAlmostEqual(w, 0)

    def step(self, n=1, heartbeat=True):
        for _ in range(n):
            self.now += 0.1
            if heartbeat and self.c.owner:
                self.c.heartbeat(self.c.owner, self.now)
            self.c.tick(self.now)

    def finish(self, max_steps=900):
        for _ in range(max_steps):
            self.step()
            if self.c.state in ("DISABLED", "FAULT", "ESTOP"):
                return
        self.fail("目标在允许时间内没有结束")

    def assert_stopped(self):
        self.assertEqual(self.c.state, "DISABLED", self.c.snapshot(self.now))
        self.assertFalse(self.c.enabled)
        self.assertEqual(self.hw.rpm, [0, 0])
        self.assertTrue(self.hw.verify_disabled())

    def test_observe_mode_never_enables(self):
        self.c.allow_motion = False
        with self.assertRaises(ValueError):
            self.c.velocity(0.03, 0, "a", self.now)
        self.step(10)
        self.assertEqual(self.hw.enable_calls, 0)

    def test_observe_read_failure_never_writes_stop(self):
        self.c.allow_motion = False
        self.hw.fail_reads = True
        self.step()
        self.assertEqual(self.c.state, "FAULT")
        self.assertEqual(self.hw.enable_calls, 0)
        self.assertEqual(self.hw.disable_calls, 0)

    def test_enable_ack_loss_still_attempts_stop(self):
        def lost_ack():
            self.hw.enabled = True
            raise OSError("模拟使能已到达但应答丢失")
        self.hw.enable = lost_ack
        self.c.velocity(0.03, 0, "a", self.now)
        self.step()
        self.assertEqual(self.c.state, "FAULT")
        self.assertFalse(self.hw.enabled)
        self.assertGreater(self.hw.disable_calls, 0)

    def test_velocity_ramps_and_stop_verifies(self):
        self.c.velocity(0.08, 0, "a", self.now)
        self.step()
        self.assertLessEqual(max(map(abs, self.hw.rpm)), 2)
        self.step(10)
        self.c.request_stop(self.now)
        self.finish()
        self.assert_stopped()
        self.assertGreater(self.c.odom.x, 0)

    def test_repeated_zero_commands_do_not_prevent_stop(self):
        self.c.velocity(0.03, 0, "a", self.now)
        self.step(5)
        for _ in range(20):
            self.c.velocity(0, 0, "a", self.now)
            self.step(heartbeat=False)
        self.assert_stopped()

    def test_reversal_crosses_zero_before_negative_target(self):
        self.c.velocity(0.05, 0, "a", self.now)
        self.step(10)
        self.c.velocity(-0.05, 0, "a", self.now)
        values = [self.hw.rpm[0]]
        for _ in range(12):
            self.step()
            values.append(self.hw.rpm[0])
        first_negative = next(i for i, value in enumerate(values) if value < 0)
        self.assertEqual(values[first_negative-1], 0)

    def test_heartbeat_timeout_stops_and_cannot_auto_resume(self):
        self.c.velocity(0.03, 0, "a", self.now)
        self.step(5)
        self.step(15, heartbeat=False)
        self.assert_stopped()
        with self.assertRaises(ValueError):
            self.c.heartbeat("a", self.now)

    def test_disconnect_and_second_owner(self):
        self.c.velocity(0.03, 0, "a", self.now)
        with self.assertRaises(ValueError):
            self.c.velocity(0.03, 0, "b", self.now)
        self.step(3)
        self.c.disconnected("a", self.now)
        self.finish()
        self.assert_stopped()

    def test_estop_latched_until_explicit_reset(self):
        self.c.velocity(0.03, 0, "a", self.now)
        self.step(3)
        self.c.estop()
        self.step(5)
        self.assertEqual(self.c.state, "ESTOP")
        with self.assertRaises(ValueError):
            self.c.velocity(0.03, 0, "a", self.now)
        self.c.reset(self.now)
        self.assert_stopped()

    def test_feedback_loss_stops_and_latches(self):
        self.c.velocity(0.03, 0, "a", self.now)
        self.step(3)
        self.hw.fail_reads = True
        self.step()
        self.assertEqual(self.c.state, "FAULT")
        self.assertFalse(self.hw.enabled)

    def test_delayed_loop_stops(self):
        self.c.velocity(0.03, 0, "a", self.now)
        self.step(3)
        self.now += 1
        self.c.tick(self.now)
        self.assertEqual(self.c.state, "FAULT")
        self.assertFalse(self.hw.enabled)

    def test_distance_positive_and_negative(self):
        for distance in (0.15, -0.15):
            with self.subTest(distance=distance):
                self.setUp()
                self.c.start_goal("distance", distance, 0.03, "a", self.now)
                self.finish()
                self.assert_stopped()
                self.assertTrue(self.c.goal_result["completed"], self.c.goal_result)
                self.assertAlmostEqual(self.c.odom.x, distance, delta=0.005)

    def test_angle_left_and_right(self):
        for angle in (math.pi/2, -math.pi/2):
            with self.subTest(angle=angle):
                self.setUp()
                self.c.start_goal("angle", angle, 0.15, "a", self.now)
                self.finish()
                self.assert_stopped()
                self.assertTrue(self.c.goal_result["completed"], self.c.goal_result)
                self.assertAlmostEqual(self.c.odom.unwrapped_yaw, angle, delta=0.03)

    def test_goal_stall(self):
        self.hw.advance = lambda now: None
        self.c.start_goal("distance", 0.1, 0.03, "a", self.now)
        self.finish()
        self.assertEqual(self.c.state, "FAULT")
        self.assertIn("无有效进展", self.c.reason)

    def test_nonfinite_and_oversized_goals_refused(self):
        for v in [float("nan"), float("inf")]:
            with self.assertRaises(ValueError):
                self.c.velocity(v, 0, "a", self.now)
        with self.assertRaises(ValueError):
            self.c.start_goal("distance", 2, 0.03, "a", self.now)
        with self.assertRaises(ValueError):
            self.c.start_goal("angle", 4, 0.15, "a", self.now)

    def test_reset_encoder_jump_requires_explicit_stationary_rebase(self):
        self.hw.counts = [1000000, 0]
        self.step()
        self.assertEqual(self.c.state, "FAULT")
        self.c.reset(self.now)
        self.step()
        self.assert_stopped()


if __name__ == "__main__":
    unittest.main()
