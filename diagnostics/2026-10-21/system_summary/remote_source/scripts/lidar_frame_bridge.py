#!/usr/bin/env python3
"""Label per-device raw clouds with v3 frames; driver extrinsics must be zero."""
from pathlib import Path
import json
import rclpy
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import PointCloud2

class LidarFrameBridge(Node):
    def __init__(self):
        super().__init__('lidar_frame_bridge_v3')
        root = Path(__file__).resolve().parents[1]
        driver = Path.home()/'ros2_ws/src/livox_ros_driver2/config/MID360s_config.json'
        for lidar in json.loads(driver.read_text())['lidar_configs']:
            if any(float(v) != 0 for v in lidar['extrinsic_parameter'].values()):
                raise RuntimeError('Frame bridge requires zero driver extrinsics')
        self.inputs = []
        for spec in json.loads((root/'config/lidar_frames_v3.json').read_text())['devices']:
            pub = self.create_publisher(PointCloud2, spec['output'], qos_profile_sensor_data)
            def callback(msg, pub=pub, frame=spec['frame']):
                msg.header.frame_id = frame
                pub.publish(msg)
            self.inputs.append(self.create_subscription(PointCloud2, spec['input'], callback, qos_profile_sensor_data))
            self.get_logger().info(str(spec))

def main():
    rclpy.init()
    node = LidarFrameBridge()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()

if __name__ == '__main__':
    main()
