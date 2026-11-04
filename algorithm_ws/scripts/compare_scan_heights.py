#!/usr/bin/env python3
"""Compare height slices of the same live clouds without publishing ROS data."""
import argparse
import json
import time
from pathlib import Path

import numpy as np
import rclpy
from nav_msgs.msg import Odometry
from sensor_msgs.msg import LaserScan, PointCloud2
from rclpy.qos import qos_profile_sensor_data


def stamp_ns(msg):
    return msg.header.stamp.sec * 1_000_000_000 + msg.header.stamp.nanosec


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--seconds', type=float, default=30)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--scan-topic', default='/scan_unfiltered',
                        help='Use the unfiltered angular grid for height-only comparisons')
    args = parser.parse_args()
    rclpy.init()
    node = rclpy.create_node('h7_height_comparison_readonly')
    bands = [(0.25, 0.30), (0.28, 0.33)]
    labels = [f'{lo:.2f}-{hi:.2f}' for lo, hi in bands]
    parameters = None
    clouds, scans, odom = [], {}, []
    unexpected_frames = set()
    start = time.monotonic() + 3.0
    end = start + args.seconds

    def on_scan(msg):
        nonlocal parameters
        parameters = {
            'angle_min': msg.angle_min, 'angle_max': msg.angle_max,
            'angle_increment': msg.angle_increment, 'range_min': msg.range_min,
            'range_max': msg.range_max, 'bins': len(msg.ranges),
            'scan_time': msg.scan_time, 'frame': msg.header.frame_id,
        }
        if time.monotonic() >= start:
            scans[stamp_ns(msg)] = (time.monotonic(), np.asarray(msg.ranges, dtype=np.float32))

    def on_cloud(msg):
        if time.monotonic() < start or parameters is None:
            return
        if msg.header.frame_id != 'base_footprint':
            unexpected_frames.add(msg.header.frame_id)
            return
        fields = {f.name: f for f in msg.fields}
        if any(name not in fields or fields[name].datatype != 7 for name in ('x', 'y', 'z')):
            raise RuntimeError('Expected FLOAT32 xyz in PointCloud2')
        endian = '>' if msg.is_bigendian else '<'
        dtype = np.dtype({
            'names': ['x', 'y', 'z'], 'formats': [endian+'f4'] * 3,
            'offsets': [fields[name].offset for name in ('x', 'y', 'z')],
            'itemsize': msg.point_step,
        })
        pts = np.ndarray((msg.height, msg.width), dtype=dtype, buffer=msg.data,
                         strides=(msg.row_step, msg.point_step))
        x, y, z = [pts[name].reshape(-1).astype(np.float64) for name in ('x', 'y', 'z')]
        distance = np.hypot(x, y)
        angle = np.arctan2(y, x)
        good = (np.isfinite(x) & np.isfinite(y) & np.isfinite(z)
                & (distance >= parameters['range_min']) & (distance <= parameters['range_max'])
                & (angle >= parameters['angle_min']) & (angle <= parameters['angle_max']))
        index = np.floor((angle[good] - parameters['angle_min']) / parameters['angle_increment']).astype(int)
        distance, z = distance[good], z[good]
        valid_index = (index >= 0) & (index < parameters['bins'])
        index, distance, z = index[valid_index], distance[valid_index], z[valid_index]
        projections, point_counts = [], []
        for lo, hi in bands:
            selected = (z >= lo) & (z <= hi)
            ranges = np.full(parameters['bins'], np.inf, dtype=np.float32)
            np.minimum.at(ranges, index[selected], distance[selected].astype(np.float32))
            projections.append(ranges)
            point_counts.append(int(selected.sum()))
        clouds.append((stamp_ns(msg), time.monotonic(), projections, point_counts))

    def on_odom(msg):
        if time.monotonic() >= start:
            odom.append((abs(msg.twist.twist.linear.x), abs(msg.twist.twist.angular.z)))

    subscriptions = [
        node.create_subscription(PointCloud2, '/points_merged', on_cloud, qos_profile_sensor_data),
        node.create_subscription(LaserScan, args.scan_topic, on_scan, qos_profile_sensor_data),
        node.create_subscription(Odometry, '/odom', on_odom, qos_profile_sensor_data),
    ]
    while time.monotonic() < end:
        rclpy.spin_once(node, timeout_sec=.02)
    if not clouds:
        raise RuntimeError(f'No eligible clouds received; frames={sorted(unexpected_frames)}')
    matrices = [np.stack([row[2][i] for row in clouds]) for i in range(len(bands))]
    report = {'read_only': True, 'seconds': args.seconds, 'reference_scan_topic': args.scan_topic,
              'same_cloud_frames': len(clouds),
              'parameters': parameters, 'unexpected_cloud_frames': sorted(unexpected_frames), 'bands': {}}
    for i, label in enumerate(labels):
        ranges = matrices[i]
        counts = np.isfinite(ranges).sum(axis=1)
        with np.errstate(invalid='ignore'):
            change = np.abs(np.diff(ranges, axis=0))
        change = change[np.isfinite(change)]
        report['bands'][label] = {
            'empty_frames': int((counts == 0).sum()), 'finite_bins_min': int(counts.min()),
            'finite_bins_p05': float(np.percentile(counts, 5)), 'finite_bins_median': float(np.median(counts)),
            'points_median': float(np.median([row[3][i] for row in clouds])),
            'adjacent_range_change_p50_m': float(np.median(change)) if len(change) else None,
            'adjacent_range_change_p95_m': float(np.percentile(change, 95)) if len(change) else None,
        }
    actual = list(scans.values())
    if len(actual) > 1:
        times = [row[0] for row in actual]
        counts = np.array([np.isfinite(row[1]).sum() for row in actual])
        report['actual_scan'] = {
            'count': len(actual), 'hz': (len(actual)-1)/(times[-1]-times[0]),
            'max_arrival_gap_s': float(np.diff(times).max()),
            'empty_frames': int((counts == 0).sum()), 'finite_bins_min': int(counts.min()),
            'finite_bins_p05': float(np.percentile(counts, 5)), 'finite_bins_median': float(np.median(counts)),
        }
    matched = [(row, scans[row[0]][1]) for row in clouds if row[0] in scans]
    report['projection_checks'] = {'matched_stamps': len(matched)}
    for i, label in enumerate(labels):
        mismatch, errors = [], []
        for row, real in matched:
            expected = row[2][i]
            same = np.isfinite(real) & np.isfinite(expected)
            mismatch.append(int((np.isfinite(real) != np.isfinite(expected)).sum()))
            errors.extend(np.abs(real[same] - expected[same]).tolist())
        report['projection_checks'][label] = {
            'finite_mask_mismatches_total': sum(mismatch),
            'max_shared_distance_error_m': max(errors) if errors else None,
        }
    report['odom'] = {'samples': len(odom),
                      'max_abs_vx': max((r[0] for r in odom), default=None),
                      'max_abs_wz': max((r[1] for r in odom), default=None)}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2))
    np.savez_compressed(args.output.with_suffix('.npz'),
                        ranges=np.stack(matrices), labels=np.asarray(labels),
                        stamps_ns=np.asarray([row[0] for row in clouds], dtype=np.int64),
                        angle_min=parameters['angle_min'], angle_increment=parameters['angle_increment'])
    print(json.dumps(report, indent=2))
    node.destroy_node()
    rclpy.shutdown()


if __name__ == '__main__':
    main()
