import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from car_base.h7_motion_interlock import MAX_LEASE_S, MotionInterlock
from car_base.ros_bridge import CommandGate


class MotionInterlockTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='h7_interlock_');self.addCleanup(self.tmp.cleanup)
        self.g=MotionInterlock(Path(self.tmp.name)/'runtime')

    def test_legacy_and_expiring_navigation_permit(self):
        self.assertTrue(self.g.allowed(100))
        self.g.arm(0,'job-123',100)
        self.assertTrue(self.g.allowed(100.1));self.assertFalse(self.g.allowed(100+MAX_LEASE_S+.01))
        self.assertFalse(self.g.heartbeat(0,'job-123',101))
        self.assertFalse(self.g.allowed(101))

    def test_stop_epoch_prevents_late_arm_and_heartbeat(self):
        self.g.arm(0,'job-a',100);self.g.stop('用户停车')
        self.assertFalse(self.g.allowed(100.1));self.assertFalse(self.g.heartbeat(0,'job-a',100.1))
        with self.assertRaisesRegex(ValueError,'状态已改变'):self.g.arm(0,'job-b',100.1)
        self.g.arm(1,'job-b',100.1);self.assertTrue(self.g.allowed(100.2))

    def test_reserved_goal_cannot_drive_until_accepted_and_stop_wins_race(self):
        self.g.reserve(0,'job-a');self.assertFalse(self.g.allowed(100))
        self.assertFalse(self.g.activate(0,'job-other',100))
        self.g.stop('停止')
        self.assertFalse(self.g.activate(0,'job-a',100));self.assertFalse(self.g.allowed(100))
        self.g.reserve(1,'job-b');self.assertTrue(self.g.activate(1,'job-b',100))
        self.assertTrue(self.g.allowed(100.1));self.assertFalse(self.g.allowed(101))

    def test_between_points_authority_is_held_until_next_acceptance(self):
        self.g.reserve(0,'job-route');self.assertTrue(self.g.activate(0,'job-route',100))
        self.assertTrue(self.g.hold(0,'job-route',100.1));self.assertFalse(self.g.allowed(100.2))
        self.assertTrue(self.g.activate(0,'job-route',100.2));self.assertTrue(self.g.allowed(100.3))
        self.g.stop();self.assertFalse(self.g.hold(0,'job-route',100.3));self.assertFalse(self.g.activate(0,'job-route',100.3))

    def test_invalid_state_fails_closed(self):
        self.g.directory.mkdir();self.g.state_path.write_text('{bad')
        self.assertFalse(self.g.allowed(10))
        self.g.state_path.write_text(json.dumps({'schema':1,'epoch':0,'mode':'nav','issued_mono_s':0,'expires_mono_s':999}))
        self.assertFalse(self.g.allowed(10))
        with patch.object(Path,'lstat',side_effect=PermissionError('denied')):self.assertFalse(self.g.allowed(10))

    def test_blocked_command_gate_requests_stop_for_its_owner(self):
        gate=CommandGate();gate.accept(.1,0,10);gate.owns_motion=True
        self.g.arm(0,'job-a',10);self.g.stop()
        if not self.g.allowed(10.1):gate.clear()
        self.assertEqual(gate.operation({'owner':'bridge','state':'RUNNING'},'bridge',10.1,.2),('stop',{}))
        gate.accept(.1,0,10.2)
        if not self.g.allowed(10.2):gate.clear()
        self.assertIsNone(gate.operation({'owner':None,'state':'DISABLED'},'bridge',10.2,.2))


if __name__=='__main__':unittest.main()
