import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from car_base.point_goal import PointGoal,load_point_config
from car_base.operator import ManualSpeed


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
        goal.step({"x_m":0,"y_m":0,"yaw_rad":-.1},.1)
        self.assertEqual(goal.phase,"drive")
        goal.step({"x_m":.001,"y_m":0,"yaw_rad":-.2},.2)
        self.assertEqual(goal.phase,"drive")
        goal.step({"x_m":.002,"y_m":0,"yaw_rad":-.4},.3)
        self.assertEqual(goal.phase,"turn")

    def test_two_centimetre_arrival_does_not_require_final_heading(self):
        goal=PointGoal({"x_m":0,"y_m":0,"yaw_rad":0},{"x_m":.1,"y_m":0},self.speed,self.cfg,0)
        self.assertEqual(goal.step({"x_m":.085,"y_m":0,"yaw_rad":math.pi},1),(0,0,True))

    def test_low_speed_long_turn_budget_exceeds_old_fixed_90_seconds(self):
        goal=PointGoal({"x_m":0,"y_m":0,"yaw_rad":0},{"x_m":-1,"y_m":0},ManualSpeed(.02,.08),self.cfg,0)
        self.assertGreater(goal.timeout_s,90)
        self.assertLessEqual(goal.timeout_s,180)

    def test_total_timeout_is_separate_from_stall(self):
        goal=PointGoal({"x_m":0,"y_m":0,"yaw_rad":0},{"x_m":.2,"y_m":0},self.speed,self.cfg,0)
        with self.assertRaisesRegex(ValueError,"总运行时间"):
            goal.step({"x_m":.01,"y_m":0,"yaw_rad":0},goal.timeout_s+1)


if __name__=="__main__":
    unittest.main()
