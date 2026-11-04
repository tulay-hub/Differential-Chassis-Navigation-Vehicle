#!/usr/bin/env python3
"""Correct 116 gyro, prepare wheel velocity, gate fused odometry and its TF."""
import copy
import json
import time
from pathlib import Path
import numpy as np
import rclpy
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import Imu
from nav_msgs.msg import Odometry
from std_msgs.msg import String
from geometry_msgs.msg import TransformStamped
from tf2_ros import Buffer, TransformListener, TransformBroadcaster
from fusion_math import rotation_matrix, corrected_gyro


class FusionIO(Node):
    def __init__(self):
        super().__init__('encoder_imu_io')
        root = Path(__file__).resolve().parents[1]
        self.cfg = json.loads((root/'config/settings.json').read_text())
        self.bias = json.loads((root/'config/imu_bias.json').read_text())
        self.tf_buffer = Buffer(); self.listener = TransformListener(self.tf_buffer, self)
        self.broadcaster = TransformBroadcaster(self) if self.cfg['publish_tf'] else None
        self.imu_pub = self.create_publisher(Imu, '/imu/lidar_116', qos_profile_sensor_data)
        self.wheel_pub = self.create_publisher(Odometry, '/fusion/wheel_measurement', 10)
        self.odom_pub = self.create_publisher(Odometry, self.cfg['output_topic'], 20)
        self.status_pub = self.create_publisher(String, '/fusion/status', 10)
        self.last_wheel = self.last_imu = self.last_candidate = None
        self.last_imu_stamp = None
        self.ever_live = False; self.fault_latched = False
        self.counts = dict(wheel=0, imu=0, candidate=0, output=0, imu_rejected=0)
        self.rotation = None; self.rotation_updated = 0
        self.raw_imu_count = 0; self.last_raw_imu_receipt = None; self.max_raw_imu_gap = 0.0
        self.publish_max_s = {}
        self.subs = [
            self.create_subscription(Imu, '/livox/imu_192_168_1_116', self.imu,
                                     qos_profile_sensor_data),
            self.create_subscription(Odometry, self.cfg['wheel_topic'], self.wheel, 20),
            self.create_subscription(Odometry, '/fusion/odom_candidate', self.candidate, 20)]
        self.timer = self.create_timer(.5, self.status)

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

    def healthy(self):
        now = time.monotonic()
        return (not self.fault_latched and self.last_wheel is not None
                and self.last_imu is not None and now-self.last_wheel < .5
                and now-self.last_imu < .25)

    def candidate(self, msg):
        self.last_candidate = time.monotonic(); self.counts['candidate'] += 1
        if not self.healthy() or not self.stamp_valid(msg.header.stamp):
            return
        self.timed_call('odom', self.odom_pub.publish, msg); self.ever_live = True; self.counts['output'] += 1
        if self.broadcaster:
            t = TransformStamped(); t.header = msg.header; t.child_frame_id = msg.child_frame_id
            p = msg.pose.pose.position
            t.transform.translation.x = p.x; t.transform.translation.y = p.y
            t.transform.translation.z = p.z; t.transform.rotation = msg.pose.pose.orientation
            self.timed_call('tf', self.broadcaster.sendTransform, t)

    def status(self):
        now = time.monotonic()
        if self.ever_live and any(t is None or now-t > 2 for t in [self.last_wheel, self.last_imu]):
            if not self.fault_latched:
                ages = {'wheel_age_s': None if self.last_wheel is None else now-self.last_wheel,
                        'imu_age_s': None if self.last_imu is None else now-self.last_imu}
                self.get_logger().error('Odometry fault latched: input gap over 2s; '+json.dumps(ages))
            self.fault_latched = True
        report = dict(self.counts, healthy=self.healthy(), restart_required=self.fault_latched,
            wheel_age_s=None if self.last_wheel is None else now-self.last_wheel,
            imu_age_s=None if self.last_imu is None else now-self.last_imu,
            publish_max_s=dict(self.publish_max_s),
            raw_imu_count=self.raw_imu_count, max_raw_imu_gap_s=self.max_raw_imu_gap,
            raw_imu_age_s=None if self.last_raw_imu_receipt is None else now-self.last_raw_imu_receipt,
            output_topic=self.cfg['output_topic'], publish_tf=self.cfg['publish_tf'])
        self.timed_call('status', self.status_pub.publish, String(data=json.dumps(report)))


def main():
    rclpy.init(); node = FusionIO()
    try:
        while rclpy.ok():
            rclpy.spin_once(node, timeout_sec=.01)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node(); rclpy.try_shutdown()


if __name__ == '__main__':
    main()
