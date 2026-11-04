import json
import math
from pathlib import Path
import sys
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from car_base.ros_bridge import CommandGate, navigation_values


class NavigationContractTests(unittest.TestCase):
    def setUp(self):
        self.cfg = json.loads((ROOT/"config/base_controller.json").read_text())

    def test_quaternion_and_urdf_wheel_signs(self):
        status = {"odometry": {"x_m": 1, "y_m": 2, "yaw_rad": math.pi/2,
                               "linear_mps": 0.02, "angular_radps": 0.1,
                               "wheel_positions_rad": [1.0, 2.0]}}
        value = navigation_values(status, self.cfg)
        self.assertAlmostEqual(sum(n*n for n in value["quaternion"]), 1)
        self.assertAlmostEqual(value["quaternion"][2], math.sqrt(0.5))
        self.assertEqual(value["joint_positions"], [-1, 2])

    def test_ground_frame_and_drive_axle_center(self):
        p = ROOT/"models/h7_10/navigation/h7_10_navigation.urdf"
        robot = ET.parse(p).getroot()
        joints = {j.get("name"): j for j in robot.findall("joint")}
        fixed = joints["base_footprint_to_cad_base"]
        offset = [float(n) for n in fixed.find("origin").get("xyz").split()]
        for name, y in [("L-DLL", 0.217), ("R-DLL", -0.217)]:
            position = [float(n) for n in joints[name].find("origin").get("xyz").split()]
            actual = [a+b for a, b in zip(offset, position)]
            self.assertAlmostEqual(actual[0], 0)
            self.assertAlmostEqual(actual[1], y)
            self.assertAlmostEqual(actual[2], 0.1653/2)
        children = {j.find("child").get("link") for j in joints.values()}
        roots = {l.get("name") for l in robot.findall("link")}-children
        self.assertEqual(roots, {"base_footprint"})

    def test_navigation_timeout_requests_stop_once(self):
        g = CommandGate()
        g.accept(0.02, 0, 0)
        self.assertEqual(g.operation({"owner": None, "state": "DISABLED"}, "nav", 0.1, 0.2)[0], "velocity")
        g.accepted({"owner": "nav"}, "nav")
        self.assertEqual(g.operation({"owner": "nav", "state": "RUNNING"}, "nav", 0.3, 0.2)[0], "stop")
        self.assertIsNone(g.operation({"owner": None, "state": "STOPPING"}, "nav", 0.4, 0.2))

    def test_interrupted_navigation_does_not_replay_cached_velocity(self):
        g = CommandGate()
        g.accept(0.02, 0, 0)
        g.accepted({"owner": "nav"}, "nav")
        self.assertIsNone(g.operation({"owner": None, "state": "STOPPING"}, "nav", 0.05, 0.2))
        self.assertIsNone(g.operation({"owner": None, "state": "DISABLED"}, "nav", 0.1, 0.2))
        g.accept(0.02, 0, 0.11)
        self.assertEqual(g.operation({"owner": None, "state": "DISABLED"}, "nav", 0.12, 0.2)[0], "velocity")

    def test_blocked_navigation_command_is_discarded(self):
        g = CommandGate()
        g.accept(0.02, 0, 0)
        self.assertIsNone(g.operation({"owner": "manual", "state": "RUNNING"}, "nav", 0.05, 0.2))
        self.assertIsNone(g.operation({"owner": None, "state": "DISABLED"}, "nav", 0.1, 0.2))


if __name__ == "__main__":
    unittest.main()
