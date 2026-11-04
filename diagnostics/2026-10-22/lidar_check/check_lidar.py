"""Bounded read-only live LiDAR/IMU/TF observer; never sends motion commands."""
import argparse
import collections
import datetime
import json
import math
import statistics
import struct
import time

import rclpy
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import PointCloud2, Imu
from tf2_ros import Buffer, TransformListener


def summary(values):
    return {"min": min(values), "median": statistics.median(values),
            "p95": sorted(values)[int((len(values)-1)*.95)], "max": max(values)} if values else None


parser = argparse.ArgumentParser()
parser.add_argument("--seconds", type=float, default=20)
parser.add_argument("--points-only", action="store_true")
args = parser.parse_args()
if not 2 <= args.seconds <= 60:
    parser.error("seconds must be between 2 and 60")
rclpy.init(args=[])
node = rclpy.create_node("tulay_lidar_readonly_check")
buffer = Buffer()
listener = TransformListener(buffer, node)
observations = {}
subscriptions = []


def receive(topic, msg):
    now = time.monotonic()
    stamp = msg.header.stamp.sec + msg.header.stamp.nanosec * 1e-9
    row = observations.setdefault(topic, {"receive_times": [], "stamps": [], "ages_s": [],
        "frames": collections.Counter(), "points": [], "samples": [], "duplicates": 0,
        "backward_stamps": 0})
    if row["stamps"]:
        row["duplicates"] += int(stamp == row["stamps"][-1])
        row["backward_stamps"] += int(stamp < row["stamps"][-1])
    row["receive_times"].append(now)
    row["stamps"].append(stamp)
    row["ages_s"].append(node.get_clock().now().nanoseconds / 1e9 - stamp)
    row["frames"][msg.header.frame_id] += 1
    if isinstance(msg, PointCloud2):
        row["points"].append(msg.width * msg.height)
        row["fields"] = [{"name": f.name, "offset": f.offset, "datatype": f.datatype,
                           "count": f.count} for f in msg.fields]
        # Sample actual XYZ across up to three frames, preserving arbitrary row padding.
        if len(row["samples"]) < 3:
            fields = {f.name: f for f in msg.fields}
            sample = {"stamp": stamp, "buffer_bytes": len(msg.data), "finite_xyz": 0,
                      "nonzero_xyz": 0, "sampled": 0, "ranges_m": []}
            if all(k in fields and fields[k].datatype in (7, 8) for k in ("x", "y", "z")):
                data = memoryview(msg.data)
                total = msg.width * msg.height
                for i in range(0, total, max(1, total // 512)):
                    base = (i // msg.width) * msg.row_step + (i % msg.width) * msg.point_step
                    xyz = [struct.unpack_from((">" if msg.is_bigendian else "<") +
                           ("f" if fields[k].datatype == 7 else "d"), data,
                           base + fields[k].offset)[0] for k in ("x", "y", "z")]
                    sample["sampled"] += 1
                    if all(math.isfinite(v) for v in xyz):
                        sample["finite_xyz"] += 1
                        distance = math.sqrt(sum(v*v for v in xyz))
                        if distance > .001:
                            sample["nonzero_xyz"] += 1
                            sample["ranges_m"].append(distance)
                sample["ranges_m"] = summary(sample["ranges_m"])
            row["samples"].append(sample)
    elif len(row["samples"]) < 12:
        a, g = msg.linear_acceleration, msg.angular_velocity
        av, gv = [a.x, a.y, a.z], [g.x, g.y, g.z]
        row["samples"].append({"acceleration": av, "angular_velocity": gv,
            "acceleration_norm": math.sqrt(sum(x*x for x in av)),
            "finite": all(math.isfinite(x) for x in av + gv),
            "orientation_covariance_first": msg.orientation_covariance[0]})


for suffix in ("116", "197"):
    for topic, kind in (("/livox/lidar_192_168_1_" + suffix, PointCloud2),
                        ("/livox/points_" + suffix, PointCloud2),
                        ("/livox/imu_192_168_1_" + suffix, Imu)):
        if args.points_only and not topic.startswith("/livox/points_"):
            continue
        subscriptions.append(node.create_subscription(kind, topic,
            lambda msg, topic=topic: receive(topic, msg), qos_profile_sensor_data))

started = time.monotonic()
while time.monotonic() - started < args.seconds:
    rclpy.spin_once(node, timeout_sec=.05)
ended = time.monotonic()
result = {"checked_at": datetime.datetime.now().astimezone().isoformat(),
          "duration_s": ended - started, "topics": {}, "tf": {},
          "nodes": sorted(node.get_node_names()), "read_only": True}
for topic, row in observations.items():
    ts = row.pop("receive_times")
    stamps = row.pop("stamps")
    ages = row.pop("ages_s")
    points = row.pop("points")
    row.update(count=len(ts), received_hz=(len(ts)-1)/(ts[-1]-ts[0]) if len(ts)>1 else 0,
               receive_gap_s=summary([b-a for a,b in zip(ts, ts[1:])]),
               stamp_gap_s=summary([b-a for a,b in zip(stamps, stamps[1:])]),
               age_s=summary(ages), last_receive_age_s=ended-ts[-1],
               points=summary(points))
    row["publishers"] = [{"name": x.node_name, "namespace": x.node_namespace,
                           "reliability": str(x.qos_profile.reliability)}
                          for x in node.get_publishers_info_by_topic(topic)]
    result["topics"][topic] = row
for frame in ("lidar_front_left_scan", "lidar_rear_right_scan"):
    try:
        t = buffer.lookup_transform("base_footprint", frame, rclpy.time.Time())
        p, q = t.transform.translation, t.transform.rotation
        result["tf"][frame] = {"ok": True, "xyz_m": [p.x,p.y,p.z],
                               "quaternion_xyzw": [q.x,q.y,q.z,q.w]}
    except Exception as error:
        result["tf"][frame] = {"ok": False, "error": str(error)}
print(json.dumps(result, ensure_ascii=False, indent=2))
node.destroy_node()
rclpy.shutdown()
