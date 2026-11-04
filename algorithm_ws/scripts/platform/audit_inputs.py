#!/usr/bin/env python3
"""Read-only live input audit: freshness, publishers, frame coverage and SDK path."""
import argparse
import json
from pathlib import Path
import subprocess
import time
import numpy as np
import rclpy
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import PointCloud2, LaserScan
from nav_msgs.msg import Odometry
from geometry_msgs.msg import Twist
from diagnostic_msgs.msg import DiagnosticArray

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--seconds', type=float, default=15)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    rclpy.init(args=[])
    node = rclpy.create_node('h7_exclusive_input_audit')
    records = {}
    latest = {}
    nonzero = []
    def receive(topic, msg):
        now = time.monotonic()
        stamp = msg.header.stamp.sec*10**9+msg.header.stamp.nanosec
        r = records.setdefault(topic, {'count': 0, 'first': now, 'last': now,
                                       'max_receive_gap_s': 0., 'nonincreasing_stamps': 0})
        if r['count']:
            r['max_receive_gap_s'] = max(r['max_receive_gap_s'], now-r['last'])
            r['nonincreasing_stamps'] += stamp <= r['stamp']
        r.update(count=r['count']+1, last=now, stamp=stamp)
        latest[topic] = msg
    topics = {'/livox/lidar_192_168_1_116': PointCloud2, '/livox/lidar_192_168_1_197': PointCloud2,
              '/points_merged': PointCloud2, '/scan_merged': LaserScan, '/odom': Odometry}
    subscriptions = [node.create_subscription(kind, topic, lambda m, t=topic: receive(t, m), qos_profile_sensor_data)
                     for topic, kind in topics.items()]
    diagnostics = []
    subscriptions.append(node.create_subscription(DiagnosticArray, '/h7_mapping/diagnostics', diagnostics.append, 10))
    subscriptions.append(node.create_subscription(Twist, '/cmd_vel', lambda m: nonzero.append((m.linear.x, m.angular.z))
                         if abs(m.linear.x)+abs(m.angular.z)>1e-6 else None, 10))
    until = time.monotonic()+args.seconds
    while time.monotonic()<until:
        rclpy.spin_once(node, timeout_sec=.03)
    now = node.get_clock().now().nanoseconds
    for topic, r in records.items():
        span = r['last']-r['first']
        r['hz'] = (r['count']-1)/span if span else 0
        r['last_age_s'] = (now-r['stamp'])/1e9
        r['publishers'] = [p.node_name for p in node.get_publishers_info_by_topic(topic)]
    merged = latest.get('/points_merged')
    ids = []
    if merged:
        field = next(f for f in merged.fields if f.name == 'sensor_id')
        data = np.ndarray((merged.width*merged.height,), dtype='<u2', buffer=merged.data,
                          offset=field.offset, strides=(merged.point_step,))
        ids = sorted(int(v) for v in np.unique(data))
    scan = latest.get('/scan_merged')
    finite = int(np.isfinite(scan.ranges).sum()) if scan else 0
    states = {}
    sdk = []
    for name in ['lidar','odometry','fusion','scan']:
        unit = 'h7-platform-'+name+'.service'
        values = subprocess.check_output(['systemctl','show',unit,'--property=ActiveState,MainPID'], text=True)
        states[unit] = dict(v.split('=',1) for v in values.splitlines())
        pid = states[unit]['MainPID']
        if pid != '0':
            states[unit]['command'] = Path('/proc',pid,'cmdline').read_bytes().replace(b'\0',b' ').decode()
            if name == 'lidar':
                sdk = sorted({line.split()[-1] for line in Path('/proc',pid,'maps').read_text().splitlines()
                              if 'liblivox_lidar_sdk_shared' in line})
    fusion_states = [s for d in diagnostics for s in d.status if s.name == 'H7 dual MID-360S fusion']
    fusion_status = fusion_states[-1] if fusion_states else None
    summary = json.loads(next((v.value for v in fusion_status.values if v.key == 'summary'), '{}')) if fusion_status else {}
    # A pending pair may await the next 10 Hz TF while the 20 Hz output is healthy.
    healthy = bool(summary.get('healthy'))
    diagnostic_ok = fusion_status is not None and fusion_status.level in (0, b'\x00')
    diagnostic_detail = {'count': len(fusion_states), 'message': fusion_status.message if fusion_status else 'No fusion diagnostics received',
                         'values': {v.key: v.value for v in fusion_status.values} if fusion_status else {}}
    result = {'topics': records, 'sensor_ids': ids, 'finite_scan_rays': finite,
              'fusion_healthy': healthy, 'fusion_diagnostic_ok': diagnostic_ok, 'fusion_diagnostic': diagnostic_detail, 'nonzero_commands': len(nonzero), 'services': states,
              'sdk_paths': sdk,
              'legacy_labeled_publishers': {t: [p.node_name for p in node.get_publishers_info_by_topic(t)]
                                           for t in ['/livox/points_116','/livox/points_197']}}
    result['passed'] = (all(t in records and records[t]['count']>10 and len(records[t]['publishers']) == 1
                          and records[t]['nonincreasing_stamps'] == 0 and records[t]['last_age_s'] < .7 for t in topics)
                        and ids == [116,197] and finite > 0 and healthy and not nonzero
                        and all(s['ActiveState']=='active' for s in states.values())
                        and bool(sdk) and all('/algorithm_ws/vendor_install/' in p for p in sdk)
                        and not any(result['legacy_labeled_publishers'].values()))
    args.output.write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2), flush=True)
    node.destroy_node()
    rclpy.shutdown()
    if not result['passed']: raise SystemExit(1)

if __name__ == '__main__': main()

