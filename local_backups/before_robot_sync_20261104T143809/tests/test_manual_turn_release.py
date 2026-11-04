import math
from pathlib import Path
import unittest
from car_base.controller import BaseController
from car_base.hardware import SimulatedHardware
from car_base.model import Geometry,load_config

class ManualTurnReleaseTests(unittest.TestCase):
    def make(self,v=.13,w=.4,manual=True):
        cfg=load_config(Path(__file__).resolve().parents[1]/'config/base_controller.json')
        g=Geometry.from_config(cfg);c=BaseController(cfg,SimulatedHardware(cfg,g),True);c.tick(0)
        profile={'linear_accel_mps2':.12,'angular_accel_radps2':.4}
        c.velocity(v,w,'test',.001,motion_profile=profile,manual_rearm=manual)
        for step in range(1,51):c.heartbeat('test',step*.1);c.tick(step*.1)
        return c,profile

    def release(self,v,w,manual):
        c,p=self.make(v,w,manual);yaw=c.odom.unwrapped_yaw
        c.velocity(v,0,'test',5.001,motion_profile=p,continuation=True,manual_rearm=manual)
        equal=None
        for step in range(1,41):
            before=c.ramp_reference;body_before=c.g.body_velocity(*before)
            c.heartbeat('test',5+step*.1);c.tick(5+step*.1)
            after=c.ramp_reference
            for a,b in zip(before,after):
                limit=c.cfg['limits']['wheel_decel_rpmps' if abs(b)<abs(a) else 'wheel_accel_rpmps']*.1
                self.assertLessEqual(abs(b-a),limit+1e-7)
            self.assertLessEqual(max(map(abs,after)),c.cfg['limits']['wheel_rpm'])
            self.assertLessEqual(abs(c.g.body_velocity(*after)[0]-body_before[0]),.012+1e-7)
            if equal is None and abs(after[0]-after[1])<1e-6:equal=step*.1
        return equal,abs(c.odom.unwrapped_yaw-yaw)

    def test_left_right_and_reverse_release_reduce_residual_yaw_within_existing_slew(self):
        for v in (.13,-.13):
            for w in (.4,-.4):
                with self.subTest(v=v,w=w):
                    old_time,old_yaw=self.release(v,w,False)
                    new_time,new_yaw=self.release(v,w,True)
                    self.assertLessEqual(new_time,.5);self.assertLess(new_time,old_time)
                    self.assertLess(new_yaw,old_yaw*.6)

    def test_high_speed_release_does_not_wait_for_full_straight_speed(self):
        old_time,old_yaw=self.release(.25,.7,False)
        new_time,new_yaw=self.release(.25,.7,True)
        self.assertLessEqual(new_time,.7+1e-9);self.assertLess(new_yaw,old_yaw*.6)

    def test_turn_build_up_still_obeys_requested_angular_acceleration(self):
        c,p=self.make(w=0)
        c.velocity(.13,.4,'test',5.001,continuation=True,motion_profile=p,manual_rearm=True)
        for step in range(1,16):
            before=c.g.body_velocity(*c.ramp_reference)[1]
            c.heartbeat('test',5+step*.1);c.tick(5+step*.1)
            self.assertLessEqual(abs(c.g.body_velocity(*c.ramp_reference)[1]-before),.04+1e-7)

    def test_opposite_turn_brakes_to_zero_before_building_reverse_turn(self):
        c,p=self.make();c.velocity(.13,-.4,'test',5.001,continuation=True,motion_profile=p,manual_rearm=True)
        zero=False;negative=False
        for step in range(1,31):
            before=c.g.body_velocity(*c.ramp_reference)[1]
            c.heartbeat('test',5+step*.1);c.tick(5+step*.1)
            w=c.g.body_velocity(*c.ramp_reference)[1]
            if abs(w)<1e-6:zero=True
            if w< -1e-6:
                self.assertTrue(zero);negative=True;self.assertLessEqual(abs(w-before),.04+1e-7)
        self.assertTrue(negative)
