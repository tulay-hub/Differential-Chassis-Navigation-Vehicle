import ast
import math
import time
import unittest
from pathlib import Path
import yaml

ROOT=Path(__file__).resolve().parent
source=(ROOT/'h7_gateway_core.py').read_text()
node=next(n for n in ast.parse(source).body if isinstance(n,ast.ClassDef) and n.name=='ProgressWatchdog')
ns={'math':math,'time':time,'finite_number':lambda x:type(x) in (int,float) and math.isfinite(x)}
exec(compile(ast.Module(body=[node],type_ignores=[]),'installed_candidate_watchdog','exec'),ns)
Watchdog=ns['ProgressWatchdog']

class RotationProgressTests(unittest.TestCase):
    def test_slow_rotation_without_translation_keeps_leg_alive(self):
        watch=Watchdog(100,10,now=0);watch.observe(3,now=0)
        for second in range(31):
            watch.observe_rotation(second*.03,now=second)
            self.assertIsNone(watch.reason(now=second))

    def test_stationary_and_small_jitter_still_time_out(self):
        for headings in [[0.0]*12,[.02,-.02]*6]:
            watch=Watchdog(100,10,now=0);watch.observe(3,now=0)
            for second,heading in enumerate(headings):watch.observe_rotation(heading,now=second)
            self.assertIsNotNone(watch.reason(now=11))

    def test_turning_then_stuck_times_out(self):
        watch=Watchdog(100,10,now=0);watch.observe_rotation(0,now=0)
        watch.observe_rotation(.2,now=8)
        self.assertIsNone(watch.reason(now=17))
        self.assertIsNotNone(watch.reason(now=19))

    def test_heading_wrap_is_small_change(self):
        watch=Watchdog(100,10,now=0)
        watch.observe_rotation(math.pi-.01,now=0)
        watch.observe_rotation(-math.pi+.01,now=9)
        self.assertIsNotNone(watch.reason(now=11))

    def test_actual_rotation_across_wrap_counts(self):
        watch=Watchdog(100,10,now=0)
        watch.observe_rotation(math.pi-.06,now=0)
        watch.observe_rotation(-math.pi+.06,now=9)
        self.assertIsNone(watch.reason(now=11))

    def test_invalid_heading_does_not_extend_progress(self):
        watch=Watchdog(100,10,now=0)
        for yaw in [None,True,'1',float('nan'),float('inf')]:watch.observe_rotation(yaw,now=9)
        self.assertIsNotNone(watch.reason(now=11))

    def test_goal_timeout_still_bounds_continuous_spinning(self):
        watch=Watchdog(20,10,now=0)
        for second in range(22):watch.observe_rotation(second*.2,now=second)
        self.assertEqual(watch.reason(now=21),'导航单点运行超时')

    def test_distance_progress_contract_is_preserved(self):
        watch=Watchdog(100,10,now=0);watch.observe(3,now=0);watch.observe(2.9,now=9)
        self.assertIsNone(watch.reason(now=11));self.assertIsNotNone(watch.reason(now=20))

    def test_configuration_keeps_speed_limits_and_raises_only_yaw_accel(self):
        base=yaml.safe_load((ROOT/'installed_navigation.yaml').read_text())
        new=yaml.safe_load((ROOT/'navigation.yaml').read_text())
        c=new['controller_server']['ros__parameters'];s=new['velocity_smoother']['ros__parameters']
        self.assertEqual(c['progress_checker'],{'plugin':'nav2_controller::PoseProgressChecker','required_movement_radius':.05,'required_movement_angle':.1,'movement_time_allowance':20.0})
        self.assertEqual(c['FollowPath']['max_angular_accel'],.6)
        self.assertEqual(s['max_accel'],[.1,0,.6])
        self.assertEqual(c['FollowPath']['rotate_to_heading_angular_vel'],base['controller_server']['ros__parameters']['FollowPath']['rotate_to_heading_angular_vel'])
        self.assertEqual(s['max_velocity'],base['velocity_smoother']['ros__parameters']['max_velocity'])
        self.assertEqual(new['bt_navigator'],base['bt_navigator'])

if __name__=='__main__':unittest.main(verbosity=2)
