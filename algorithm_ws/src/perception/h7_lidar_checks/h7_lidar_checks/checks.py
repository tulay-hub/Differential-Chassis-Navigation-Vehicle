"""Read-only preflight and end-to-end mapping acceptance probes."""
import argparse
import json
import math
import time
from pathlib import Path

import numpy as np
import rclpy
from diagnostic_msgs.msg import DiagnosticArray
from nav_msgs.msg import OccupancyGrid, Odometry
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, qos_profile_sensor_data
from rclpy.time import Time
from sensor_msgs.msg import LaserScan, PointCloud2
from tf2_ros import Buffer, TransformListener

from .core import decode_cloud


def stamp_ns(stamp):
    return stamp.sec*1_000_000_000 + stamp.nanosec


def run(probe, seconds):
    end = time.monotonic()+seconds
    while time.monotonic() < end:
        rclpy.spin_once(probe, timeout_sec=.1)


def finish(node, report, output):
    text = json.dumps(report, ensure_ascii=False, indent=2)
    print(text)
    if output:
        p = Path(output); p.parent.mkdir(parents=True, exist_ok=True); p.write_text(text+'\n')
    node.destroy_node(); rclpy.try_shutdown()
    return 0 if report['passed'] else 1


class Preflight(Node):
    def __init__(self, mode):
        super().__init__('h7_mapping_preflight')
        self.mode, self.samples, self.errors = mode, {}, set()
        self.buffer = Buffer(); self.listener = TransformListener(self.buffer, self)
        self.subs = [self.create_subscription(PointCloud2,
                     '/livox/lidar_192_168_1_'+str(sid),
                     lambda m, sid=sid: self.cloud(m, sid), qos_profile_sensor_data)
                     for sid in (116, 197)]
        self.odom = []
        self.subs.append(self.create_subscription(Odometry, '/odom',
            lambda m: self.odom.append((time.monotonic(), stamp_ns(m.header.stamp))),
            qos_profile_sensor_data))

    def cloud(self, msg, sid):
        try:
            p = decode_cloud(msg, sid, self.mode=='point')
            stamp = stamp_ns(msg.header.stamp)
            expected = 'livox_frame'
            if msg.header.frame_id != expected:
                self.errors.add('Unexpected frame '+msg.header.frame_id)
            rec = self.samples.setdefault(sid, dict(stamps=[], last_receipt=0))
            if rec['stamps'] and stamp <= rec['stamps'][-1]:
                self.errors.add(str(sid)+' non-increasing timestamps')
            rec['stamps'].append(stamp); rec['last_receipt'] = time.monotonic()
            rec['frame'] = msg.header.frame_id; rec['points'] = len(p)
            rec['has_point_timestamp'] = any(f.name=='timestamp' for f in msg.fields)
            if len(p):
                rec['point_offset_ms'] = [(float(p['timestamp'].min())-stamp)/1e6,
                                          (float(p['timestamp'].max())-stamp)/1e6]
                if self.mode=='point' and (rec['point_offset_ms'][0] < -1 or rec['point_offset_ms'][1] > 150):
                    self.errors.add(str(sid)+' point clock/unit mismatch')
            else:
                self.errors.add(str(sid)+' empty cloud')
        except Exception as exc:
            self.errors.add(str(exc))

    def report(self):
        now, clock = time.monotonic(), self.get_clock().now().nanoseconds
        sources = {}
        if self.get_publishers_info_by_topic('/points_merged'):
            self.errors.add('A fusion publisher already exists; stop that instance before starting another')
        for sid in (116, 197):
            r = self.samples.get(sid)
            if not r or len(r['stamps']) < 3:
                self.errors.add(str(sid)+' insufficient cloud messages'); continue
            stamps = r['stamps']
            hz = (len(stamps)-1)*1e9/(stamps[-1]-stamps[0])
            age = (clock-stamps[-1])/1e9
            if not -.1 <= age < .7 or now-r['last_receipt'] > .7:
                self.errors.add(str(sid)+' stale/future acquisition time')
            if hz < 3:
                self.errors.add(str(sid)+' low cloud frequency')
            sources[str(sid)] = {k:v for k,v in r.items() if k not in ('stamps','last_receipt')}
            sources[str(sid)].update(hz=hz, age_s=age, count=len(stamps))
            try:
                mount = 'lidar_front_left_scan' if sid==116 else 'lidar_rear_right_scan'
                self.buffer.lookup_transform('base_footprint', mount, Time(nanoseconds=stamps[-1]))
            except Exception as exc:
                self.errors.add(str(exc))
        dt = []
        if len(self.samples)==2:
            rear = np.array(self.samples[197]['stamps'], dtype=np.int64)
            dt = [min(abs(rear-t))/1e6 for t in self.samples[116]['stamps']]
            if not dt or np.median(dt) > 20:
                self.errors.add('Median nearest cross-sensor header offset exceeds 20 ms')
        if self.mode != 'static':
            if not self.odom or now-self.odom[-1][0] > .5 or (clock-self.odom[-1][1])/1e9 > .5:
                self.errors.add('Missing/stale /odom; start encoder+116 IMU fusion while parked')
            if len(self.get_publishers_info_by_topic('/odom')) != 1:
                self.errors.add('/odom must have exactly one publisher')
            try:
                t = self.buffer.lookup_transform('odom','base_footprint',Time())
                if not 0 <= (clock-stamp_ns(t.header.stamp))/1e9 < .3:
                    self.errors.add('odom TF is stale')
            except Exception as exc:
                self.errors.add(str(exc))
        return dict(passed=not self.errors, mode=self.mode, implementation='cpp', sources=sources,
                    nearest_pair_delta_median_ms=float(np.median(dt)) if dt else None,
                    errors=sorted(self.errors),
                    clock_note='Matching host timestamps does not prove hardware PTP lock.')


def preflight_main(args=None):
    p = argparse.ArgumentParser(); p.add_argument('--seconds', type=float, default=8)
    p.add_argument('--mode', choices=['static','frame','point'], default='point')
    p.add_argument('--output'); a = p.parse_args(args)
    rclpy.init(args=[]); n = Preflight(a.mode); run(n,a.seconds)
    raise SystemExit(finish(n,n.report(),a.output))


class Verify(Node):
    def __init__(self, require_map):
        super().__init__('h7_mapping_verify'); self.require_map=require_map
        self.clouds, self.scans, self.maps, self.health = [], [], [], None
        self.buffer=Buffer(); self.listener=TransformListener(self.buffer,self)
        self.subs=[self.create_subscription(PointCloud2,'/points_merged',self.cloud,qos_profile_sensor_data),
            self.create_subscription(LaserScan,'/scan_merged',self.scan,qos_profile_sensor_data),
            self.create_subscription(DiagnosticArray,'/h7_mapping/diagnostics',self.diag,10),
            self.create_subscription(OccupancyGrid,'/map',self.map,
                QoSProfile(depth=1,durability=DurabilityPolicy.TRANSIENT_LOCAL))]

    def cloud(self,m):
        p=decode_cloud(m,0,True)
        # Decode overwrites sensor_id for input clouds; inspect packed output separately.
        dtype=np.dtype({'names':['id'],'formats':['<u2'],
                        'offsets':[next(f.offset for f in m.fields if f.name=='sensor_id')],
                        'itemsize':m.point_step})
        ids=np.frombuffer(m.data,dtype=dtype,count=m.width)['id']
        self.clouds.append(dict(receipt=time.monotonic(),stamp=stamp_ns(m.header.stamp),
                               points=len(p),sensor_ids=np.unique(ids).tolist(),frame=m.header.frame_id))

    def scan(self,m):
        a=np.asarray(m.ranges)
        self.scans.append(dict(receipt=time.monotonic(),finite=int(np.count_nonzero(
            np.isfinite(a)&(a>=m.range_min)&(a<=m.range_max))),bins=len(a),
            frame=m.header.frame_id,stamp=stamp_ns(m.header.stamp)))

    def map(self,m):
        self.maps.append(dict(receipt=time.monotonic(),known_cells=int(np.count_nonzero(
            np.asarray(m.data)>=0)),size=[m.info.width,m.info.height],resolution=m.info.resolution))

    def diag(self,m):
        for s in m.status:
            if s.name=='H7 dual MID-360S fusion':
                self.health=(time.monotonic(),json.loads(next(x.value for x in s.values if x.key=='summary')))

    def report(self):
        now,errors=time.monotonic(),[]
        for name,a in [('points_merged',self.clouds),('scan_merged',self.scans)]:
            if len(a)<3 or now-a[-1]['receipt']>1:
                errors.append('Missing/stale '+name)
        if self.clouds and self.clouds[-1]['sensor_ids'] != [116,197]:
            errors.append('Merged cloud does not contain both sensor IDs')
        if self.scans and self.scans[-1]['finite'] < 10:
            errors.append('Too few finite scan bins for mapping')
        if not self.health or now-self.health[0]>2 or not self.health[1]['healthy']:
            errors.append('Fusion diagnostics not healthy')
        if self.require_map:
            if not self.maps or self.maps[-1]['known_cells']<10:
                errors.append('No usable OccupancyGrid')
            try:
                self.buffer.lookup_transform('map','odom',Time())
                self.buffer.lookup_transform('map','base_footprint',Time())
            except Exception as exc:
                errors.append(str(exc))
        return dict(passed=not errors,errors=errors,cloud_count=len(self.clouds),
            scan_count=len(self.scans),last_cloud=self.clouds[-1] if self.clouds else None,
            last_scan=self.scans[-1] if self.scans else None,
            last_map=self.maps[-1] if self.maps else None,
            fusion=self.health[1] if self.health else None,
            acceptance_note='Passing stationary pipeline checks does not validate moving maps or obstacle safety.')


def verify_main(args=None):
    p=argparse.ArgumentParser();p.add_argument('--seconds',type=float,default=15)
    p.add_argument('--require-map',action='store_true');p.add_argument('--output');a=p.parse_args(args)
    rclpy.init(args=[]);n=Verify(a.require_map);run(n,a.seconds)
    raise SystemExit(finish(n,n.report(),a.output))
