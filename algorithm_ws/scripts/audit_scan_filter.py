#!/usr/bin/env python3
"""Read-only, paired-stamp scan filtering and TF audit."""
import argparse
import json
import time
from pathlib import Path

import numpy as np
import rclpy
from diagnostic_msgs.msg import DiagnosticArray
from nav_msgs.msg import Odometry
from sensor_msgs.msg import LaserScan
from rclpy.qos import qos_profile_sensor_data
from tf2_ros import Buffer, TransformListener


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--seconds', type=float, default=30)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--compatibility', action='store_true')
    args = parser.parse_args()
    rclpy.init(); node = rclpy.create_node('h7_scan_filter_live_audit')
    buffer = Buffer(); listener = TransformListener(buffer, node)
    topics = ['/scan_unfiltered', '/scan_filtered', '/scan_merged']
    rows = {t: {} for t in topics}; metadata = {}; diag = []; odom = []
    start = time.monotonic()+3; end = start+args.seconds

    def scan(topic, msg):
        if time.monotonic() < start: return
        stamp = msg.header.stamp.sec*1_000_000_000+msg.header.stamp.nanosec
        ranges = np.asarray(msg.ranges, dtype=np.float32)
        rows[topic][stamp] = (time.monotonic(), ranges)
        metadata[topic] = {'frame': msg.header.frame_id, 'angle_min': msg.angle_min,
                           'angle_increment': msg.angle_increment, 'scan_time': msg.scan_time}

    def diagnostics(msg):
        if time.monotonic() < start: return
        for status in msg.status:
            if status.name == 'H7 C++ scan filtering':
                diag.append(json.loads(next(x.value for x in status.values if x.key == 'summary')))

    def wheel(msg):
        if time.monotonic() >= start:
            odom.append([abs(msg.twist.twist.linear.x), abs(msg.twist.twist.angular.z)])

    subs = [node.create_subscription(LaserScan, t, lambda m, t=t: scan(t, m), qos_profile_sensor_data) for t in topics]
    sd = node.create_subscription(DiagnosticArray, '/h7_mapping/scan_diagnostics', diagnostics, 10)
    so = node.create_subscription(Odometry, '/odom', wheel, qos_profile_sensor_data)
    while time.monotonic() < end: rclpy.spin_once(node, timeout_sec=.01)
    report = {'seconds': args.seconds, 'compatibility': args.compatibility, 'topics': {}, 'tf': {}, 'errors': []}
    for topic in topics:
        received = rows[topic]; stamps = list(received); values = list(received.values())
        if len(values)<10:
            report['errors'].append('Missing '+topic); continue
        matrix = np.stack([r[1] for r in values]); valid = np.isfinite(matrix); counts = valid.sum(axis=1)
        support = np.zeros(matrix.shape, dtype=np.uint8)
        for shift in [-2, -1, 1, 2]:
            other = np.roll(matrix, shift, axis=1)
            with np.errstate(invalid='ignore'):
                distance2 = matrix*matrix+other*other-2*matrix*other*np.cos(abs(shift)*metadata[topic]['angle_increment'])
            support += valid & np.isfinite(other) & (distance2 <= .1**2)
        hz = (len(values)-1)/(values[-1][0]-values[0][0])
        report['topics'][topic] = {'count': len(values), 'hz': hz,
            'max_arrival_gap_s': float(np.diff([v[0] for v in values]).max()),
            'finite_bins_median': float(np.median(counts)), 'finite_bins_min': int(counts.min()),
            'empty_scans': int((counts == 0).sum()), 'non_increasing_stamps': int((np.diff(stamps) <= 0).sum()),
            'isolated_2bin_10cm_median': float(np.median((valid & (support == 0)).sum(axis=1))),
            'publisher_count': len(node.get_publishers_info_by_topic(topic)), **metadata[topic]}
        if hz < 18 or (counts == 0).any() or (np.diff(stamps) <= 0).any():
            report['errors'].append('Rate/empty/timestamp check failed: '+topic)
        if report['topics'][topic]['publisher_count'] != 1:
            report['errors'].append('Expected exactly one publisher: '+topic)
    baseline = '/scan_filtered' if args.compatibility else '/scan_unfiltered'
    common = sorted(set(rows['/scan_merged']) & set(rows[baseline]))
    exact = sum(np.allclose(rows['/scan_merged'][s][1], rows[baseline][s][1], atol=2e-6, rtol=0, equal_nan=True) for s in common)
    report['compatibility_check'] = {'compared_to': baseline, 'paired_frames': len(common), 'matching_frames': int(exact)}
    if len(common)<20 or exact != len(common): report['errors'].append('Baseline/compatibility output mismatch')
    common = sorted(set(rows['/scan_unfiltered']) & set(rows['/scan_filtered']))
    if common:
        raw = np.stack([rows['/scan_unfiltered'][s][1] for s in common])
        filtered = np.stack([rows['/scan_filtered'][s][1] for s in common])
        retention = float(np.isfinite(filtered).sum()/max(1, np.isfinite(raw).sum()))
        report['paired_frames'] = len(common); report['finite_bin_retention'] = retention
        if retention < .75: report['errors'].append('Excessive removal of measured angles')
        args.output.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(args.output.with_suffix('.npz'), raw=raw, filtered=filtered,
            raw_angle_min=metadata['/scan_unfiltered']['angle_min'],
            filtered_angle_min=metadata['/scan_filtered']['angle_min'],
            angle_increment=metadata['/scan_filtered']['angle_increment'])
    for target, source in [('odom', 'base_footprint'), ('map', 'odom'),
                           ('base_footprint', 'lidar_front_left_scan'), ('base_footprint', 'lidar_rear_right_scan')]:
        try:
            transform = buffer.lookup_transform(target, source, rclpy.time.Time())
            report['tf'][target+' -> '+source] = 'available'
        except Exception as exc:
            report['tf'][target+' -> '+source] = str(exc)
            if target != 'map': report['errors'].append('Missing TF '+target+' -> '+source)
    report['odom_max_abs'] = np.max(odom, axis=0).tolist() if odom else None
    if diag:
        report['filter_diagnostics'] = diag[-1]
        report['counter_deltas'] = {k: diag[-1][k]-diag[0][k] for k in ['received', 'published', 'rejected', 'empty_scans']}
        if diag[-1]['processing_p95_ms']>25 or not diag[-1]['healthy'] or report['counter_deltas']['rejected']:
            report['errors'].append('Filter health/performance check failed')
    else: report['errors'].append('Missing filter diagnostics')
    report['passed'] = not report['errors']
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2)); print(json.dumps(report, indent=2))
    node.destroy_node(); rclpy.shutdown(); raise SystemExit(0 if report['passed'] else 1)


if __name__ == '__main__':
    main()
