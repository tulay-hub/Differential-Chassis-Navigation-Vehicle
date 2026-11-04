"""Compare the existing relay against a new serialized relay, without motion."""
import collections
import json
from pathlib import Path
import statistics
import sys
import time

sys.path.insert(0, "/home/norco/car_controller")
from car_base.lidar_frames import pointcloud_frame_id
import rclpy
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import PointCloud2

rclpy.init(args=[])
node = rclpy.create_node("tulay_lidar_relay_comparison")
rows = collections.defaultdict(list)
timing = []
references = []


def record(topic, data):
    rows[topic].append(time.monotonic())


for suffix, frame in (("116", "lidar_front_left_scan"), ("197", "lidar_rear_right_scan")):
    source = "/livox/lidar_192_168_1_" + suffix
    probe = "/diagnostics/lidar_relay_probe_" + suffix
    pub = node.create_publisher(PointCloud2, probe, qos_profile_sensor_data)
    references.append(pub)

    def relay(data, pub=pub, frame=frame, source=source):
        rows[source].append(time.monotonic())
        start = time.perf_counter()
        pub.publish(pointcloud_frame_id(data, frame))
        timing.append(time.perf_counter() - start)

    references.append(node.create_subscription(PointCloud2, source, relay,
                                                qos_profile_sensor_data, raw=True))
    for topic in ("/livox/points_" + suffix, probe):
        references.append(node.create_subscription(PointCloud2, topic,
            lambda data, topic=topic: record(topic, data), qos_profile_sensor_data, raw=True))

started = time.monotonic()
while time.monotonic() - started < 15:
    rclpy.spin_once(node, timeout_sec=.05)
result = {"topics": {}, "publish_duration_ms": {
    "median": statistics.median(timing)*1000 if timing else None,
    "max": max(timing)*1000 if timing else None}}
for topic, values in rows.items():
    result["topics"][topic] = {"count": len(values),
        "hz": (len(values)-1)/(values[-1]-values[0]) if len(values)>1 else 0,
        "max_gap_s": max([b-a for a,b in zip(values,values[1:])] or [0])}
print(json.dumps(result, indent=2))
node.destroy_node()
rclpy.shutdown()
