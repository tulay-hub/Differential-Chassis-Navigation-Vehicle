#!/usr/bin/env python3
"""Read-only capture of scan, odometry, IMU and TF for turn diagnosis."""
import argparse
import json
import math
from pathlib import Path
import time
import numpy as np
import rclpy
from rclpy.qos import qos_profile_sensor_data, QoSProfile, DurabilityPolicy, ReliabilityPolicy
from sensor_msgs.msg import LaserScan, Imu
from nav_msgs.msg import Odometry
from tf2_msgs.msg import TFMessage
from diagnostic_msgs.msg import DiagnosticArray

def yaw(q):
    return math.atan2(2*(q.w*q.z+q.x*q.y),1-2*(q.y*q.y+q.z*q.z))

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--seconds',type=float,default=60)
    p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();a.output.mkdir(parents=True,exist_ok=False)
    rclpy.init(args=[]);n=rclpy.create_node('h7_turn_recording_readonly')
    data={'odom':[],'wheel':[],'scan':[],'ranges':[],'tf_map':[],'tf_odom':[], 'imu_116':[],'imu_197':[]}
    static=[];diagnostics=[];subs=[];start=time.monotonic()
    def stamp(h):return h.stamp.sec+h.stamp.nanosec/1e9
    def odom(m,key):
        q=m.pose.pose;data[key].append([time.monotonic()-start,stamp(m.header),q.position.x,q.position.y,yaw(q.orientation),m.twist.twist.linear.x,m.twist.twist.angular.z])
    def scan(m):
        data['scan'].append([time.monotonic()-start,stamp(m.header),m.angle_min,m.angle_increment,m.scan_time,m.range_min,m.range_max,m.time_increment]);data['ranges'].append(np.asarray(m.ranges,dtype=np.float32))
    def tf(m):
        for tr in m.transforms:
            key={('map','odom'):'tf_map',('odom','base_footprint'):'tf_odom'}.get((tr.header.frame_id,tr.child_frame_id))
            if key:data[key].append([time.monotonic()-start,stamp(tr.header),tr.transform.translation.x,tr.transform.translation.y,yaw(tr.transform.rotation)])
    def tf_static(m):
        for tr in m.transforms:
            t=tr.transform;static.append({'parent':tr.header.frame_id,'child':tr.child_frame_id,'translation':[t.translation.x,t.translation.y,t.translation.z],'quaternion':[t.rotation.x,t.rotation.y,t.rotation.z,t.rotation.w]})
    def imu(m,key):
        w=m.angular_velocity;data[key].append([time.monotonic()-start,stamp(m.header),w.x,w.y,w.z])
    def diag(m):
        for s in m.status:
            if s.name=='H7 dual MID-360S fusion':diagnostics.append({'receive_s':time.monotonic()-start,'message':s.message,'values':{v.key:v.value for v in s.values}})
    for topic,key in [('/odom','odom'),('/wheel/odom','wheel')]:subs.append(n.create_subscription(Odometry,topic,lambda m,k=key:odom(m,k),qos_profile_sensor_data))
    subs.append(n.create_subscription(LaserScan,'/scan_merged',scan,qos_profile_sensor_data))
    subs.append(n.create_subscription(TFMessage,'/tf',tf,qos_profile_sensor_data))
    subs.append(n.create_subscription(TFMessage,'/tf_static',tf_static,QoSProfile(depth=20,durability=DurabilityPolicy.TRANSIENT_LOCAL,reliability=ReliabilityPolicy.RELIABLE)))
    subs.append(n.create_subscription(DiagnosticArray,'/h7_mapping/diagnostics',diag,10))
    for sid in [116,197]:subs.append(n.create_subscription(Imu,f'/livox/imu_192_168_1_{sid}',lambda m,k=f'imu_{sid}':imu(m,k),qos_profile_sensor_data))
    print('CAPTURE_STARTED '+str(a.output),flush=True)
    while time.monotonic()-start<a.seconds:rclpy.spin_once(n,timeout_sec=.01)
    arrays={k:np.asarray(v,dtype=np.float32 if k=='ranges' else np.float64) for k,v in data.items()}
    np.savez_compressed(a.output/'capture.npz',**arrays)
    (a.output/'static_tf.json').write_text(json.dumps(static,indent=2))
    (a.output/'fusion_diagnostics.json').write_text(json.dumps(diagnostics,indent=2))
    result={'duration_s':time.monotonic()-start,'counts':{k:len(v) for k,v in data.items()}}
    od=arrays['odom']
    if len(od)>1:result.update(odom_yaw_span_deg=float(np.degrees(np.ptp(np.unwrap(od[:,4])))),odom_yaw_delta_deg=float(np.degrees(np.unwrap(od[:,4])[-1]-np.unwrap(od[:,4])[0])),moving_samples=int(np.sum(np.abs(od[:,6])>.03)))
    result['publishers']={t:[p.node_name for p in n.get_publishers_info_by_topic(t)] for t in ['/scan_merged','/odom','/map']}
    (a.output/'capture_summary.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2),flush=True)
    n.destroy_node();rclpy.shutdown()
if __name__=='__main__':main()
