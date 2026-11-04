#!/usr/bin/env python3
"""Correct 116 gyro, prepare wheel velocity, gate fused odometry and its TF."""
import copy
import json
import os
import time
from pathlib import Path
import numpy as np
import rclpy
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data, QoSProfile, ReliabilityPolicy
from rclpy.callback_groups import MutuallyExclusiveCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from sensor_msgs.msg import Imu
from nav_msgs.msg import Odometry
from std_msgs.msg import String
from geometry_msgs.msg import TransformStamped
from tf2_ros import Buffer, TransformListener, TransformBroadcaster
from fusion_math import rotation_matrix, corrected_gyro
from fusion_watchdog import InputWatchdog


class FusionIO(Node):
    def __init__(self):
        super().__init__(os.environ.get('TULAY_FUSION_NODE','encoder_imu_io'))
        root = Path(__file__).resolve().parents[1]
        self.cfg = json.loads(Path(os.environ.get('TULAY_FUSION_CONFIG',root/'config/settings.json')).read_text())
        self.bias = json.loads((root/'config/imu_bias.json').read_text())
        self.tf_buffer = Buffer(); self.listener = TransformListener(self.tf_buffer, self)
        self.broadcaster = TransformBroadcaster(self) if self.cfg['publish_tf'] else None
        self.imu_pub = self.create_publisher(Imu, self.cfg.get('imu_output_topic','/imu/lidar_116'), qos_profile_sensor_data)
        self.wheel_pub = self.create_publisher(Odometry, self.cfg.get('wheel_measurement_topic','/fusion/wheel_measurement'), 10)
        self.odom_pub = self.create_publisher(Odometry, self.cfg['output_topic'], 20)
        self.status_pub = self.create_publisher(String, self.cfg.get('status_topic','/fusion/status'), 10)
        self.watchdog=InputWatchdog();self.announced_fault=False
        self.last_wheel = self.last_imu = self.last_candidate = None
        self.last_imu_stamp = None
        self.ever_live = False; self.fault_latched = False
        self.counts = dict(wheel=0, imu=0, candidate=0, output=0, imu_rejected=0)
        self.rotation = None; self.rotation_updated = 0
        self.raw_imu_count = 0; self.last_raw_imu_receipt = None; self.max_raw_imu_gap = 0.0
        self.publish_max_s = {}
        # IMU input, estimator output and status may make progress independently.
        self.imu_group=MutuallyExclusiveCallbackGroup()
        self.output_group=MutuallyExclusiveCallbackGroup()
        self.status_group=MutuallyExclusiveCallbackGroup()
        latest=QoSProfile(depth=1,reliability=ReliabilityPolicy.BEST_EFFORT)
        self.subs = [
            self.create_subscription(Imu, '/livox/imu_192_168_1_116', self.imu,
                                     latest,callback_group=self.imu_group),
            self.create_subscription(Odometry, self.cfg['wheel_topic'], self.wheel, latest),
            self.create_subscription(Odometry, self.cfg.get('candidate_topic','/fusion/odom_candidate'), self.candidate, latest,callback_group=self.output_group)]
        self.timer = self.create_timer(.5, self.status,callback_group=self.status_group)

    def timed_call(self, label, action, *args):
        started = time.monotonic()
        try:
            return action(*args)
        finally:
            duration = time.monotonic()-started
            self.publish_max_s[label] = max(self.publish_max_s.get(label, 0.0), duration)
            if duration > .2:
                self.get_logger().warning('Publish call blocked: %s %.3fs' % (label, duration))

    def stamp_valid(self, stamp):
        age = (self.get_clock().now().nanoseconds-(stamp.sec*10**9+stamp.nanosec))/1e9
        return -.05 <= age <= .5

    def wheel(self, msg):
        if (msg.header.frame_id != 'odom' or msg.child_frame_id != 'base_footprint'
                or not self.stamp_valid(msg.header.stamp)):
            return
        v = msg.twist.twist.linear.x
        if not np.isfinite(v):
            return
        self.last_wheel = time.monotonic(); self.counts['wheel'] += 1
        self.watchdog.observe('wheel',self.last_wheel)
        prepared = copy.deepcopy(msg)
        # Only vx is fused. This is a tunable nominal variance, not calibrated accuracy.
        prepared.twist.covariance[0] = self.cfg['wheel_vx_variance']
        self.timed_call('wheel', self.wheel_pub.publish, prepared)

    def imu(self, msg):
        receipt = time.monotonic()
        if self.last_raw_imu_receipt is not None:
            gap = receipt-self.last_raw_imu_receipt
            self.max_raw_imu_gap = max(self.max_raw_imu_gap, gap)
            if gap > .25:
                self.get_logger().warning('Raw 116 IMU callback gap: %.3fs' % gap)
        self.last_raw_imu_receipt = receipt; self.raw_imu_count += 1
        stamp = msg.header.stamp.sec*10**9+msg.header.stamp.nanosec
        if (not self.stamp_valid(msg.header.stamp)
                or (self.last_imu_stamp is not None and stamp <= self.last_imu_stamp)):
            self.counts['imu_rejected'] += 1
            return
        if self.last_imu_stamp is not None and stamp-self.last_imu_stamp < 10**9/self.cfg['imu_rate_hz']:
            return
        try:
            if self.rotation is None or time.monotonic()-self.rotation_updated > 2:
                transform = self.tf_buffer.lookup_transform('base_footprint',
                    'lidar_front_left_scan', rclpy.time.Time())
                q = transform.transform.rotation
                self.rotation = rotation_matrix(q.x, q.y, q.z, q.w)
                self.rotation_updated = time.monotonic()
            w = corrected_gyro([msg.angular_velocity.x, msg.angular_velocity.y,
                                msg.angular_velocity.z], self.bias['bias_rad_s'], self.rotation)
            cov = self.rotation @ np.asarray(self.bias['covariance']) @ self.rotation.T
        except Exception as exc:
            self.get_logger().warning(str(exc), throttle_duration_sec=5)
            return
        clean = Imu(); clean.header.stamp = msg.header.stamp
        clean.header.frame_id = 'base_footprint'
        clean.orientation_covariance[0] = -1.0  # Raw identity quaternion is NOT an attitude estimate.
        clean.linear_acceleration_covariance[0] = -1.0  # Raw Livox acceleration is in g; unused.
        clean.angular_velocity.x, clean.angular_velocity.y, clean.angular_velocity.z = map(float, w)
        clean.angular_velocity_covariance = cov.reshape(-1).tolist()
        self.timed_call('imu', self.imu_pub.publish, clean); self.last_imu_stamp = stamp
        self.last_imu = time.monotonic(); self.counts['imu'] += 1
        self.watchdog.observe('imu',self.last_imu)

    def healthy(self):
        return self.watchdog.state(time.monotonic())['healthy']

    def candidate(self, msg):
        self.last_candidate = time.monotonic(); self.counts['candidate'] += 1
        if not self.healthy() or not self.stamp_valid(msg.header.stamp):
            return
        self.timed_call('odom', self.odom_pub.publish, msg); self.ever_live = True; self.counts['output'] += 1
        self.watchdog.mark_output()
        if self.broadcaster:
            t = TransformStamped(); t.header = msg.header; t.child_frame_id = msg.child_frame_id
            p = msg.pose.pose.position
            t.transform.translation.x = p.x; t.transform.translation.y = p.y
            t.transform.translation.z = p.z; t.transform.rotation = msg.pose.pose.orientation
            self.timed_call('tf', self.broadcaster.sendTransform, t)

    def status(self):
        now = time.monotonic()
        state=self.watchdog.state(now)
        if state['restart_required'] and not self.announced_fault:
            self.get_logger().error('Odometry fault latched: '+json.dumps(state));self.announced_fault=True
        report = dict(self.counts, **state, executor='multi_threaded_3_latest',
            publish_max_s=dict(self.publish_max_s),
            raw_imu_count=self.raw_imu_count, max_raw_imu_gap_s=self.max_raw_imu_gap,
            raw_imu_age_s=None if self.last_raw_imu_receipt is None else now-self.last_raw_imu_receipt,
            output_topic=self.cfg['output_topic'], publish_tf=self.cfg['publish_tf'])
        self.timed_call('status', self.status_pub.publish, String(data=json.dumps(report)))


def main():
    rclpy.init(); node = FusionIO(); executor=MultiThreadedExecutor(num_threads=3);executor.add_node(node)
    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    finally:
        executor.shutdown();node.destroy_node(); rclpy.try_shutdown()


if __name__ == '__main__':
    main()
