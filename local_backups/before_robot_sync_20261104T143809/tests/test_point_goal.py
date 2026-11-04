import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from car_base.point_goal import PointGoal,load_point_config
from car_base.operator import ManualSpeed
from car_base.controller import BaseController
from car_base.hardware import SimulatedHardware
from car_base.model import Geometry,load_config


class PointGoalTests(unittest.TestCase):
    def setUp(self):
        self.cfg=load_point_config()
        self.speed=ManualSpeed(.05,.3)

    def test_angle_correction_does_not_cancel_real_translation_progress(self):
        goal=PointGoal({"x_m":0,"y_m":0,"yaw_rad":0},{"x_m":.2,"y_m":0},self.speed,self.cfg,0)
        for i in range(1,81):
            # Heading corrections grow while position continues approaching the target.
            odom={"x_m":i*.001,"y_m":0,"yaw_rad":-.03-.002*i}
            v,w,done=goal.step(odom,i*.1)
            self.assertGreater(v,0)
            self.assertFalse(done)

    def test_slow_start_gets_grace_but_true_stall_stops(self):
        odom={"x_m":0,"y_m":0,"yaw_rad":0}
        goal=PointGoal(odom,{"x_m":.2,"y_m":0},self.speed,self.cfg,0)
        goal.step(odom,6.9)
        with self.assertRaisesRegex(ValueError,"行驶未接近"):
            goal.step(odom,7.1)

    def test_turn_progress_uses_angle_and_true_turn_stall_stops(self):
        goal=PointGoal({"x_m":0,"y_m":0,"yaw_rad":0},{"x_m":0,"y_m":.2},self.speed,self.cfg,0)
        for i in range(1,81):
            self.assertEqual(goal.step({"x_m":0,"y_m":0,"yaw_rad":i*.01},i*.1)[0],0)
        with self.assertRaisesRegex(ValueError,"转向未产生"):
            goal.step({"x_m":0,"y_m":0,"yaw_rad":.8},13)

    def test_hysteresis_avoids_repeated_turn_drive_transitions(self):
        goal=PointGoal({"x_m":0,"y_m":0,"yaw_rad":-.2},{"x_m":.2,"y_m":0},self.speed,self.cfg,0)
        self.assertEqual(goal.phase,"turn")
        goal.step({"x_m":0,"y_m":0,"yaw_rad":-.02},.1)
        self.assertEqual(goal.phase,"drive")
        goal.step({"x_m":.001,"y_m":0,"yaw_rad":-.2},.2)
        self.assertEqual(goal.phase,"drive")
        goal.step({"x_m":.002,"y_m":0,"yaw_rad":-.4},.3)
        self.assertEqual(goal.phase,"turn")

    def test_two_centimetre_arrival_does_not_require_final_heading(self):
        goal=PointGoal({"x_m":0,"y_m":0,"yaw_rad":0},{"x_m":.1,"y_m":0},self.speed,self.cfg,0)
        self.assertEqual(goal.step({"x_m":.085,"y_m":0,"yaw_rad":math.pi},1),(0,0,True))

    def test_low_speed_long_turn_budget_exceeds_old_fixed_90_seconds(self):
        goal=PointGoal({"x_m":0,"y_m":0,"yaw_rad":0},{"x_m":-1,"y_m":0,"yaw_rad":0},ManualSpeed(.02,.08),self.cfg,0)
        self.assertGreater(goal.timeout_s,90)
        self.assertLessEqual(goal.timeout_s,self.cfg['max_timeout_s'])

    def test_five_metre_goal_has_enough_time_at_low_speed(self):
        origin={"x_m":0,"y_m":0,"yaw_rad":0}
        goal=PointGoal(origin,{"x_m":5,"y_m":0},ManualSpeed(.02,.08),self.cfg,0)
        self.assertGreater(goal.timeout_s,250)
        slow=PointGoal(origin,{"x_m":-5,"y_m":0,"yaw_rad":0},ManualSpeed(.005,.01),self.cfg,0)
        self.assertGreater(slow.timeout_s,1000)
        self.assertLessEqual(slow.timeout_s,3600)

    def test_five_metre_goal_completes_with_quantized_wheels(self):
        cfg=load_config(Path(__file__).resolve().parents[1]/'config/base_controller.json')
        hw=SimulatedHardware(cfg,Geometry.from_config(cfg));chassis=BaseController(cfg,hw,True);chassis.tick(0)
        profile={'linear_accel_mps2':.12,'angular_accel_radps2':.4}
        goal=PointGoal(chassis.odom.snapshot(),{'x_m':5,'y_m':0},ManualSpeed(.02,.08),self.cfg,0,profile)
        for i in range(1,5001):
            now=i*.1;v,w,done=goal.step(chassis.odom.snapshot(),now)
            if done:
                chassis.request_stop(now)
                break
            chassis.velocity(v,w,'five-metre-simulation',now,motion_profile=profile,continuation=i>1)
            chassis.tick(now)
        else:
            self.fail('five metre goal did not finish')
        self.assertGreaterEqual(chassis.odom.x,4.97)

    def test_total_timeout_is_separate_from_stall(self):
        goal=PointGoal({"x_m":0,"y_m":0,"yaw_rad":0},{"x_m":.2,"y_m":0},self.speed,self.cfg,0)
        with self.assertRaisesRegex(ValueError,"总运行时间"):
            goal.step({"x_m":.01,"y_m":0,"yaw_rad":0},goal.timeout_s+1)

    def test_position_arrival_enters_final_turn_before_completion(self):
        goal=PointGoal({"x_m":0,"y_m":0,"yaw_rad":0},
                       {"x_m":.1,"y_m":0,"yaw_rad":math.pi/2},self.speed,self.cfg,0)
        v,w,done=goal.step({"x_m":.09,"y_m":0,"yaw_rad":0},1)
        self.assertEqual(v,0)
        self.assertGreater(w,0)
        self.assertFalse(done)
        self.assertEqual(goal.phase,"final_turn")
        self.assertEqual(goal.step({"x_m":.09,"y_m":0,"yaw_rad":math.pi/2-.02},2),(0,0,True))

    def test_heading_only_goal_uses_shortest_wrap_direction(self):
        odom={"x_m":0,"y_m":0,"yaw_rad":math.radians(170)}
        goal=PointGoal(odom,{"x_m":0,"y_m":0,"yaw_rad":math.radians(-170)},self.speed,self.cfg,0)
        v,w,done=goal.step(odom,.1)
        self.assertEqual(goal.phase,"final_turn")
        self.assertEqual(v,0)
        self.assertGreater(w,0)
        self.assertAlmostEqual(goal.final_heading_error,math.radians(20))
        self.assertFalse(done)

    def test_final_turn_reacquires_position_after_drift(self):
        goal=PointGoal({"x_m":.1,"y_m":0,"yaw_rad":0},
                       {"x_m":.1,"y_m":0,"yaw_rad":math.pi/2},self.speed,self.cfg,0)
        v,w,done=goal.step({"x_m":.15,"y_m":0,"yaw_rad":.3},1)
        self.assertFalse(done)
        self.assertNotEqual(goal.phase,"final_turn")

    def test_final_heading_stall_has_distinct_reason(self):
        odom={"x_m":0,"y_m":0,"yaw_rad":0}
        goal=PointGoal(odom,{"x_m":0,"y_m":0,"yaw_rad":1},self.speed,self.cfg,0)
        with self.assertRaisesRegex(ValueError,"到点朝向调整"):
            goal.step(odom,7.1)

    def test_final_heading_must_not_complete_outside_position_tolerance(self):
        goal=PointGoal({"x_m":0,"y_m":0,"yaw_rad":0},
                       {"x_m":0,"y_m":0,"yaw_rad":1},self.speed,self.cfg,0)
        _,_,done=goal.step({"x_m":.025,"y_m":0,"yaw_rad":1},1)
        self.assertFalse(done)
        self.assertNotEqual(goal.phase,"arrived")

    def test_timeout_budget_includes_final_rotation(self):
        odom={"x_m":0,"y_m":0,"yaw_rad":0}
        a=PointGoal(odom,{"x_m":.1,"y_m":0},self.speed,self.cfg,0)
        b=PointGoal(odom,{"x_m":.1,"y_m":0,"yaw_rad":math.pi},self.speed,self.cfg,0)
        self.assertGreater(b.timeout_s,a.timeout_s)

    def test_quantized_chassis_converges_to_position_and_final_heading(self):
        cfg=load_config(Path(__file__).resolve().parents[1]/"config/base_controller.json")
        hardware=SimulatedHardware(cfg,Geometry.from_config(cfg))
        chassis=BaseController(cfg,hardware,True)
        chassis.tick(0)
        profile={"linear_accel_mps2":.12,"angular_accel_radps2":.4}
        target={"x_m":.07,"y_m":0,"yaw_rad":.65}
        goal=PointGoal(chassis.odom.snapshot(),target,ManualSpeed(.1,.6),self.cfg,0,profile)
        phases=set()
        for i in range(1,121):
            now=i*.1
            v,w,done=goal.step(chassis.odom.snapshot(),now)
            phases.add(goal.phase)
            if done:
                chassis.request_stop(now)
                break
            chassis.velocity(v,w,"test-goal",now,motion_profile=profile,continuation=i>1)
            chassis.tick(now)
        else:
            self.fail("goal did not converge: "+str(chassis.odom.snapshot()))
        for j in range(1,30):
            chassis.tick(now+j*.1)
        self.assertEqual(chassis.state,"DISABLED")
        self.assertIn("final_turn",phases)
        odom=chassis.odom.snapshot()
        self.assertLess(math.hypot(odom["x_m"]-.07,odom["y_m"]),.025)
        self.assertLess(abs(math.atan2(math.sin(odom["yaw_rad"]-.65),math.cos(odom["yaw_rad"]-.65))),.07)

    def test_final_turn_speed_and_braking_respect_slow_profile(self):
        profile={"linear_accel_mps2":.01,"angular_accel_radps2":.01}
        goal=PointGoal({"x_m":0,"y_m":0,"yaw_rad":0},
                       {"x_m":0,"y_m":0,"yaw_rad":.3},ManualSpeed(.1,.8),self.cfg,0,profile)
        v,w,done=goal.step({"x_m":0,"y_m":0,"yaw_rad":.2},1)
        self.assertEqual(v,0)
        self.assertFalse(done)
        self.assertLessEqual(abs(w),self.cfg["final_turn_max_radps"])
        self.assertLessEqual(abs(w),math.sqrt(2*.01*(.1-self.cfg["heading_tolerance_rad"]/2))+1e-9)


if __name__=="__main__":
    unittest.main()
