#!/usr/bin/env python3
"""Read-only stationary gyro calibration; never sends motor commands."""
import argparse
import json
import time
from pathlib import Path
import numpy as np
import rclpy
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import Imu
from nav_msgs.msg import Odometry


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--wheel-topic', default='/wheel/odom')
    parser.add_argument('--seconds', type=float, default=30)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    rclpy.init(); node = Node('calibrate_116_gyro_bias')
    samples, wheels, accelerations = [], [], []
    def imu(msg):
        samples.append([msg.angular_velocity.x, msg.angular_velocity.y, msg.angular_velocity.z])
        accelerations.append([msg.linear_acceleration.x, msg.linear_acceleration.y,
                              msg.linear_acceleration.z])
    def wheel(msg):
        p = msg.pose.pose.position; v = msg.twist.twist
        wheels.append([p.x, p.y, v.linear.x, v.angular.z])
    subscriptions = [node.create_subscription(Imu, '/livox/imu_192_168_1_116', imu,
                                               qos_profile_sensor_data),
                     node.create_subscription(Odometry, args.wheel_topic, wheel, 20)]
    print('Keep chassis stationary: collecting gyro bias...', flush=True)
    end = time.monotonic()+args.seconds
    while time.monotonic() < end:
        rclpy.spin_once(node, timeout_sec=.05)
    a, w, acc = np.asarray(samples), np.asarray(wheels), np.asarray(accelerations)
    if len(a) < args.seconds*80 or len(w) < args.seconds*4:
        raise RuntimeError('Insufficient IMU/wheel samples; calibration not saved')
    if (not np.isfinite(a).all() or np.max(np.std(a, axis=0)) > .005
            or np.linalg.norm(np.mean(a, axis=0)) > .10
            or np.max(np.abs(w[:, 2])) > .003 or np.max(np.abs(w[:, 3])) > .01
            or np.max(np.linalg.norm(w[:, :2]-w[0, :2], axis=1)) > .002
            or np.max(np.std(acc, axis=0)) > .03):
        raise RuntimeError('Motion/noise detected; calibration not saved')
    report = dict(sensor='192.168.1.116', axes='raw sensor axes, same directions as lidar_front_left_scan',
                  gyro_units='rad/s', samples=len(a), duration_s=args.seconds,
                  bias_rad_s=np.mean(a, axis=0).tolist(),
                  std_rad_s=np.std(a, axis=0).tolist(),
                  covariance=np.diag(np.maximum(4*np.var(a, axis=0), 2.5e-5)).tolist(),
                  timestamp_utc=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()))
    output = root/'config/imu_bias.json'
    if output.exists():
        (root/'backup'/('imu_bias_'+str(time.time_ns())+'.json')).write_text(output.read_text())
    output.write_text(json.dumps(report, indent=2)+'\n')
    print(json.dumps(report), flush=True)
    node.destroy_node(); rclpy.shutdown()


if __name__ == '__main__':
    main()
