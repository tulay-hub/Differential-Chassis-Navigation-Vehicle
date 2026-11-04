"""Isolated localization and plan-only regression; no navigation goal is sent."""
import os
from pathlib import Path
from launch import LaunchDescription
from launch_ros.actions import Node


def generate_launch_description():
    if os.environ.get('ROS_DOMAIN_ID') not in ('91', '92') or os.environ.get('H7_OFFLINE_TEST') != '1':
        raise RuntimeError('This test must run in isolated domain 91/92')
    output = Path(os.environ['H7_TEST_OUTPUT'])
    params = str(output / 'params.yaml')
    tree = '/home/norco/h7_mapping_ws/src/h7_navigation_bringup/behavior_trees/'
    nodes = []
    for package, executable, name, extra, remaps in [
        ('nav2_map_server', 'map_server', 'map_server',
         {'yaml_filename': str(output / 'fixture_map.yaml')}, []),
        ('nav2_amcl', 'amcl', 'amcl', {}, []),
        ('nav2_controller', 'controller_server', 'controller_server', {}, [('cmd_vel', '/cmd_vel_nav')]),
        ('nav2_planner', 'planner_server', 'planner_server', {}, []),
        ('nav2_bt_navigator', 'bt_navigator', 'bt_navigator',
         {'default_nav_to_pose_bt_xml': tree + 'navigate_to_pose.xml',
          'default_nav_through_poses_bt_xml': tree + 'navigate_through_poses.xml'}, []),
        ('nav2_velocity_smoother', 'velocity_smoother', 'velocity_smoother', {},
         [('cmd_vel', '/cmd_vel_nav'), ('cmd_vel_smoothed', '/cmd_vel')]),
    ]:
        nodes.append(Node(package=package, executable=executable, name=name,
                          output='screen', parameters=[params, extra], remappings=remaps))
    nodes.append(Node(package='nav2_lifecycle_manager', executable='lifecycle_manager',
        name='lifecycle_manager_regression', output='screen', parameters=[{
            'use_sim_time': True, 'autostart': True, 'bond_timeout': 4.0,
            'node_names': ['map_server', 'amcl', 'controller_server', 'planner_server',
                           'bt_navigator', 'velocity_smoother']}]))
    return LaunchDescription(nodes)
