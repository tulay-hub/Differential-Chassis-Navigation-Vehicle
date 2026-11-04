#!/usr/bin/env python3
"""Replay recorded scan/odometry NPZ in an isolated ROS domain; never drive hardware."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import time

if os.environ.get('ROS_DOMAIN_ID') not in ('91', '92') or os.environ.get('H7_OFFLINE_TEST') != '1':
    raise SystemExit('Offline replay requires domain 91/92 and H7_OFFLINE_TEST=1')

import numpy as np
import rclpy
from geometry_msgs.msg import TransformStamped, Twist
from nav_msgs.msg import OccupancyGrid, Odometry
from rosgraph_msgs.msg import Clock
from sensor_msgs.msg import LaserScan
from rclpy.qos import QoSProfile, DurabilityPolicy, ReliabilityPolicy
from tf2_ros import TransformBroadcaster
from PIL import Image
import yaml


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--input', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--rate', type=float, default=2.0)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    z = np.load(args.input, allow_pickle=False)
    odom, scan_rows, ranges = z['odom'], z['scan'], z['ranges']
    if len(odom) < 10 or len(scan_rows) != len(ranges):
        raise SystemExit('Recording lacks matching odometry and scan arrays')
    begin = min(float(odom[0, 1]), float(scan_rows[0, 1]))
    duration = max(float(odom[-1, 1]), float(scan_rows[-1, 1])) - begin
    events = sorted([(float(row[1] - begin), 0, i) for i, row in enumerate(odom)] +
                    [(float(row[1] - begin), 1, i) for i, row in enumerate(scan_rows)])
    rclpy.init()
    node = rclpy.create_node('h7_offline_recording_replay')
    clock_pub = node.create_publisher(Clock, '/clock', 10)
    odom_pub = node.create_publisher(Odometry, '/odom', 100)
    scan_pub = node.create_publisher(LaserScan, '/scan_merged', 100)
    broadcaster = TransformBroadcaster(node)
    maps, commands, corrections = [], [], []
    from tf2_msgs.msg import TFMessage
    def on_tf(message):
        for tr in message.transforms:
            if tr.header.frame_id=='map' and tr.child_frame_id=='odom':
                q=tr.transform.rotation
                corrections.append([tr.header.stamp.sec+tr.header.stamp.nanosec/1e9,tr.transform.translation.x,tr.transform.translation.y,math.atan2(2*(q.w*q.z+q.x*q.y),1-2*(q.y*q.y+q.z*q.z))])
    tf_sub=node.create_subscription(TFMessage,'/tf',on_tf,100)
    qos = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL,
                     reliability=ReliabilityPolicy.RELIABLE)
    map_sub = node.create_subscription(OccupancyGrid, '/map', lambda m: maps.append(m), qos)
    cmd_sub = node.create_subscription(Twist, '/cmd_vel',
        lambda m: commands.append((m.linear.x, m.angular.z)), 10)

    def stamp(target, seconds):
        value = round(seconds * 1e9)
        target.sec, target.nanosec = divmod(value, 10**9)

    def publish_pose(row, at, stationary=False):
        m = Odometry()
        stamp(m.header.stamp, at)
        m.header.frame_id, m.child_frame_id = 'odom', 'base_footprint'
        m.pose.pose.position.x, m.pose.pose.position.y = float(row[2]), float(row[3])
        m.pose.pose.orientation.z = math.sin(float(row[4]) / 2)
        m.pose.pose.orientation.w = math.cos(float(row[4]) / 2)
        m.twist.twist.linear.x = 0.0 if stationary else float(row[5])
        m.twist.twist.angular.z = 0.0 if stationary else float(row[6])
        odom_pub.publish(m)
        t = TransformStamped()
        t.header, t.child_frame_id = m.header, m.child_frame_id
        t.transform.translation.x, t.transform.translation.y = m.pose.pose.position.x, m.pose.pose.position.y
        t.transform.rotation = m.pose.pose.orientation
        broadcaster.sendTransform(t)

    started, cursor, published_scans, published_odom = time.monotonic(), 0, 0, 0
    while time.monotonic() - started < 8 + duration / args.rate + 5:
        elapsed = time.monotonic() - started
        position = max(0.0, elapsed - 8) * args.rate
        clock = Clock()
        stamp(clock.clock, 10 + position)
        clock_pub.publish(clock)
        if elapsed < 8:
            publish_pose(odom[0], 10.0, stationary=True)
        else:
            while cursor < len(events) and events[cursor][0] <= position:
                offset, kind, index = events[cursor]
                if kind == 0:
                    publish_pose(odom[index], 10 + offset)
                    published_odom += 1
                else:
                    row = scan_rows[index]
                    m = LaserScan()
                    stamp(m.header.stamp, 10 + offset)
                    m.header.frame_id = 'base_footprint'
                    m.angle_min, m.angle_increment = float(row[2]), float(row[3])
                    m.angle_max = m.angle_min + (len(ranges[index]) - 1) * m.angle_increment
                    m.scan_time, m.range_min, m.range_max = (float(row[4]),float(row[5]),float(row[6])) if len(row)>6 else (.1,.5,20.)
                    m.time_increment=float(row[7]) if len(row)>7 else 0.0
                    m.ranges = ranges[index].tolist()
                    scan_pub.publish(m)
                    published_scans += 1
                cursor += 1
            if position > duration:
                publish_pose(odom[-1], 10 + position, stationary=True)
        rclpy.spin_once(node, timeout_sec=.005)
        time.sleep(.005)
    result = {'recording': str(args.input), 'recording_sha256': hashlib.sha256(args.input.read_bytes()).hexdigest(),
              'domain': os.environ['ROS_DOMAIN_ID'], 'duration_recorded_s': duration,
              'published_scans': published_scans, 'published_odom': published_odom,
              'map_messages': len(maps), 'nonzero_commands': sum(abs(v) > 1e-6 or abs(w) > 1e-6 for v, w in commands),
              'reconstruction_note': 'Replays recorded scan ranges and odometry poses/times; reconstructs frame, range limits and scan_time. Not a raw bag or ground truth.'}
    (args.output/'map_odom_corrections.json').write_text(json.dumps(corrections))
    if corrections:
        d=np.diff(np.asarray(corrections),axis=0)
        if len(d):
            angles=np.arctan2(np.sin(d[:,3]),np.cos(d[:,3]))
            result.update(max_map_odom_yaw_step_deg=float(np.degrees(np.max(np.abs(angles)))),max_map_odom_translation_step_m=float(np.max(np.linalg.norm(d[:,1:3],axis=1))))
    if maps:
        m = maps[-1]
        grid = np.array(m.data, dtype=np.int16).reshape(m.info.height, m.info.width)
        origin = [m.info.origin.position.x, m.info.origin.position.y, 0.0]
        np.savez_compressed(args.output / 'map.npz', grid=grid, resolution=m.info.resolution, origin=origin)
        pixels = np.where(grid < 0, 128, np.where(grid >= 65, 0, 254)).astype(np.uint8)
        Image.fromarray(pixels[::-1]).save(args.output / 'map.pgm')
        (args.output / 'map.yaml').write_text(yaml.safe_dump({'image': 'map.pgm', 'mode': 'trinary',
            'resolution': m.info.resolution, 'origin': origin, 'negate': 0,
            'occupied_thresh': .65, 'free_thresh': .25}, sort_keys=False))
        result.update(map_shape=list(grid.shape), occupied_cells=int(np.sum(grid >= 65)),
                      known_cells=int(np.sum(grid >= 0)), resolution=m.info.resolution)
    result['passed'] = published_scans == len(scan_rows) and bool(maps) and result.get('occupied_cells', 0) > 30 and not result['nonzero_commands']
    (args.output / 'replay_result.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))
    node.destroy_node()
    rclpy.shutdown()
    raise SystemExit(0 if result['passed'] else 1)


if __name__ == '__main__':
    main()
