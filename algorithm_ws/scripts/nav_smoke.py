#!/usr/bin/env python3
"""Isolated AMCL + Nav2 lifecycle/path checks. Never sends a navigation goal."""
import argparse
import json
import math
import os
from pathlib import Path
import time
if os.environ.get('ROS_DOMAIN_ID') not in ('91', '92') or os.environ.get('H7_OFFLINE_TEST') != '1':
    raise SystemExit('Requires isolated domain 91/92')
import numpy as np
import rclpy
from rclpy.action import ActionClient
from geometry_msgs.msg import PoseWithCovarianceStamped, TransformStamped, Twist
from lifecycle_msgs.srv import GetState
from nav_msgs.msg import Odometry
from nav2_msgs.action import ComputePathToPose
from rosgraph_msgs.msg import Clock
from sensor_msgs.msg import LaserScan
from std_srvs.srv import Empty
from tf2_ros import TransformBroadcaster


def main():
    p = argparse.ArgumentParser(); p.add_argument('--output', required=True, type=Path)
    a = p.parse_args(); fixture = np.load(a.output / 'fixture.npz')
    start, goal, ranges = fixture['start'], fixture['goal'], fixture['ranges']
    rclpy.init(); node = rclpy.create_node('h7_offline_nav_regression')
    clock_pub = node.create_publisher(Clock, '/clock', 10)
    odom_pub = node.create_publisher(Odometry, '/odom', 10)
    scan_pub = node.create_publisher(LaserScan, '/scan_merged', 10)
    seed_pub = node.create_publisher(PoseWithCovarianceStamped, '/initialpose', 10)
    tf = TransformBroadcaster(node)
    poses, commands = [], []
    pose_sub = node.create_subscription(PoseWithCovarianceStamped, '/amcl_pose', poses.append, 10)
    cmd_sub = node.create_subscription(Twist, '/cmd_vel', lambda m: commands.append((m.linear.x, m.angular.z)), 10)
    names = ['map_server', 'amcl', 'controller_server', 'planner_server', 'bt_navigator', 'velocity_smoother']
    clients = {n: node.create_client(GetState, '/' + n + '/get_state') for n in names}
    state_futures, states = {}, {}
    update = node.create_client(Empty, '/request_nomotion_update')
    planner = ActionClient(node, ComputePathToPose, '/compute_path_to_pose')
    action_future = result_future = None
    started = time.monotonic(); last_scan = last_service = -1e6
    seed_at = None; sent_seed = False; path_result = None

    def stamp(target, at):
        target.sec, target.nanosec = divmod(round(at * 1e9), 10**9)

    while time.monotonic() - started < 85:
        elapsed = time.monotonic() - started; now = 10 + elapsed
        clock = Clock(); stamp(clock.clock, now); clock_pub.publish(clock)
        odom = Odometry(); stamp(odom.header.stamp, now)
        odom.header.frame_id = 'odom'; odom.child_frame_id = 'base_footprint'
        odom.pose.pose.orientation.w = 1.; odom_pub.publish(odom)
        transform = TransformStamped(); transform.header = odom.header
        transform.child_frame_id = 'base_footprint'; transform.transform.rotation.w = 1.
        tf.sendTransform(transform)
        if elapsed - last_scan >= .2:
            scan = LaserScan(); stamp(scan.header.stamp, now - .03)
            scan.header.frame_id = 'base_footprint'
            scan.angle_min = -math.pi; scan.angle_increment = 2 * math.pi / 720
            scan.angle_max = scan.angle_min + 719 * scan.angle_increment
            scan.scan_time = .2; scan.range_min = .5; scan.range_max = 20.
            scan.ranges = ranges.tolist(); scan_pub.publish(scan); last_scan = elapsed
        for name, future in list(state_futures.items()):
            if future.done():
                states[name] = future.result().current_state.label
                del state_futures[name]
        if elapsed - last_service >= 1:
            for name, client in clients.items():
                if name not in state_futures and client.service_is_ready():
                    state_futures[name] = client.call_async(GetState.Request())
            if sent_seed and update.service_is_ready(): update.call_async(Empty.Request())
            last_service = elapsed
        if states.get('amcl') == 'active' and not sent_seed:
            seed = PoseWithCovarianceStamped(); stamp(seed.header.stamp, now)
            seed.header.frame_id = 'map'; seed.pose.pose.position.x = float(start[0])
            seed.pose.pose.position.y = float(start[1]); seed.pose.pose.orientation.w = 1.
            seed.pose.covariance[0] = seed.pose.covariance[7] = .01
            seed.pose.covariance[35] = .01
            seed_pub.publish(seed); sent_seed = True; seed_at = elapsed
        if len(poses) >= 3 and all(states.get(n) == 'active' for n in names) and action_future is None and planner.server_is_ready():
            request = ComputePathToPose.Goal(); request.goal.header.frame_id = 'map'
            stamp(request.goal.header.stamp, now)
            request.goal.pose.position.x, request.goal.pose.position.y = float(goal[0]), float(goal[1])
            request.goal.pose.orientation.w = 1.; request.planner_id = 'GridBased'; request.use_start = False
            action_future = planner.send_goal_async(request)
        if action_future is not None and action_future.done() and result_future is None:
            handle = action_future.result()
            if not handle.accepted: break
            result_future = handle.get_result_async()
        if result_future is not None and result_future.done():
            path_result = result_future.result(); break
        rclpy.spin_once(node, timeout_sec=.02)
        time.sleep(.02)
    result = {'domain': os.environ['ROS_DOMAIN_ID'], 'lifecycle_states': states,
        'amcl_messages': len(poses), 'sent_navigate_to_pose_goals': 0,
        'nonzero_commands': sum(abs(v) > 1e-6 or abs(w) > 1e-6 for v, w in commands),
        'fixture_note': 'Synthetic static scans on a saved real map; no physical navigation accuracy claim.'}
    if poses:
        last = poses[-1].pose.pose
        yaw = 2 * math.atan2(last.orientation.z, last.orientation.w)
        result.update(amcl_position_error_m=float(np.linalg.norm(np.array([last.position.x, last.position.y]) - start)),
                      amcl_yaw_error_rad=abs(yaw))
    if path_result is not None:
        path = path_result.result.path
        result.update(plan_status=int(path_result.status), path_poses=len(path.poses),
            path_length_m=sum(math.hypot(b.pose.position.x-a.pose.position.x, b.pose.position.y-a.pose.position.y)
                              for a, b in zip(path.poses, path.poses[1:])))
    result['passed'] = (all(states.get(n) == 'active' for n in names) and len(poses) >= 3
        and result.get('amcl_position_error_m', 99) < .3 and result.get('amcl_yaw_error_rad', 99) < .2
        and result.get('plan_status') == 4 and result.get('path_poses', 0) >= 2 and not result['nonzero_commands'])
    (a.output / 'nav_result.json').write_text(json.dumps(result, indent=2)); print(json.dumps(result, indent=2))
    node.destroy_node(); rclpy.shutdown(); raise SystemExit(0 if result['passed'] else 1)

if __name__ == '__main__': main()
