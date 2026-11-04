#!/usr/bin/env python3
"""Read-only AMCL readiness check, distinguishing manual initialization from faults."""
import argparse
import json
import time
from pathlib import Path
import rclpy
from lifecycle_msgs.srv import GetState
from nav_msgs.msg import OccupancyGrid, Odometry
from sensor_msgs.msg import LaserScan
from geometry_msgs.msg import PoseWithCovarianceStamped
from rclpy.qos import QoSProfile, DurabilityPolicy, ReliabilityPolicy, qos_profile_sensor_data
from tf2_ros import Buffer, TransformListener
from rclpy.time import Time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seconds', type=float, default=10)
    parser.add_argument('--require-pose', action='store_true')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    rclpy.init()
    node = rclpy.create_node('h7_verify_localization')
    buffer = Buffer()
    listener = TransformListener(buffer, node)
    counts = dict(map=0, scan=0, odom=0, pose=0)
    last = {}
    def receive(msg, key):
        counts[key] += 1
        last[key] = (time.monotonic(), msg)
    latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL,
                        reliability=ReliabilityPolicy.RELIABLE)
    subscriptions = [node.create_subscription(kind, topic,
        lambda msg, key=key: receive(msg, key), quality)
        for kind, topic, key, quality in [
            (OccupancyGrid, '/map', 'map', latched),
            (LaserScan, '/scan_merged', 'scan', qos_profile_sensor_data),
            (Odometry, '/odom', 'odom', qos_profile_sensor_data),
            (PoseWithCovarianceStamped, '/amcl_pose', 'pose', latched)]]
    end = time.monotonic() + args.seconds
    while time.monotonic() < end:
        rclpy.spin_once(node, timeout_sec=.03)
    errors = []
    states = {}
    for name in ('map_server', 'amcl'):
        client = node.create_client(GetState, '/' + name + '/get_state')
        if client.wait_for_service(timeout_sec=2):
            future = client.call_async(GetState.Request())
            rclpy.spin_until_future_complete(node, future, timeout_sec=2)
            if future.done() and future.result():
                states[name] = future.result().current_state.label
        if states.get(name) != 'active':
            errors.append(name + ' lifecycle is not active')
    if not counts['map']:
        errors.append('Missing saved map')
    for key in ('scan', 'odom'):
        if key not in last or time.monotonic() - last[key][0] > .7:
            errors.append('Missing/stale ' + key)
    odom_publishers = [x.node_name for x in node.get_publishers_info_by_topic('/odom')]
    map_publishers = [x.node_name for x in node.get_publishers_info_by_topic('/map')]
    names = [name for name, ns in node.get_node_names_and_namespaces()]
    if len(odom_publishers) != 1:
        errors.append('Expected one /odom publisher')
    if map_publishers != ['map_server'] or set(names) & {'slam_toolbox','h7_cartographer','h7_cartographer_grid',
                                                       'cartographer_node','cartographer_occupancy_grid_node'}:
        errors.append('Mapping or duplicate map publisher is still running')
    tf_status = {}
    for target, source in [('odom', 'base_footprint'), ('map', 'base_footprint')]:
        try:
            transform = buffer.lookup_transform(target, source, Time())
            tf_status[target + ' -> ' + source] = 'available'
            if target == 'odom':
                stamp = transform.header.stamp
                age = (node.get_clock().now().nanoseconds -
                       (stamp.sec * 10**9 + stamp.nanosec)) / 1e9
                tf_status['odom_age_s'] = age
                if age > .3:
                    errors.append('Stale odometry TF')
        except Exception as exc:
            tf_status[target + ' -> ' + source] = str(exc)
            if target == 'odom' or args.require_pose or counts['pose']:
                errors.append('Missing TF ' + target + ' -> ' + source)
    initialized = counts['pose'] > 0
    if args.require_pose and not initialized:
        errors.append('No initialized AMCL pose')
    result = dict(passed=not errors,
        stage='initialized' if initialized else 'waiting_for_manual_initial_pose',
        errors=errors, counts=counts, lifecycle=states, tf=tf_status,
        odom_publishers=odom_publishers, map_publishers=map_publishers,
        motion_command_publishers=[x.node_name for x in node.get_publishers_info_by_topic('/cmd_vel')],
        note='Readiness is not physical localization accuracy; manual initial pose and a real movement check are still needed.')
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))
    node.destroy_node()
    rclpy.shutdown()
    raise SystemExit(0 if result['passed'] else 1)


if __name__ == '__main__':
    main()
