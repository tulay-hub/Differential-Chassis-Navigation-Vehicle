"""Measure real serialized clouds and compare every matched frame byte-for-byte."""
import argparse
import collections
import hashlib
import json
import statistics
import struct
import sys
import time

sys.path.insert(0, '/home/norco/car_controller')
from car_base.lidar_frames import pointcloud_frame_id
import rclpy
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import PointCloud2

parser = argparse.ArgumentParser()
parser.add_argument('--seconds', type=float, default=20)
parser.add_argument('--candidate', action='store_true')
args = parser.parse_args()
if not 2 <= args.seconds <= 60:
    parser.error('seconds must be between 2 and 60')
rclpy.init(args=[])
node = rclpy.create_node('tulay_lidar_payload_verifier')
refs = []
expected, pending = {}, {}
rows = {}
comparisons = collections.Counter()


def receive(data, topic, suffix, frame, raw):
    now = time.monotonic()
    row = rows.setdefault(topic, {'times': [], 'stamps': [], 'frames': collections.Counter(),
                                  'age_s': [], 'bytes': [], 'duplicates': 0, 'backward': 0})
    sec, nano = struct.unpack_from('<iI', data, 4)
    stamp = sec + nano * 1e-9
    if row['stamps']:
        row['duplicates'] += int(stamp == row['stamps'][-1])
        row['backward'] += int(stamp < row['stamps'][-1])
    row['times'].append(now)
    row['stamps'].append(stamp)
    row['age_s'].append(node.get_clock().now().nanoseconds/1e9 - stamp)
    row['bytes'].append(len(data))
    size = struct.unpack_from('<I', data, 12)[0]
    row['frames'][bytes(data[16:16+size-1]).decode()] += 1
    key = suffix, bytes(data[4:12])
    digest = hashlib.sha256(pointcloud_frame_id(data, frame) if raw else data).hexdigest()
    own, other = (expected, pending) if raw else (pending, expected)
    if key in other:
        comparisons[suffix+'_matched'] += 1
        comparisons[suffix+'_mismatched'] += int(other.pop(key) != digest)
    else:
        own[key] = digest
        if len(own) > 512:
            own.pop(next(iter(own)))


for suffix, frame in (('116', 'lidar_front_left_scan'), ('197', 'lidar_rear_right_scan')):
    source = '/livox/lidar_192_168_1_' + suffix
    output = ('/diagnostics/candidate_' if args.candidate else '/livox/points_') + suffix
    for topic, raw in ((source, True), (output, False)):
        refs.append(node.create_subscription(PointCloud2, topic,
            lambda data, topic=topic, suffix=suffix, frame=frame, raw=raw:
                receive(data, topic, suffix, frame, raw), qos_profile_sensor_data, raw=True))
started = time.monotonic()
while time.monotonic()-started < args.seconds:
    rclpy.spin_once(node, timeout_sec=.05)
result = {'duration_s': time.monotonic()-started, 'topics': {}, 'comparison': dict(comparisons)}
for topic, row in rows.items():
    ts = row.pop('times')
    row.pop('stamps')
    ages = row.pop('age_s')
    sizes = row.pop('bytes')
    row.update(count=len(ts), hz=(len(ts)-1)/(ts[-1]-ts[0]) if len(ts)>1 else 0,
               max_gap_s=max([b-a for a,b in zip(ts,ts[1:])] or [0]),
               median_age_s=statistics.median(ages), max_age_s=max(ages),
               bytes_min=min(sizes), bytes_max=max(sizes))
    result['topics'][topic] = row
result['passed'] = len(rows)==4 and all(comparisons[s+'_matched'] >= 10 and
    comparisons[s+'_mismatched']==0 for s in ('116','197'))
print(json.dumps(result,indent=2))
node.destroy_node()
rclpy.shutdown()
raise SystemExit(0 if result['passed'] else 1)
