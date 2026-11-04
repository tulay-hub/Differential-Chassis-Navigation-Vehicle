#!/usr/bin/env python3
"""Interactive read-only wheel/fused angle comparison. No motion commands."""
import argparse
import json
import math
import select
import sys
import time
from pathlib import Path
import rclpy
from rclpy.node import Node
from nav_msgs.msg import Odometry
from fusion_math import yaw_from_quaternion

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--target-deg', type=float, required=True,
                    help='Actual angle determined by physical floor marks, left positive')
args = parser.parse_args()
rclpy.init(); node = Node('read_only_turn_test'); states = {}; start = None
def cb(msg, key):
    yaw = yaw_from_quaternion(msg.pose.pose.orientation)
    previous = states.get(key)
    total = yaw if previous is None else previous['total']+math.atan2(
        math.sin(yaw-previous['yaw']), math.cos(yaw-previous['yaw']))
    p = msg.pose.pose.position
    states[key] = dict(yaw=yaw, total=total, x=p.x, y=p.y,
                       angular_velocity=msg.twist.twist.angular.z, receipt=time.monotonic())
subs = [node.create_subscription(Odometry, topic, lambda m,k=key:cb(m,k), 100)
        for topic,key in [('/wheel/odom','wheel'),('/odom','fused')]]
print('Waiting for /wheel/odom and /odom. This program never drives the robot.', flush=True)
ready = False; last_print = 0
try:
    while rclpy.ok():
        rclpy.spin_once(node, timeout_sec=.05)
        now = time.monotonic()
        fresh = len(states)==2 and all(now-s['receipt']<.5 for s in states.values())
        if not ready and fresh:
            print('就绪：车静止对准起点标线，按 Enter 开始；遥控转到目标标线后停车，再按 Enter 结束。', flush=True)
            ready = True
        if ready and select.select([sys.stdin],[],[],0)[0]:
            line = sys.stdin.readline()
            if not line:
                break
            if not fresh:
                print('输入数据过期，请先检查 /fusion/status。', flush=True)
                continue
            if start is None:
                start = {k:dict(v) for k,v in states.items()}
                print('记录开始，现在可以用遥控器转弯。', flush=True)
            else:
                report = {'target_deg':args.target_deg, 'measurements':{}}
                for key,s in states.items():
                    angle = math.degrees(s['total']-start[key]['total'])
                    report['measurements'][key] = dict(angle_deg=angle,
                        error_deg=angle-args.target_deg,
                        displacement_m=math.hypot(s['x']-start[key]['x'],s['y']-start[key]['y']))
                root = Path(__file__).resolve().parents[1]
                output = root/'logs'/('turn_test_'+time.strftime('%Y%m%d_%H%M%S')+'.json')
                output.write_text(json.dumps(report,indent=2)+'\n')
                print(json.dumps(report,indent=2), flush=True)
                print('报告：'+str(output), flush=True)
                break
        if start is not None and now-last_print>1:
            if fresh:
                print('编码器 %+.2f° | 融合 %+.2f°' % tuple(
                    math.degrees(states[k]['total']-start[k]['total']) for k in ['wheel','fused']), flush=True)
            else:
                print('数据过期：请停车检查。', flush=True)
            last_print = now
except KeyboardInterrupt:
    pass
finally:
    node.destroy_node(); rclpy.try_shutdown()
