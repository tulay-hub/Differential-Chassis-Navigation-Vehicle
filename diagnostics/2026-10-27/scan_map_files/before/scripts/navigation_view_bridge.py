#!/usr/bin/env python3
"""ROS-only reader. Never creates velocity publishers or motion clients."""
import argparse
import json
import math
import os
from pathlib import Path
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from car_base.navigation_data import map_resource, project_xy, yaw, fresh, sample_pointcloud


def main():
    import rclpy
    from rclpy.node import Node
    from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy
    from nav_msgs.msg import OccupancyGrid, Odometry
    from sensor_msgs.msg import LaserScan,PointCloud2
    from std_msgs.msg import String
    from tf2_ros import Buffer, TransformListener
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config',type=Path,default=ROOT/'config/navigation_view.json')
    parser.add_argument('--cache-dir',type=Path)
    args=parser.parse_args()
    cfg=json.loads(args.config.read_text());folder=args.cache_dir or Path(cfg['cache_dir'])
    folder.mkdir(parents=True,exist_ok=True,mode=0o750)
    sensor=QoSProfile(depth=1,reliability=ReliabilityPolicy.BEST_EFFORT)
    latched=QoSProfile(depth=1,reliability=ReliabilityPolicy.RELIABLE,durability=DurabilityPolicy.TRANSIENT_LOCAL)
    def atomic(path,data):
        tmp=path.with_suffix(path.suffix+'.new');tmp.write_bytes(data);tmp.replace(path)
    class View(Node):
        def __init__(self):
            super().__init__(os.environ.get('TULAY_NAVIGATION_NODE','tulay_navigation_view'))
            self.buffer=Buffer();self.listener=TransformListener(self.buffer,self)
            self.map=self.scan=self.odom=self.fusion=None
            self.fusion_received=None;self.error=None
            self.clouds={};self.cloud_throttle={};self.mapping={};self.graph_checked=0
            self.outline=json.loads((ROOT/'config/chassis_outline.json').read_text())
            self.subs=[self.create_subscription(OccupancyGrid,cfg['map_topic'],self.on_map,latched),
                       self.create_subscription(LaserScan,cfg['scan_topic'],lambda m:setattr(self,'scan',m),sensor),
                       self.create_subscription(Odometry,cfg['odom_topic'],lambda m:setattr(self,'odom',m),sensor),
                       self.create_subscription(String,cfg['fusion_status_topic'],self.on_fusion,sensor)]
            for topic in cfg.get('cloud_topics',[]):
                self.subs.append(self.create_subscription(PointCloud2,topic,lambda msg,t=topic:self.on_cloud(t,msg),sensor))
            self.timer=self.create_timer(.2,self.snapshot)
        def on_map(self,msg):
            try:
                p=msg.info.origin
                meta,png=map_resource(msg.info.width,msg.info.height,msg.info.resolution,
                    [p.position.x,p.position.y,yaw(p.orientation)],msg.header.frame_id,msg.data)
                if meta['frame_id']!=cfg['map_frame']:raise ValueError('地图坐标系与配置不符')
                if not self.map or self.map['version']!=meta['version']:
                    atomic(folder/('map-'+meta['version']+'.png'),png)
                self.map=meta;self.error=None
            except (ValueError,TypeError) as exc:self.error=str(exc)
        def on_fusion(self,msg):
            try:self.fusion=json.loads(msg.data);self.fusion_received=time.monotonic()
            except (ValueError,TypeError):self.fusion=None
        def on_cloud(self,topic,msg):
            now=time.monotonic()
            if now-self.cloud_throttle.get(topic,-100)<.25:return
            self.cloud_throttle[topic]=now;age=self.age(msg.header.stamp)
            if not fresh(age,.75):return
            try:
                transform=None if msg.header.frame_id==cfg['base_frame'] else self.tf(cfg['base_frame'],msg.header.frame_id,rclpy.time.Time.from_msg(msg.header.stamp)).transform
                limit=cfg.get('maximum_cloud_points',2000)
                if topic!='/points_merged':limit=max(1,limit//2)
                points=sample_pointcloud(msg,limit,transform)
                if points:self.clouds[topic]={'points':points,'age_s':age,'received':now}
            except Exception:return
        def age(self,stamp):
            return (self.get_clock().now().nanoseconds-stamp.sec*1000000000-stamp.nanosec)/1e9
        def tf(self,parent,child,stamp=None):
            return self.buffer.lookup_transform(parent,child,stamp or rclpy.time.Time())
        def snapshot(self):
            now=time.monotonic();checks=[];pose=scan=None
            if now-self.graph_checked>2:
                self.mapping={'running':any(name=='/slam_toolbox/save_map' for name,types in self.get_service_names_and_types())};self.graph_checked=now
            def check(key,label,ok,age=None,reason=None):
                row={'id':key,'label':label,'ok':bool(ok)}
                if key=='fusion':row['max_age_s']=1.5
                if age is not None:row['age_s']=age
                if reason:row['reason']=reason
                checks.append(row)
            fusion_age=None if self.fusion_received is None else now-self.fusion_received
            healthy=self.fusion and self.fusion.get('healthy') is True and not self.fusion.get('restart_required')
            check('fusion','编码器/IMU 融合',healthy and fresh(fusion_age,1.5),fusion_age,
                  '融合故障已锁存，需要维护恢复' if self.fusion and self.fusion.get('restart_required') else None)
            age=self.age(self.odom.header.stamp) if self.odom else None
            check('odom','融合里程计',self.odom and self.odom.header.frame_id==cfg['odom_frame'] and
                  self.odom.child_frame_id==cfg['base_frame'] and fresh(age),age)
            transforms={}
            for key,label,parent,child in [('odom_tf','odom → 底盘 TF',cfg['odom_frame'],cfg['base_frame']),
                                          ('localization','map → odom 定位',cfg['map_frame'],cfg['odom_frame'])]:
                try:
                    t=self.tf(parent,child);age=self.age(t.header.stamp);transforms[key]=t
                    check(key,label,fresh(age),age)
                except Exception:check(key,label,False,reason=label+'不可用')
            if all(fresh(self.age(t.header.stamp)) for t in transforms.values()) and len(transforms)==2 and healthy:
                try:
                    t=self.tf(cfg['map_frame'],cfg['base_frame']);p=t.transform.translation;q=t.transform.rotation
                    pose={'x_m':p.x,'y_m':p.y,'yaw_rad':yaw(q),'frame_id':cfg['map_frame'],'age_s':self.age(t.header.stamp)}
                except Exception:pass
            check('map','真实栅格地图',bool(self.map),reason=self.error)
            age=self.age(self.scan.header.stamp) if self.scan else None
            if self.scan and fresh(age):
                try:
                    t=self.tf(cfg['map_frame'],self.scan.header.frame_id,rclpy.time.Time.from_msg(self.scan.header.stamp))
                    stride=max(1,math.ceil(len(self.scan.ranges)/cfg['maximum_scan_points']));points=[]
                    for i in range(0,len(self.scan.ranges),stride):
                        distance=self.scan.ranges[i]
                        if math.isfinite(distance) and self.scan.range_min<=distance<=self.scan.range_max:
                            a=self.scan.angle_min+i*self.scan.angle_increment
                            points.append(project_xy(distance*math.cos(a),distance*math.sin(a),t.transform))
                    scan={'points':points,'frame_id':cfg['map_frame'],'age_s':age}
                except Exception:pass
            check('scan','双雷达二维扫描',scan is not None,age,
                  '扫描未更新或无法变换到地图坐标' if scan is None else None)
            value={'schema_version':1,'generated_mono_s':now,'map':self.map,'pose':pose,'scan':scan,
                   'checks':checks,'outline':self.outline,'bridge_error':self.error,'mapping':self.mapping}
            atomic(folder/'status.json',json.dumps(value,ensure_ascii=False,allow_nan=False).encode())
            available={t:v for t,v in self.clouds.items() if fresh(v['age_s']+now-v['received'],.75)}
            selected={'/points_merged':available['/points_merged']} if '/points_merged' in available else {t:v for t,v in available.items() if t!='/points_merged'}
            if selected:
                cloud={'generated_mono_s':now,'frame_id':cfg['base_frame'],'points':[p for v in selected.values() for p in v['points']],
                       'age_s':max(v['age_s']+now-v['received'] for v in selected.values()),'sources':list(selected),'outline':self.outline}
                atomic(folder/'cloud.json',json.dumps(cloud,allow_nan=False).encode())
            # Files are disposable, versioned cache resources; retain recent versions for in-flight requests.
            images=sorted(folder.glob('map-*.png'),key=lambda p:p.stat().st_mtime,reverse=True)
            for p in images[8:]:
                if not self.map or p.name!='map-'+self.map['version']+'.png':p.unlink(missing_ok=True)
    rclpy.init();node=View()
    try:rclpy.spin(node)
    except KeyboardInterrupt:pass
    finally:node.destroy_node();rclpy.try_shutdown()


if __name__=='__main__':main()
