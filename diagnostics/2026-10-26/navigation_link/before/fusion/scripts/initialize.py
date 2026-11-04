#!/usr/bin/env python3
"""Start at current wheel pose rather than silently jumping odom back to zero."""
import json
import time
from pathlib import Path
import yaml
import rclpy
from rclpy.node import Node
from nav_msgs.msg import Odometry
from sensor_msgs.msg import Imu
from rclpy.qos import qos_profile_sensor_data
from fusion_math import yaw_from_quaternion

root = Path(__file__).resolve().parents[1]
cfg = json.loads((root/'config/settings.json').read_text())
rclpy.init(); n = Node('initialize_encoder_imu_fusion'); readings = {}; imu_received = []
def cb(m):
    readings['wheel'] = m
subs = [n.create_subscription(Odometry, cfg['wheel_topic'], cb, 10),
        n.create_subscription(Imu, '/livox/imu_192_168_1_116',
                              lambda m: imu_received.append(m.header.stamp), qos_profile_sensor_data)]
end = time.monotonic()+8
while time.monotonic() < end and ('wheel' not in readings or len(imu_received) < 20):
    rclpy.spin_once(n, timeout_sec=.1)
if 'wheel' not in readings or len(imu_received) < 20:
    raise RuntimeError('Wheel odometry or 116 IMU unavailable; not starting fusion')
m = readings['wheel']
if abs(m.twist.twist.linear.x) > .003 or abs(m.twist.twist.angular.z) > .01:
    raise RuntimeError('Keep robot stationary while starting or restarting fusion')
state = [0.0]*15; state[0] = m.pose.pose.position.x; state[1] = m.pose.pose.position.y
state[5] = yaw_from_quaternion(m.pose.pose.orientation)
params = yaml.safe_load((root/'config/ekf.yaml').read_text())
params['/**']['ros__parameters']['initial_state'] = state
(root/'config/ekf_runtime.yaml').write_text(yaml.safe_dump(params))
print('Initialized at current wheel pose:', state[:6], flush=True)
n.destroy_node(); rclpy.shutdown()
