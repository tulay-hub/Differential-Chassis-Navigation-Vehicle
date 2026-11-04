#!/usr/bin/env python3
"""Subscribe to the running chassis and LiDAR graph without sending commands."""
import argparse
import json
from pathlib import Path
import sys
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=8)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not 2 <= args.seconds <= 60:
        parser.error("--seconds must be between 2 and 60")

    import rclpy
    from rclpy.qos import QoSProfile, DurabilityPolicy, ReliabilityPolicy, qos_profile_sensor_data
    from nav_msgs.msg import Odometry
    from sensor_msgs.msg import JointState, PointCloud2, Imu
    from std_msgs.msg import String
    from tf2_msgs.msg import TFMessage

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from car_base.ipc import Client

    def base_status():
        try:
            with Client("/tmp/norco_car_base.sock") as client:
                status = client.call("status")
            return {key: status.get(key) for key in (
                "process_id", "state", "enabled", "owner", "physical_target_rpm", "feedback_age_s")}
        except (OSError, ValueError, RuntimeError) as error:
            return {"error": str(error)}

    before = base_status()
    rclpy.init(args=[])
    node = rclpy.create_node("tulay_runtime_observer")
    observations, transforms = {}, {}
    subscriptions = []

    def receive(topic, message):
        entry = observations.setdefault(topic, {"count": 0})
        entry["count"] += 1
        if hasattr(message, "header"):
            entry["frame_id"] = message.header.frame_id
            entry["stamp_sec"] = message.header.stamp.sec + message.header.stamp.nanosec * 1e-9
        if isinstance(message, Odometry):
            entry.update(child_frame_id=message.child_frame_id,
                         x_m=message.pose.pose.position.x, y_m=message.pose.pose.position.y,
                         linear_mps=message.twist.twist.linear.x,
                         angular_radps=message.twist.twist.angular.z)
        elif isinstance(message, JointState):
            entry.update(names=list(message.name), positions=list(message.position))
        elif isinstance(message, PointCloud2):
            entry["points"] = message.width * message.height
        elif isinstance(message, Imu):
            entry["orientation_covariance_first"] = message.orientation_covariance[0]
        elif isinstance(message, TFMessage):
            for transform in message.transforms:
                key = transform.header.frame_id + " -> " + transform.child_frame_id
                transform_entry = transforms.setdefault(key, {"count": 0, "topic": topic})
                transform_entry["count"] += 1
                t, q = transform.transform.translation, transform.transform.rotation
                transform_entry.update(xyz_m=[t.x, t.y, t.z], quaternion_xyzw=[q.x, q.y, q.z, q.w])
        elif isinstance(message, String):
            status = json.loads(message.data)
            entry.update(state=status.get("state"), feedback_age_s=status.get("feedback_age_s"))

    specs = [("/odom", Odometry, 10), ("/joint_states", JointState, 10),
             ("/base_controller/status", String, 10), ("/tf", TFMessage, 10),
             ("/tf_static", TFMessage, QoSProfile(depth=10, durability=DurabilityPolicy.TRANSIENT_LOCAL,
                                                reliability=ReliabilityPolicy.RELIABLE))]
    for suffix in ("192_168_1_116", "192_168_1_197"):
        specs.extend([("/livox/lidar_"+suffix, PointCloud2, qos_profile_sensor_data),
                      ("/livox/imu_"+suffix, Imu, qos_profile_sensor_data)])
    try:
        for topic, message_type, qos in specs:
            subscriptions.append(node.create_subscription(message_type, topic,
                                 lambda message, topic=topic: receive(topic, message), qos))
        start = time.monotonic()
        while time.monotonic() - start < args.seconds:
            rclpy.spin_once(node, timeout_sec=0.1)
        result = {"duration_s": time.monotonic()-start,
                  "nodes": sorted(name for name, namespace in node.get_node_names_and_namespaces()),
                  "messages": observations, "transforms": transforms,
                  "cmd_vel_publishers": [info.node_name for info in node.get_publishers_info_by_topic("/cmd_vel")],
                  "base_before": before, "base_after": base_status()}
        required = ["odom -> base_footprint", "base_footprint -> base_link",
                    "base_link -> L-name-DLL", "base_link -> R-name-DLL"]
        result["chassis_publication_ok"] = all(key in transforms for key in required) and all(
            observations.get(topic, {}).get("count", 0) >= 3 for topic in
            ("/odom", "/joint_states", "/base_controller/status"))
        result["missing_chassis_transforms"] = [key for key in required if key not in transforms]
        text = json.dumps(result, ensure_ascii=False, indent=2)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(text+"\n")
        print(text)
        return 0 if result["chassis_publication_ok"] else 1
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
