#!/usr/bin/env python3
"""Read-only runtime audit. No cmd_vel publishers or serial-port access."""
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
from std_msgs.msg import String
from tf2_msgs.msg import TFMessage
from fusion_math import yaw_from_quaternion

parser = argparse.ArgumentParser()
parser.add_argument('--topic', default='/odom')
parser.add_argument('--seconds', type=float, default=15)
parser.add_argument('--output', required=True)
args = parser.parse_args()
root = Path(__file__).resolve().parents[1]
cfg = json.loads((root/'config/settings.json').read_text())
rclpy.init(); node = Node('verify_encoder_imu_fusion')
samples = {}; status = {}; tf_sources = {}; subscriptions = []
def odom_cb(msg, key):
    p = msg.pose.pose.position; v = msg.twist.twist
    samples.setdefault(key, []).append([msg.header.stamp.sec+msg.header.stamp.nanosec/1e9,
        p.x, p.y, yaw_from_quaternion(msg.pose.pose.orientation), v.linear.x, v.angular.z])
def imu_cb(msg, key):
    samples.setdefault(key, []).append([msg.header.stamp.sec+msg.header.stamp.nanosec/1e9,
        msg.angular_velocity.x, msg.angular_velocity.y, msg.angular_velocity.z])
def status_cb(msg):
    status.update(json.loads(msg.data))
def tf_cb(msg):
    for transform in msg.transforms:
        if transform.header.frame_id == 'odom' and transform.child_frame_id == 'base_footprint':
            gid = 'odom_to_base_footprint'
            tf_sources[gid] = tf_sources.get(gid, 0)+1
for topic, key in [(args.topic, 'fused'), (cfg['wheel_topic'], 'wheel')]:
    subscriptions.append(node.create_subscription(Odometry, topic,
        lambda msg, k=key: odom_cb(msg, k), 100))
for topic, key in [('/livox/imu_192_168_1_116', 'raw_imu'), ('/imu/lidar_116', 'corrected_imu')]:
    subscriptions.append(node.create_subscription(Imu, topic,
        lambda msg, k=key: imu_cb(msg, k), qos_profile_sensor_data))
subscriptions += [node.create_subscription(String, '/fusion/status', status_cb, 10),
                  node.create_subscription(TFMessage, '/tf', tf_cb, 100)]
end = time.monotonic()+args.seconds
while time.monotonic() < end:
    rclpy.spin_once(node, timeout_sec=.05)
report = {'topic': args.topic, 'status': status, 'odom_tf_messages': sum(tf_sources.values())}
for key, values in samples.items():
    a = np.array(values); dt = a[-1, 0]-a[0, 0]
    stats = dict(count=len(a), frequency_hz=(len(a)-1)/dt if dt>0 else None,
                 first=a[0].tolist(), last=a[-1].tolist())
    if 'imu' in key:
        stats.update(gyro_mean=a[:, 1:].mean(axis=0).tolist(),
                     gyro_std=a[:, 1:].std(axis=0).tolist())
    else:
        stats.update(displacement_m=float(np.linalg.norm(a[-1, 1:3]-a[0, 1:3])),
                     delta_yaw_deg=float(np.degrees(np.unwrap(a[:, 3])[-1]-a[0, 3])))
    report[key] = stats
report['odom_topic_publishers'] = [{'node': i.node_name, 'namespace': i.node_namespace}
                                  for i in node.get_publishers_info_by_topic(args.topic)]
report['tf_topic_publishers'] = [{'node': i.node_name, 'namespace': i.node_namespace} for i in node.get_publishers_info_by_topic('/tf')]
Path(args.output).write_text(json.dumps(report, indent=2)+'\n')
print(json.dumps(report), flush=True)
node.destroy_node(); rclpy.shutdown()
