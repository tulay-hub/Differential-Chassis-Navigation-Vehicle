"""Position-only bidirectional tracking with simulated encoders, never hardware."""
import math
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from car_base.controller import BaseController
from car_base.hardware import SimulatedHardware
from car_base.model import Geometry, load_config
from car_base.operator import ManualSpeed
from car_base.point_goal import PointGoal, WheelTransitionGuard, load_point_config
from car_base.route_goal import RouteGoal


class ReversePointTests(unittest.TestCase):
    def setUp(self):
        self.cfg = load_point_config()
        self.speed = ManualSpeed(.1, .3)
        self.origin = {"x_m": 0, "y_m": 0, "yaw_rad": 0}

    def test_goal_directly_behind_starts_reverse_without_turning(self):
        goal = PointGoal(self.origin, {"x_m": -.3, "y_m": 0}, self.speed, self.cfg, 0)
        v, w, done = goal.step(self.origin, .1)
        self.assertEqual(goal.drive_sign, -1)
        self.assertEqual(goal.phase, "drive")
        self.assertLess(v, 0)
        self.assertAlmostEqual(w, 0)
        self.assertFalse(done)

    def test_diagonal_behind_chooses_shorter_body_rotation(self):
        for y, expected in ((.2, -math.pi/4), (-.2, math.pi/4)):
            goal = PointGoal(self.origin, {"x_m": -.2, "y_m": y}, self.speed, self.cfg, 0)
            self.assertEqual(goal.drive_sign, -1)
            self.assertAlmostEqual(goal.heading_error, expected)
            self.assertEqual(math.copysign(1, goal.step(self.origin, .1)[1]), math.copysign(1, expected))

    def test_forward_and_exact_side_tie_keep_forward(self):
        for target in ({"x_m": .3, "y_m": 0}, {"x_m": 0, "y_m": .3}):
            goal = PointGoal(self.origin, target, self.speed, self.cfg, 0)
            self.assertEqual(goal.drive_sign, 1)

    def test_reverse_direction_is_held_during_a_segment(self):
        goal = PointGoal(self.origin, {"x_m": -.4, "y_m": 0}, self.speed, self.cfg, 0)
        goal.step({**self.origin, "yaw_rad": 2}, .1)
        self.assertEqual(goal.drive_sign, -1)

    def test_reverse_lateral_correction_has_correct_yaw_sign(self):
        goal = PointGoal(self.origin, {"x_m": -.4, "y_m": 0}, self.speed, self.cfg, 0)
        # Above the line while reversing: a positive body yaw steers travel down.
        v, w, done = goal.step({**self.origin, "y_m": .05}, .1)
        self.assertLess(v, 0)
        self.assertGreater(w, 0)
        self.assertFalse(done)

    def test_specified_final_heading_retains_explicit_heading_behavior(self):
        goal = PointGoal(self.origin, {"x_m": -.3, "y_m": 0, "yaw_rad": .5}, self.speed, self.cfg, 0)
        self.assertEqual(goal.drive_sign, 1)
        self.assertEqual(goal.phase, "turn")

    def test_reverse_arrival_accepts_any_body_heading(self):
        goal = PointGoal(self.origin, {"x_m": -.3, "y_m": 0}, self.speed, self.cfg, 0)
        self.assertEqual(goal.step({"x_m": -.29, "y_m": 0, "yaw_rad": 1.7}, 1), (0, 0, True))
        self.assertEqual(goal.phase, "arrived")
        self.assertIsNone(goal.final_yaw)

    def test_drive_reversal_requires_two_stationary_samples(self):
        cfg = load_config(ROOT/"config/base_controller.json")
        guard = WheelTransitionGuard(Geometry.from_config(cfg))
        moving = {"physical_target_rpm": [10, 10], "physical_feedback_rpm": [10, 10]}
        guard.filter(.1, 0, moving, "drive", 0)
        v, _, waiting = guard.filter(-.1, 0, moving, "drive", .1)
        self.assertTrue(waiting)
        self.assertLess(abs(v), .0001)
        stationary = {"physical_target_rpm": [0, 0], "physical_feedback_rpm": [0, 0]}
        self.assertTrue(guard.filter(-.1, 0, stationary, "drive", .2)[2])
        self.assertEqual(guard.filter(-.1, 0, stationary, "drive", .3), (-.1, 0, False))

    def simulate(self, target=None, route=None, yaw=0):
        cfg = load_config(ROOT/"config/base_controller.json")
        geometry = Geometry.from_config(cfg)
        hw = SimulatedHardware(cfg, geometry)
        chassis = BaseController(cfg, hw, True)
        chassis.tick(0)
        chassis.odom.yaw = chassis.odom.unwrapped_yaw = yaw
        profile = {"linear_accel_mps2": .12, "angular_accel_radps2": .4}
        odom = chassis.odom.snapshot()
        goal = (RouteGoal(odom, route, 2, self.speed, self.cfg, 0, profile) if route else
                PointGoal(odom, target, self.speed, self.cfg, 0, profile))
        guard = WheelTransitionGuard(geometry)
        directions, phases = set(), set()
        for i in range(1, 2001):
            now = i*.1
            v, w, done = goal.step(chassis.odom.snapshot(), now)
            phases.add(goal.phase)
            directions.add(goal.drive_sign)
            if done:
                chassis.request_stop(now)
                break
            v, w, waiting = guard.filter(v, w, chassis.snapshot(now), goal.phase, now)
            chassis.velocity(v, w, "reverse-test", now, continuation=i > 1,
                             motion_profile=None if waiting else profile)
            chassis.tick(now)
            self.assertEqual(chassis.state, "RUNNING", chassis.reason)
        else:
            self.fail("Simulated goal did not finish: "+str(chassis.odom.snapshot()))
        for j in range(1, 31):
            chassis.tick(now+j*.1)
        self.assertEqual(chassis.state, "DISABLED")
        self.assertNotIn("final_turn", phases)
        destination = route[-1] if route else target
        self.assertLess(math.hypot(chassis.odom.x-destination["x_m"], chassis.odom.y-destination["y_m"]), .025)
        return chassis, directions

    def test_reverse_tracking_converges_with_quantized_wheels(self):
        for target, yaw in [({"x_m": -.3, "y_m": 0}, 0),
                            ({"x_m": -.25, "y_m": .15}, 0),
                            ({"x_m": -.25, "y_m": -.15}, 0),
                            ({"x_m": .3, "y_m": 0}, math.pi)]:
            with self.subTest(target=target, yaw=yaw):
                chassis, directions = self.simulate(target=target, yaw=yaw)
                self.assertIn(-1, directions)

    def test_two_lap_route_switches_forward_and_reverse_and_stops(self):
        _, directions = self.simulate(route=[{"x_m": .15, "y_m": 0},
                                             {"x_m": -.15, "y_m": 0},
                                             {"x_m": .15, "y_m": 0}])
        self.assertEqual(directions, {-1, 1})


if __name__ == "__main__":
    unittest.main()
