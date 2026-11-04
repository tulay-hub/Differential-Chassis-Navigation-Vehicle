#!/usr/bin/env python3
"""Publish a five-point rectangular chassis outline without reading URDF/meshes."""
import json
import math
from pathlib import Path

import rclpy
from rclpy.qos import QoSProfile, DurabilityPolicy, ReliabilityPolicy
from geometry_msgs.msg import Point
from visualization_msgs.msg import Marker


def main():
    config=json.loads((Path(__file__).resolve().parents[1]/'config/chassis_outline.json').read_text())
    for name in ('length_m','width_m','line_width_m'):
        if not math.isfinite(config[name]) or config[name]<=0:
            raise ValueError('Invalid outline dimension: '+name)
    for name in ('center_x_m','center_y_m','z_m'):
        if not math.isfinite(config[name]):
            raise ValueError('Invalid outline coordinate: '+name)
    if len(config['color_rgba'])!=4 or not all(0<=v<=1 for v in config['color_rgba']):
        raise ValueError('Invalid outline color')
    rclpy.init()
    node=rclpy.create_node('tulay_chassis_outline')
    qos=QoSProfile(depth=1,durability=DurabilityPolicy.TRANSIENT_LOCAL,
                   reliability=ReliabilityPolicy.RELIABLE)
    publisher=node.create_publisher(Marker,config['topic'],qos)
    marker=Marker()
    marker.header.frame_id=config['frame_id']
    marker.ns='chassis_outline'
    marker.id=0
    marker.type=Marker.LINE_STRIP
    marker.action=Marker.ADD
    marker.pose.orientation.w=1.0
    marker.frame_locked=True
    marker.scale.x=config['line_width_m']
    marker.color.r,marker.color.g,marker.color.b,marker.color.a=config['color_rgba']
    x,y,z=config['center_x_m'],config['center_y_m'],config['z_m']
    a,b=config['length_m']/2,config['width_m']/2
    marker.points=[Point(x=x+dx,y=y+dy,z=z) for dx,dy in
                   ((a,b),(a,-b),(-a,-b),(-a,b),(a,b))]
    publisher.publish(marker)
    timer=node.create_timer(2.0,lambda:publisher.publish(marker))
    node.get_logger().info('Chassis rectangle %.3f x %.3f m on %s' %
                           (config['length_m'],config['width_m'],config['topic']))
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():rclpy.shutdown()


if __name__=='__main__':
    main()
