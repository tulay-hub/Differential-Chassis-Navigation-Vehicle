#!/usr/bin/env python3
"""Read-only pointcloud rate, per-frame density, scan density and TF audit."""
import argparse
import json
import time
from collections import defaultdict
from pathlib import Path
import numpy as np
import rclpy
from sensor_msgs.msg import LaserScan, PointCloud2
from nav_msgs.msg import Odometry
from diagnostic_msgs.msg import DiagnosticArray
from rclpy.qos import qos_profile_sensor_data
from tf2_ros import Buffer, TransformListener


def main():
    p = argparse.ArgumentParser(); p.add_argument('--output', required=True, type=Path)
    p.add_argument('--seconds', type=float, default=15)
    a = p.parse_args(); rclpy.init(); node = rclpy.create_node('h7_lidar_rate_audit')
    buf = Buffer(); listener = TransformListener(buf, node)
    samples = defaultdict(list); diagnostics = []
    topics = [('/livox/lidar_192_168_1_116', PointCloud2),
              ('/livox/lidar_192_168_1_197', PointCloud2),
              ('/points_merged', PointCloud2), ('/scan_merged', LaserScan),
              ('/odom', Odometry), ('/wheel/odom', Odometry)]

    def receive(topic, msg):
        row = {'receipt': time.monotonic(), 'stamp': msg.header.stamp.sec + msg.header.stamp.nanosec / 1e9}
        row['age_at_receipt_s'] = node.get_clock().now().nanoseconds / 1e9 - row['stamp']
        if isinstance(msg, PointCloud2):
            row['points'] = msg.width * msg.height
            fields = [f for f in msg.fields if f.name == 'timestamp' and f.datatype == 8]
            if fields and msg.height == 1 and msg.width:
                dtype = np.dtype({'names':['stamp'], 'formats':['<f8'], 'offsets':[fields[0].offset], 'itemsize':msg.point_step})
                point_times = np.frombuffer(msg.data, dtype=dtype, count=msg.width)['stamp']
                row['point_span_ms'] = float((point_times.max()-point_times.min()) / 1e6)
        if isinstance(msg, LaserScan):
            row.update(finite_bins=int(np.sum(np.isfinite(msg.ranges))), bins=len(msg.ranges), scan_time=msg.scan_time)
        if isinstance(msg, Odometry): row.update(vx=msg.twist.twist.linear.x, wz=msg.twist.twist.angular.z)
        samples[topic].append(row)

    subs = [node.create_subscription(kind, topic, lambda m, t=topic: receive(t, m), qos_profile_sensor_data)
            for topic, kind in topics]
    sub_diag = node.create_subscription(DiagnosticArray, '/h7_mapping/diagnostics', diagnostics.append, 10)
    end = time.monotonic() + a.seconds
    while time.monotonic() < end: rclpy.spin_once(node, timeout_sec=.02)
    result = {'sample_seconds': a.seconds, 'topics': {}, 'tf': {}, 'fusion': {}}
    for topic, kind in topics:
        rows = samples[topic]; summary = {'count': len(rows)}
        if len(rows) > 1:
            arrival = np.diff([r['receipt'] for r in rows]); stamps = np.diff([r['stamp'] for r in rows])
            summary.update(hz=(len(rows)-1)/(rows[-1]['receipt']-rows[0]['receipt']),
                max_arrival_gap_s=float(max(arrival)), stamp_interval_median_ms=float(np.median(stamps)*1000),
                last_age_s=node.get_clock().now().nanoseconds/1e9-rows[-1]['stamp'],
                non_increasing_stamps=int(np.sum(stamps<=0)),
                age_at_receipt_p50_s=float(np.median([r['age_at_receipt_s'] for r in rows])),
                age_at_receipt_p95_s=float(np.percentile([r['age_at_receipt_s'] for r in rows],95)),
                publisher_count=len(node.get_publishers_info_by_topic(topic)))
            for key in ['points', 'finite_bins', 'scan_time', 'point_span_ms']:
                if key in rows[-1]: summary[key+'_median'] = float(np.median([r[key] for r in rows]))
            if 'finite_bins' in rows[-1]:
                summary.update(empty_scans=sum(r['finite_bins']==0 for r in rows),
                    finite_bins_min=min(r['finite_bins'] for r in rows),
                    finite_bins_p05=float(np.percentile([r['finite_bins'] for r in rows],5)))
            if 'vx' in rows[-1]: summary.update(max_abs_vx=max(abs(r['vx']) for r in rows), max_abs_wz=max(abs(r['wz']) for r in rows))
        result['topics'][topic] = summary
    for target, source in [('odom','base_footprint'),('base_footprint','lidar_front_left_scan'),('base_footprint','lidar_rear_right_scan')]:
        try:
            tf = buf.lookup_transform(target, source, rclpy.time.Time())
            result['tf'][target+' -> '+source] = 'available'
        except Exception as exc: result['tf'][target+' -> '+source] = str(exc)
    first_fusion = None
    for array in diagnostics:
        for status in array.status:
            if 'fusion' in status.name.lower():
                result['fusion'] = {item.key: item.value for item in status.values}
                if 'summary' in result['fusion']:
                    result['fusion'] = json.loads(result['fusion']['summary'])
                    if first_fusion is None: first_fusion = result['fusion']
    if first_fusion:
        result['fusion_counter_deltas'] = {key: result['fusion'][key]-first_fusion[key] for key in
            ['received_116','received_197','published','queue_dropped','rate_dropped','superseded_pairs','sync_dropped','tf_dropped','data_dropped']}
    a.output.parent.mkdir(parents=True, exist_ok=True); a.output.write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2)); node.destroy_node(); rclpy.shutdown()


if __name__ == '__main__': main()
