#!/usr/bin/env python3
"""Read-only duplicate-node and physical velocity interface check."""
import sys
import time
import rclpy

def main():
    if sys.argv[1:] != ['navigation']:
        raise SystemExit('Expected navigation')
    rclpy.init(args=[])
    node = rclpy.create_node('h7_platform_navigation_guard')
    try:
        until = time.monotonic() + 2
        while time.monotonic() < until:
            rclpy.spin_once(node, timeout_sec=.1)
        names = set(node.get_node_names())
        if names & {'controller_server', 'planner_server', 'bt_navigator', 'velocity_smoother', 'slam_toolbox',
                    'h7_cartographer','h7_cartographer_grid','cartographer_node','cartographer_occupancy_grid_node'}:
            raise SystemExit('A navigation or mapping instance already exists')
        if node.get_publishers_info_by_topic('/cmd_vel'):
            raise SystemExit('An existing /cmd_vel publisher must be stopped first')
        if not any(s.node_name == 'norco_car_base_bridge' and s.topic_type == 'geometry_msgs/msg/Twist'
                   for s in node.get_subscriptions_info_by_topic('/cmd_vel')):
            raise SystemExit('Missing chassis Twist subscriber')
    finally:
        node.destroy_node()
        rclpy.shutdown()

if __name__ == '__main__':
    main()

