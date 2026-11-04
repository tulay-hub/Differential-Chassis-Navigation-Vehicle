#!/usr/bin/env python3
"""Isolated-domain ROS integration test; never run in the robot's domain."""
import copy
import json
import os
import struct
import subprocess
import time
from pathlib import Path

import numpy as np
import rclpy
from diagnostic_msgs.msg import DiagnosticArray
from sensor_msgs.msg import PointCloud2, PointField, LaserScan
from rclpy.qos import qos_profile_sensor_data


def main():
    if os.environ.get('ROS_DOMAIN_ID') != '94' or os.environ.get('H7_SCAN_TEST') != '1':
        raise SystemExit('This fixture requires ROS_DOMAIN_ID=94 and H7_SCAN_TEST=1')
    shadow = os.environ.get('H7_SCAN_SHADOW_TEST') == '1'
    root = Path('/home/norco/algorithm_ws/validation/scan_filter_cpp_20261028')
    data = np.load(root / 'reference.npz')
    points, offsets = data['points'], data['offsets']
    count = len(offsets)-1
    with (root / 'ros_fixture.bin').open('wb') as f:
        f.write(struct.pack('<I', count))
        for lo, hi in zip(offsets[:-1], offsets[1:]):
            frame = points[lo:hi, :3].astype('<f4')
            f.write(struct.pack('<I', len(frame))); f.write(frame.tobytes())
    subprocess.run(['/home/norco/h7_mapping_ws/build/h7_lidar_fusion_cpp/scan_filter_regression',
                    str(root / 'ros_fixture.bin'), str(root / 'ros_expected.bin')], check=True)
    with (root / 'ros_expected.bin').open('rb') as f:
        n, bins = struct.unpack('<II', f.read(8))
        amin, fmin, increment = struct.unpack('<fff', f.read(12))
        expected = np.frombuffer(f.read(), dtype='<f4').reshape(n, 2, bins)
    rclpy.init(); node = rclpy.create_node('h7_scan_filter_fixture')
    topics = ['/scan_unfiltered', '/scan_filtered'] + ([] if shadow else ['/scan_merged'])
    received = {topic: {} for topic in topics}
    diagnostics = []

    def scan(topic, msg):
        key = msg.header.stamp.sec*1_000_000_000+msg.header.stamp.nanosec
        received[topic][key] = msg

    subs = [node.create_subscription(LaserScan, topic, lambda m, t=topic: scan(t, m),
            qos_profile_sensor_data) for topic in received]
    diag = node.create_subscription(DiagnosticArray, '/h7_mapping/scan_diagnostics', diagnostics.append, 10)
    pub = node.create_publisher(PointCloud2, '/points_merged', qos_profile_sensor_data)

    def spin(seconds):
        end = time.monotonic()+seconds
        while time.monotonic() < end:
            rclpy.spin_once(node, timeout_sec=.005)

    spin(3)
    stamps = []
    for i, (lo, hi) in enumerate(zip(offsets[:-1], offsets[1:])):
        frame = points[lo:hi, :3].astype('>f4' if i % 7 == 0 else '<f4')
        msg = PointCloud2(); msg.header.frame_id = 'base_footprint'
        stamp = node.get_clock().now().nanoseconds
        msg.header.stamp.sec = stamp//1_000_000_000; msg.header.stamp.nanosec = stamp % 1_000_000_000
        msg.is_bigendian = i % 7 == 0; msg.is_dense = True; msg.point_step = 12
        msg.fields = [PointField(name=name, offset=j*4, datatype=7, count=1)
                      for j, name in enumerate(['x', 'y', 'z'])]
        if i % 3 == 0 and len(frame) % 2 == 0:
            # Exercise organized clouds with padding between rows.
            msg.height = 2; msg.width = len(frame)//2; msg.row_step = msg.width*12+16
            msg.data = frame[:msg.width].tobytes()+bytes(16)+frame[msg.width:].tobytes()+bytes(16)
        else:
            msg.height = 1; msg.width = len(frame); msg.row_step = len(frame)*12; msg.data = frame.tobytes()
        stamps.append(stamp); pub.publish(msg); spin(.05)
    spin(1)
    errors = []
    for i, stamp in enumerate(stamps):
        for topic in topics:
            kind = 0 if topic == '/scan_unfiltered' else 1
            message = received[topic].get(stamp)
            if message is None:
                errors.append(f'Missing {topic} frame {i}'); continue
            actual = np.asarray(message.ranges, dtype=np.float32)
            if actual.shape != (bins,) or not np.allclose(actual, expected[i, kind], atol=2e-6, rtol=0, equal_nan=True):
                errors.append(f'Incorrect {topic} projection frame {i}')
            if abs(message.angle_min-(amin if kind == 0 else fmin)) > 1e-7:
                errors.append(f'Incorrect {topic} angular origin')
            if message.header.frame_id != 'base_footprint' or message.time_increment != 0:
                errors.append('Changed frame or introduced rolling scan timing')
    if shadow and node.get_publishers_info_by_topic('/scan_merged'):
        errors.append('Shadow mode unexpectedly created a compatibility publisher')
    before = {t: len(v) for t, v in received.items()}
    bad = copy.deepcopy(msg); bad.header.frame_id = 'uncompensated_lidar_frame'
    t = node.get_clock().now().nanoseconds; bad.header.stamp.sec=t//1_000_000_000; bad.header.stamp.nanosec=t % 1_000_000_000
    pub.publish(bad); spin(.06)
    bad = copy.deepcopy(msg); bad.fields[0].datatype = 8
    t = node.get_clock().now().nanoseconds; bad.header.stamp.sec=t//1_000_000_000; bad.header.stamp.nanosec=t % 1_000_000_000
    pub.publish(bad); spin(.06)
    pub.publish(msg); spin(.06)  # Duplicate acquisition time.
    bad = copy.deepcopy(msg); bad.data = bytes(1)
    t = node.get_clock().now().nanoseconds; bad.header.stamp.sec=t//1_000_000_000; bad.header.stamp.nanosec=t % 1_000_000_000
    pub.publish(bad); spin(.06)
    bad = copy.deepcopy(msg)
    t = node.get_clock().now().nanoseconds+2_000_000_000; bad.header.stamp.sec=t//1_000_000_000; bad.header.stamp.nanosec=t % 1_000_000_000
    pub.publish(bad); spin(.06)
    if before != {t: len(v) for t, v in received.items()}:
        errors.append('Rejected input produced a scan or repeated an old scan')
    # Future/invalid data must not advance the last valid timestamp.
    t = node.get_clock().now().nanoseconds; msg.header.stamp.sec=t//1_000_000_000; msg.header.stamp.nanosec=t % 1_000_000_000
    pub.publish(msg); spin(.15)
    if t not in received['/scan_filtered']: errors.append('Valid input did not recover after malformed data')
    report = {'passed': not errors, 'input_frames': count, 'domain': 94, 'shadow': shadow,
              'valid_output_counts_before_bad_inputs': before, 'errors': errors,
              'checks': ['identical_to_cpp_core', 'timestamps_and_frame', 'compatibility_alias',
                         'organized_padding', 'big_endian', 'wrong_frame', 'wrong_field_type',
                         'duplicate_timestamp', 'truncated_data', 'future_timestamp', 'recovery']}
    (root / ('ros_shadow_regression.json' if shadow else 'ros_regression.json')).write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2)); node.destroy_node(); rclpy.shutdown()
    raise SystemExit(0 if report['passed'] else 1)


if __name__ == '__main__':
    main()
