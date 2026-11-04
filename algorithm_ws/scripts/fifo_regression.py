#!/usr/bin/env python3
"""Integration regression: 20 Hz scans, delayed 10 Hz TF, known moving poses."""
import json
import math
import os
from pathlib import Path
import time
if os.environ.get('ROS_DOMAIN_ID') != '93' or os.environ.get('H7_FIFO_TEST') != '1':
    raise SystemExit('Requires isolated domain 93 and H7_FIFO_TEST=1')
import numpy as np
import rclpy
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import PointCloud2, PointField
from geometry_msgs.msg import TransformStamped
from rosgraph_msgs.msg import Clock
from diagnostic_msgs.msg import DiagnosticArray
from tf2_ros import TransformBroadcaster, StaticTransformBroadcaster


def main():
    import argparse
    p = argparse.ArgumentParser(); p.add_argument('--output', required=True, type=Path)
    p.add_argument('--alternating-height', action='store_true')
    p.add_argument('--timestamp-jitter', action='store_true')
    args = p.parse_args(); args.output.mkdir(parents=True, exist_ok=True)
    rclpy.init(); node = rclpy.create_node('h7_fifo_regression_fixture')
    clock_pub = node.create_publisher(Clock, '/clock', 10)
    pubs = [node.create_publisher(PointCloud2, topic, qos_profile_sensor_data) for topic in
            ['/livox/lidar_192_168_1_116', '/livox/lidar_192_168_1_197']]
    broadcaster = TransformBroadcaster(node); static = StaticTransformBroadcaster(node)
    frames = ['lidar_front_left_scan', 'lidar_rear_right_scan']
    mounts = [np.array([.2, .15, .23]), np.array([-.2, -.15, .23])]
    output_stamps, sequence, errors, lags, diag, low_counts, counts, target_failures = [], [], [], [], [], [], [], []
    input_dtype = np.dtype({'names': ['x','y','z','intensity','tag','line','timestamp'],
        'formats': ['<f4','<f4','<f4','<f4','u1','u1','<f8'], 'offsets':[0,4,8,12,16,17,18], 'itemsize':26})
    output_dtype = np.dtype({'names':['x','y','z','intensity','timestamp','sensor_id'],
        'formats':['<f4','<f4','<f4','<f4','<f8','<u2'], 'offsets':[0,4,8,12,18,26], 'itemsize':28})
    world = np.array([[2., 1., .28], [2., -1., .28], [3., 0., 1.2]])
    if args.alternating_height: world=np.vstack([world,[[2.,1.,.38],[2.,-1.,.38]]])
    sim_now = 100.

    def stamp(msg, value): msg.sec, msg.nanosec = divmod(round(value * 1e9), 10**9)

    def local_points(points, at):
        t = at - 100.; angle = .1 * t; c, s = math.cos(angle), math.sin(angle)
        q = points - np.array([.05*t, 0., 0.])
        return q @ np.array([[c,-s,0.],[s,c,0.],[0.,0.,1.]])

    def receive(msg):
        at = msg.header.stamp.sec + msg.header.stamp.nanosec / 1e9
        data = np.frombuffer(msg.data, dtype=output_dtype, count=msg.width*msg.height)
        output_stamps.append(at); lags.append(sim_now-at)
        frame_index=int(round((at-103-.0492)/.05));sequence.append(frame_index)
        low_counts.append(int(np.sum((data['z']>=.25)&(data['z']<=.30))))
        expected = local_points(world, at)
        actual = np.column_stack([data['x'],data['y'],data['z']])
        # Returns on a voxel boundary may occupy adjacent cells after FLOAT32
        # rounding. Validate physical targets and coordinates, not a fixed count.
        targets=set(range(5)) if args.alternating_height and frame_index>0 else {0,1,2}
        counts.append(len(data))
        actual_targets={int(sid):set(int(round(float(v)))%10 for v in data['intensity'][data['sensor_id']==sid]) for sid in [116,197]}
        if set(data['sensor_id']) != {116,197} or any(t!=targets for t in actual_targets.values()):
            target_failures.append({'frame':frame_index,'targets':{str(k):sorted(v) for k,v in actual_targets.items()}})
            errors.append(999.)
        for point, intensity in zip(actual, data['intensity']):
            point_index = int(round(float(intensity))) % 10
            errors.append(float(np.linalg.norm(point - expected[point_index])))

    sub = node.create_subscription(PointCloud2, '/points_merged', receive, qos_profile_sensor_data)
    sub_diag = node.create_subscription(DiagnosticArray, '/h7_mapping/diagnostics', diag.append, 10)
    transforms = []
    for frame, mount in zip(frames,mounts):
        t=TransformStamped();t.header.frame_id='base_footprint';t.child_frame_id=frame
        t.transform.translation.x,t.transform.translation.y,t.transform.translation.z = map(float,mount)
        t.transform.rotation.w=1.;transforms.append(t)
    static.sendTransform(transforms)
    started=time.monotonic(); next_tf=99.5; cursor=0; count=100
    while time.monotonic()-started < 10:
        sim_now=100+time.monotonic()-started
        clock=Clock();stamp(clock.clock,sim_now);clock_pub.publish(clock)
        while next_tf <= sim_now-.03:
            t=TransformStamped();stamp(t.header.stamp,next_tf)
            t.header.frame_id='odom';t.child_frame_id='base_footprint'
            t.transform.translation.x=.05*(next_tf-100)
            t.transform.rotation.z=math.sin(.1*(next_tf-100)/2)
            t.transform.rotation.w=math.cos(.1*(next_tf-100)/2)
            broadcaster.sendTransform(t);next_tf+=.1
        while cursor<count and 103+cursor*.05+.05 <= sim_now:
            for sensor, pub in enumerate(pubs):
                jitter=.001*math.sin(cursor*.37) if args.timestamp_jitter else 0.
                begin=103+cursor*.05+sensor*.0002+jitter
                data=np.zeros(3,dtype=input_dtype)
                targets=[3,4,2] if args.alternating_height and cursor%2 else [0,1,2]
                for j, (target,offset) in enumerate(zip(targets,[0.,.02,.049])):
                    xyz=local_points(world[target:target+1],begin+offset)[0]-mounts[sensor]
                    data['x'][j],data['y'][j],data['z'][j]=xyz
                    data['intensity'][j]=cursor*10+target;data['timestamp'][j]=(begin+offset)*1e9
                m=PointCloud2();stamp(m.header.stamp,begin);m.header.frame_id='livox_frame'
                m.height=1;m.width=3;m.point_step=26;m.row_step=78;m.is_dense=True
                m.fields=[PointField(name=n,offset=o,datatype=typ,count=1) for n,o,typ in
                    [('x',0,7),('y',4,7),('z',8,7),('intensity',12,7),('tag',16,2),('line',17,2),('timestamp',18,8)]]
                m.data=data.tobytes();pub.publish(m)
            cursor+=1
        rclpy.spin_once(node,timeout_sec=.002);time.sleep(.003)
    diagnostic={}
    for array in diag:
        for status in array.status:
            for item in status.values:
                if item.key=='summary':diagnostic=json.loads(item.value)
    missing=sorted(set(range(count))-set(sequence));duplicate=len(sequence)-len(set(sequence))
    result={'fixture':'100 genuine scan pairs at 20 Hz; 10 Hz delayed TF; translating and rotating chassis',
        'fixture_note':'Input intentionally stops after 100 pairs; final tail diagnostics may report stale sensors. Completeness and geometry are checked from all received outputs.',
        'domain':93,'input_pairs':cursor,'output_pairs':len(sequence),'missing_indices':missing,
        'alternating_height_fixture':args.alternating_height,'empty_low_height_outputs':sum(v==0 for v in low_counts),
        'timestamp_jitter_fixture':args.timestamp_jitter,
        'target_failures':target_failures,'points_per_output_min':min(counts,default=0),'points_per_output_max':max(counts,default=0),
        'duplicate_indices':duplicate,'output_stamp_hz':((len(output_stamps)-1)/(output_stamps[-1]-output_stamps[0]) if len(output_stamps)>1 else 0),
        'strictly_increasing_output_stamps':bool(output_stamps) and bool(np.all(np.diff(output_stamps)>0)),
        'max_deskew_error_m':max(errors,default=999.),'p95_output_lag_s':float(np.percentile(lags,95)) if lags else None,
        'fusion':diagnostic,'motion_commands_sent':0}
    result['passed']=(cursor==count and len(sequence)==count and not missing and not duplicate
        and result['strictly_increasing_output_stamps'] and result['max_deskew_error_m']<.0001
        and result['p95_output_lag_s']<.4 and diagnostic.get('queue_policy')=='fifo'
        and (not args.alternating_height or not result['empty_low_height_outputs']))
    (args.output/'result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))
    node.destroy_node();rclpy.shutdown();raise SystemExit(0 if result['passed'] else 1)

if __name__=='__main__':main()
