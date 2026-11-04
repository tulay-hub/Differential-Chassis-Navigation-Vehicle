#!/usr/bin/env python3
"""Give raw clouds distinct sensor frames for RViz without changing point data.

The fusion node uses these same per-sensor frames for the driver messages,
whose shared livox_frame label cannot describe both physical sensors.
"""
import rclpy
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import PointCloud2


class RawCloudViews(Node):
    def __init__(self):
        super().__init__('h7_rviz_raw_clouds')
        self.subscriptions_ = []
        for ip, frame in [('116', 'lidar_front_left_scan'),
                          ('197', 'lidar_rear_right_scan')]:
            publisher = self.create_publisher(
                PointCloud2, '/visualization/raw_lidar_' + ip,
                qos_profile_sensor_data)

            def forward(msg, publisher=publisher, frame=frame):
                if not publisher.get_subscription_count():
                    return
                if msg.header.frame_id != 'livox_frame':
                    self.get_logger().error(
                        'Unexpected raw frame; refusing to relabel: '
                        + msg.header.frame_id, throttle_duration_sec=10.0)
                    return
                msg.header.frame_id = frame
                publisher.publish(msg)

            self.subscriptions_.append(self.create_subscription(
                PointCloud2, '/livox/lidar_192_168_1_' + ip, forward,
                qos_profile_sensor_data))


def main():
    rclpy.init()
    node = RawCloudViews()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
