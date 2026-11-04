import math
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from car_base.point_goal import PointGoal,WheelTransitionGuard,load_point_config
from car_base.route_goal import RouteGoal,validate_route
from car_base.controller import BaseController
from car_base.hardware import SimulatedHardware
from car_base.model import Geometry,load_config
from car_base.operator import ManualSpeed


class RouteTests(unittest.TestCase):
    def test_route_validation_checks_initial_and_closing_segments(self):
        origin={"x_m":0,"y_m":0,"yaw_rad":0}
        points=[{"x_m":.8,"y_m":0},{"x_m":.8,"y_m":.8},{"x_m":0,"y_m":.8}]
        self.assertEqual(len(validate_route(points,1,origin,1,.02)),3)
        with self.assertRaisesRegex(ValueError,"闭合"):
            validate_route(points,2,origin,1,.02)
        with self.assertRaises(ValueError):validate_route([{"x_m":2,"y_m":0}],1,origin,1,.02)

    def test_route_bounds_and_duplicate_infinite_route(self):
        origin={"x_m":0,"y_m":0}
        for loops in (-1,21,True,1.5):
            with self.assertRaises(ValueError):validate_route([origin],loops,origin,1,.02)
        with self.assertRaises(ValueError):validate_route([origin],0,origin,1,.02)
        with self.assertRaises(ValueError):validate_route([origin]*21,1,origin,1,.02)
        with self.assertRaises(ValueError):validate_route([{"x_m":0,"y_m":0,"yaw_rad":4}],1,origin,1,.02)

    def test_transition_brakes_before_acceleration_and_is_bounded(self):
        cfg=load_config(ROOT/"config/base_controller.json");guard=WheelTransitionGuard(Geometry.from_config(cfg))
        moving={"physical_target_rpm":[5,-5],"physical_feedback_rpm":[5,-5]}
        guard.filter(0,-.2,moving,"turn",0)
        v,w,braking=guard.filter(.1,0,moving,"drive",.1)
        self.assertTrue(braking);self.assertGreater(v,0);self.assertLess(v,.0001)
        stationary={"physical_target_rpm":[0,0],"physical_feedback_rpm":[0,0]}
        self.assertTrue(guard.filter(.1,0,stationary,"drive",.2)[2])
        self.assertEqual(guard.filter(.1,0,stationary,"drive",.3),(.1,0,False))
        guard.filter(0,.2,moving,"turn",.4)
        with self.assertRaisesRegex(ValueError,"衔接"):
            guard.filter(0,.2,moving,"turn",4)

    def test_two_laps_with_quantized_wheels_reaches_each_waypoint(self):
        cfg=load_config(ROOT/"config/base_controller.json");geometry=Geometry.from_config(cfg)
        hw=SimulatedHardware(cfg,geometry);c=BaseController(cfg,hw,True);c.tick(0)
        profile={"linear_accel_mps2":.12,"angular_accel_radps2":.4}
        points=[{"x_m":.15,"y_m":0},{"x_m":.15,"y_m":.15},{"x_m":0,"y_m":.15},{"x_m":0,"y_m":0}]
        goal=RouteGoal(c.odom.snapshot(),points,2,ManualSpeed(.1,.3),load_point_config(),0,profile)
        guard=WheelTransitionGuard(geometry);visited=set()
        for i in range(1,4001):
            now=i*.1
            v,w,done=goal.step(c.odom.snapshot(),now)
            visited.add((goal.route_progress["lap"],goal.route_progress["index"]))
            if done:c.request_stop(now);break
            v,w,braking=guard.filter(v,w,c.snapshot(now),goal.phase,now)
            c.velocity(v,w,"route-test",now,motion_profile=None if braking else profile,continuation=i>1)
            c.tick(now)
        else:self.fail("route failed to finish: "+str(c.odom.snapshot()))
        for j in range(1,30):c.tick(now+j*.1)
        self.assertEqual(c.state,"DISABLED");self.assertEqual(goal.completed_laps,2)
        self.assertTrue(all((lap,index) in visited for lap in (1,2) for index in (1,2,3,4)))
        self.assertLess(math.hypot(c.odom.x,c.odom.y),.025)

    def test_continuous_route_advances_lap_without_global_deadline(self):
        cfg=load_point_config();profile={"linear_accel_mps2":.12,"angular_accel_radps2":.4}
        points=[{"x_m":.1,"y_m":0},{"x_m":.2,"y_m":0}]
        goal=RouteGoal({"x_m":0,"y_m":0,"yaw_rad":0},points,0,ManualSpeed(.1,.3),cfg,0,profile)
        self.assertIsNone(goal.timeout_s)
        goal.step({"x_m":.1,"y_m":0,"yaw_rad":0},1)
        _,_,done=goal.step({"x_m":.2,"y_m":0,"yaw_rad":0},2)
        self.assertFalse(done);self.assertEqual(goal.completed_laps,1);self.assertEqual(goal.route_progress["lap"],2)

    def test_rotating_goal_waits_for_low_yaw_rate_before_driving(self):
        cfg=load_point_config()
        goal=PointGoal({"x_m":0,"y_m":0,"yaw_rad":.2,"angular_radps":.3},
                       {"x_m":.5,"y_m":0},ManualSpeed(.1,.3),cfg,0)
        v,w,done=goal.step({"x_m":0,"y_m":0,"yaw_rad":.01,"angular_radps":.3},.1)
        self.assertEqual(v,0);self.assertEqual(goal.phase,"turn")

    def test_line_tracking_stress_matrix_stays_within_12mm_without_repeated_crossing(self):
        from benchmark_point_tracking import run
        result=run()
        for case in result["cases"]:
            with self.subTest(case=case["name"]):
                self.assertTrue(case["completed"],case["error"])
                self.assertLess(case["max_cross_track_m"],.012)
                self.assertLessEqual(case["crossings_outside_2mm"],1)
