#!/usr/bin/env python3
"""End-to-end synthetic room through fusion, projection and SLAM in domain 91."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import numpy as np
import rclpy
from nav_msgs.msg import OccupancyGrid
from sensor_msgs.msg import PointCloud2, LaserScan
from geometry_msgs.msg import Twist
from rclpy.qos import QoSProfile, DurabilityPolicy, ReliabilityPolicy, qos_profile_sensor_data
from h7_lidar_checks.core import POINT_DTYPE

if os.environ.get('ROS_DOMAIN_ID') != '91' or os.environ.get('ROS_LOCALHOST_ONLY') != '1':
    raise SystemExit('Requires isolated localhost domain 91')

root = Path(os.environ['H7_PLATFORM_ROOT'])
out = root/'validation/platform_20261030/pipeline'
out.mkdir(parents=True, exist_ok=True)
os.environ['H7_ALLOW_SYNTHETIC'] = '1'
rclpy.init(args=[])
node = rclpy.create_node('h7_platform_acceptance')
processes = []
logs = []
counts = {'cloud': 0, 'scan': 0, 'map': 0}
latest = {}
commands = []

def receive(kind, msg):
    counts[kind] += 1
    latest[kind] = msg

try:
    until = time.monotonic()+3
    while time.monotonic() < until:
        rclpy.spin_once(node, timeout_sec=.1)
    if any(name != node.get_name() for name in node.get_node_names()):
        raise RuntimeError('Domain 91 is already in use')
    subs = [
        node.create_subscription(PointCloud2, '/points_merged', lambda m: receive('cloud', m), qos_profile_sensor_data),
        node.create_subscription(LaserScan, '/scan_merged', lambda m: receive('scan', m), qos_profile_sensor_data),
        node.create_subscription(OccupancyGrid, '/map', lambda m: receive('map', m),
                                 QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                                            durability=DurabilityPolicy.TRANSIENT_LOCAL)),
        node.create_subscription(Twist, '/cmd_vel', lambda m: commands.append((m.linear.x, m.angular.z)), 10)]
    commands_to_start = [('fixture', ['/usr/bin/python3', str(root/'tests/platform/fixture_room.py')])]
    commands_to_start += [(name, ['ros2', 'launch', 'h7_platform_bringup', name+'.launch.py'])
                          for name in ['fusion', 'scan', 'mapping']]
    for name, command in commands_to_start:
        log = (out/(name+'.log')).open('w')
        logs.append(log)
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log,
                                   stderr=subprocess.STDOUT, start_new_session=True)
        processes.append((name, process))
    until = time.monotonic()+40
    while time.monotonic() < until:
        if any(p.poll() is not None for _, p in processes):
            raise RuntimeError('A pipeline process exited; inspect component logs')
        rclpy.spin_once(node, timeout_sec=.05)
        if counts['cloud'] >= 40 and counts['scan'] >= 40 and counts['map'] >= 2:
            break
    if any(counts[k] == 0 for k in counts):
        raise RuntimeError('Missing pipeline output: '+str(counts))
    cloud = latest['cloud']
    points = np.frombuffer(cloud.data, dtype=POINT_DTYPE, count=cloud.width)
    residual = np.minimum(np.abs(np.abs(points['x'])-3), np.abs(np.abs(points['y'])-3))
    scan = latest['scan']
    grid = np.array(latest['map'].data)
    prefixes = {}
    from ament_index_python.packages import get_package_prefix
    for name in ['livox_ros_driver2', 'h7_lidar_fusion_cpp', 'h7_platform_bringup', 'h7_web_gateway', 'h7_telemetry', 'slam_toolbox', 'nav2_amcl']:
        prefixes[name] = get_package_prefix(name)
    report = {'counts': counts, 'sensor_ids': sorted(int(v) for v in np.unique(points['sensor_id'])),
              'max_wall_residual_m': float(residual.max()),
              'finite_scan_rays': int(np.isfinite(scan.ranges).sum()),
              'occupied_map_cells': int((grid >= 65).sum()), 'prefixes': prefixes,
              'nonzero_commands': sum(abs(v)+abs(w) > 1e-6 for v, w in commands),
              'note': 'Synthetic static scene; not a physical precision or navigation test'}
    report['passed'] = (report['sensor_ids'] == [116, 197] and report['max_wall_residual_m'] < 1e-4
                        and report['finite_scan_rays'] > 100 and report['occupied_map_cells'] > 30
                        and not report['nonzero_commands']
                        and all(p.startswith(str(root/'install')+'/') for p in prefixes.values()))
    (out/'result.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2), flush=True)
    if not report['passed']:
        raise RuntimeError('Pipeline acceptance failed')
finally:
    for name, process in reversed(processes):
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGINT)
            try:
                process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=5)
    for log in logs:
        log.close()
    node.destroy_node()
    rclpy.shutdown()

