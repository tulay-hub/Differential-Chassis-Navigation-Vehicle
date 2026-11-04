"""Label PointCloud2 frames without converting the large point-data array."""
import json
import os
from pathlib import Path
import struct


def pointcloud_frame_id(serialized, frame):
    """Replace a Header string in CDR1 PointCloud2; preserve its entire body.

    PointCloud2 has no fields requiring alignment greater than four bytes.
    Realigning the header string to four bytes therefore preserves alignment
    of the original tail, including its opaque point-data bytes.
    """
    if not isinstance(frame, str) or not frame or "\0" in frame:
        raise ValueError("Invalid pointcloud frame name")
    if len(serialized) < 20:
        raise ValueError("Truncated PointCloud2 header")
    representation = int.from_bytes(serialized[:2], "big")
    if representation not in (0, 1):
        raise ValueError("Unsupported CDR representation")
    endian = "<" if representation == 1 else ">"
    size = struct.unpack_from(endian+"I", serialized, 12)[0]
    end = (16+size+3) & ~3
    if size < 1 or end > len(serialized) or serialized[16+size-1] != 0:
        raise ValueError("Invalid PointCloud2 frame string")
    encoded = frame.encode("utf-8")+b"\0"
    if serialized[16:16+size] == encoded:
        return serialized
    padding = bytes(-(16+len(encoded)) % 4)
    return (serialized[:12]+struct.pack(endian+"I", len(encoded))+
            encoded+padding+serialized[end:])


def main():
    # Boot-time participants may have a different Fast DDS host id from nodes
    # started after networking, forcing even local clouds over fragmented UDP.
    # Apply this before rclpy.init creates the DDS participant. Respect explicitly
    # supplied middleware profiles; do not change other processes' transports.
    if os.environ.get("RMW_IMPLEMENTATION", "rmw_fastrtps_cpp").startswith("rmw_fastrtps"):
        profile = Path(__file__).resolve().parents[1]/"config/lidar_fastdds.xml"
        os.environ.setdefault("FASTRTPS_DEFAULT_PROFILES_FILE", str(profile))

    import rclpy
    from rclpy.executors import ExternalShutdownException
    from rclpy.node import Node
    from rclpy.qos import qos_profile_sensor_data
    from sensor_msgs.msg import PointCloud2

    class LidarFrameBridge(Node):
        def __init__(self):
            super().__init__("lidar_frame_bridge_v3")
            profile = os.environ.get("FASTRTPS_DEFAULT_PROFILES_FILE")
            if profile:
                self.get_logger().info("DDS transport profile: "+profile)
            ceiling = Path("/proc/sys/net/core/rmem_max")
            if ceiling.exists() and int(ceiling.read_text()) < 8388608:
                self.get_logger().warning(
                    "UDP receive buffer is capped below 8 MiB; install "
                    "deployment/60-car-lidar-dds.conf to protect large clouds over UDP")
            root = Path(__file__).resolve().parents[1]
            driver = Path.home()/"ros2_ws/src/livox_ros_driver2/config/MID360s_config.json"
            for lidar in json.loads(driver.read_text())["lidar_configs"]:
                if any(float(v) != 0 for v in lidar["extrinsic_parameter"].values()):
                    raise RuntimeError("Frame bridge requires zero driver extrinsics")
            self.inputs = []
            for spec in json.loads((root/"config/lidar_frames_v3.json").read_text())["devices"]:
                pub = self.create_publisher(PointCloud2, spec["output"], qos_profile_sensor_data)

                def callback(data, pub=pub, frame=spec["frame"]):
                    try:
                        pub.publish(pointcloud_frame_id(data, frame))
                    except ValueError as error:
                        self.get_logger().error(str(error), throttle_duration_sec=5.0)

                self.inputs.append(self.create_subscription(
                    PointCloud2, spec["input"], callback, qos_profile_sensor_data, raw=True))
                self.get_logger().info("Serialized frame relay: "+str(spec))

    rclpy.init()
    node = LidarFrameBridge()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
