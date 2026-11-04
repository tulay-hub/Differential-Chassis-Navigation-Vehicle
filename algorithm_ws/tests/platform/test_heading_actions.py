"""Exercise actual ROS message/action construction with mocked action servers; never drives hardware."""
from concurrent.futures import Future
import importlib.util
import math
from pathlib import Path
from types import SimpleNamespace
import sys
import threading
import unittest
from unittest.mock import patch

from builtin_interfaces.msg import Time
from geometry_msgs.msg import PoseStamped
from nav_msgs.msg import Path as RosPath

ROOT=Path(__file__).resolve().parents[2]
source=ROOT/'src/web/h7_web_gateway/h7_web_gateway/h7_ros_adapter.py'
spec=importlib.util.spec_from_file_location('heading_adapter_under_test',source)
adapter=importlib.util.module_from_spec(spec);spec.loader.exec_module(adapter)


def done(value):
    future=Future();future.set_result(value);return future


class ActionServer:
    def __init__(self,planning=False):self.goals=[];self.planning=planning
    def server_is_ready(self):return True
    def send_goal_async(self,goal,**kwargs):
        self.goals.append(goal)
        path=RosPath();path.header.frame_id='map';pose=PoseStamped();pose.header.frame_id='map';pose.pose.position.x=1.;pose.pose.position.y=2.;path.poses=[pose]
        result=SimpleNamespace(status=4,result=SimpleNamespace(path=path))
        return done(SimpleNamespace(accepted=True,goal_id=SimpleNamespace(uuid=[0]*16),get_result_async=lambda:done(result)))


class HeadingActions(unittest.TestCase):
    def make(self):
        a=object.__new__(adapter.H7RosAdapter)
        a.guard=threading.RLock();a.cancel_unresolved=False
        a.get_clock=lambda:SimpleNamespace(now=lambda:SimpleNamespace(to_msg=lambda:Time()))
        a.navigator=ActionServer();a.planner=ActionServer(planning=True)
        return a

    def test_no_heading_uses_installed_tree_with_position_only_checker(self):
        a=self.make();pose={'x_m':1.,'y_m':2.,'yaw_rad':None,'planning_yaw_rad':.7}
        package=ROOT/'src/web/h7_web_gateway'
        with patch('ament_index_python.packages.get_package_share_directory',return_value=str(package)):
            self.assertEqual(a.navigate(pose,lambda _:None,lambda:True,lambda:True,lambda _:None),'SUCCEEDED')
        goal=a.navigator.goals[-1]
        self.assertTrue(Path(goal.behavior_tree).is_file())
        import xml.etree.ElementTree as ET
        tree=ET.parse(goal.behavior_tree)
        self.assertEqual(tree.find('.//ComputePathToPose').attrib['planner_id'],'PositionOnlyGridBased')
        self.assertEqual(tree.find('.//FollowPath').attrib['goal_checker_id'],'position_only_goal_checker')
        self.assertAlmostEqual(goal.pose.pose.orientation.z,math.sin(.7/2))

    def test_fixed_heading_including_zero_does_not_use_position_only_tree(self):
        for angle in (0.,math.pi/2):
            a=self.make();pose={'x_m':1.,'y_m':2.,'yaw_rad':angle}
            self.assertEqual(a.navigate(pose,lambda _:None,lambda:True,lambda:True,lambda _:None),'SUCCEEDED')
            goal=a.navigator.goals[-1]
            self.assertEqual(goal.behavior_tree,'')
            self.assertAlmostEqual(goal.pose.pose.orientation.z,math.sin(angle/2))

    def test_preview_selects_matching_planner(self):
        a=self.make()
        for angle,planner in [(None,'PositionOnlyGridBased'),(0.,'GridBased'),(math.pi/2,'GridBased')]:
            result=a.preview({'x_m':1.,'y_m':2.,'yaw_rad':angle,'planning_yaw_rad':.4})
            self.assertEqual(a.planner.goals[-1].planner_id,planner)
            self.assertEqual(result['frame_id'],'map')


if __name__=='__main__':unittest.main(verbosity=2)
