#!/usr/bin/env python3
"""ROS-only reader. Never creates velocity publishers or motion clients."""
import argparse
import json
import hashlib
import math
import os
from pathlib import Path
import sys
import time

ROOT=Path(os.environ.get("H7_CAR_ROOT","/home/norco/car_controller"))
sys.path.insert(0,str(ROOT))
from car_base.navigation_data import (map_resource, project_xy, yaw, fresh, sample_scan_points,
                                      summarize_diagnostics,map_source_topics,select_map_source)



def map_signature(msg,reference):
    p=msg.info.origin
    return (reference,msg.header.frame_id,msg.info.width,msg.info.height,msg.info.resolution,
            p.position.x,p.position.y,p.orientation.x,p.orientation.y,p.orientation.z,p.orientation.w,
            hashlib.sha256(msg.data).digest())

def main():
    import rclpy
    from rclpy.node import Node
    from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy
    from nav_msgs.msg import OccupancyGrid, Odometry
    from sensor_msgs.msg import LaserScan
    from std_msgs.msg import String
    from diagnostic_msgs.msg import DiagnosticArray
    from lifecycle_msgs.srv import GetState
    from tf2_ros import Buffer, TransformListener
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config',type=Path,default=ROOT/'config/navigation_view.json')
    parser.add_argument('--cache-dir',type=Path)
    args=parser.parse_args()
    cfg=json.loads(args.config.read_text());folder=args.cache_dir or Path(cfg['cache_dir']);map_topics=map_source_topics(cfg)
    odom_source=cfg.get('odom_source','encoder_imu')
    if odom_source not in ('raw_encoder','encoder_imu'):raise ValueError('未知的里程计来源')
    folder.mkdir(parents=True,exist_ok=True,mode=0o750)
    sensor=QoSProfile(depth=1,reliability=ReliabilityPolicy.BEST_EFFORT)
    latched=QoSProfile(depth=1,reliability=ReliabilityPolicy.RELIABLE,durability=DurabilityPolicy.TRANSIENT_LOCAL)
    def atomic(path,data):
        tmp=path.with_suffix(path.suffix+'.new');tmp.write_bytes(data);tmp.replace(path)
    class View(Node):
        def __init__(self):
            super().__init__(os.environ.get('TULAY_NAVIGATION_NODE','tulay_navigation_view'))
            self.buffer=Buffer();self.listener=TransformListener(self.buffer,self)
            self.map=self.scan=self.odom=self.fusion=self.lidar_diagnostics=None
            self.input_receipts={};self.last_snapshot_mono=None
            self.fusion_received=None;self.error=None
            self.lidar_diagnostics_received=None;self.mapping={};self.graph_checked=0
            self.graph_publishers={};self.graph_nodes=[];self.actions={};self.lifecycle={};self.lifecycle_pending={};self.lifecycle_checked=0
            self.map_signatures={};self.map_subs={};self.map_sources={};self.map_values={};self.map_errors={};self.map_source=None
            self.outline=json.loads((ROOT/'config/chassis_outline.json').read_text())
            self.subs=[self.create_subscription(LaserScan,cfg['scan_topic'],lambda m:self.on_input('scan',m),sensor),
                       self.create_subscription(Odometry,cfg['odom_topic'],lambda m:self.on_input('odom',m),sensor),
                       self.create_subscription(String,cfg['fusion_status_topic'],self.on_fusion,sensor),
                       self.create_subscription(DiagnosticArray,cfg.get('lidar_diagnostics_topic','/h7_mapping/diagnostics'),self.on_lidar_diagnostics,sensor)]
            self.lifecycle_clients={name:self.create_client(GetState,'/'+name+'/get_state') for name in
                                    ('map_server','amcl','controller_server','planner_server','bt_navigator','velocity_smoother')}
            self.timer=self.create_timer(.10,self.snapshot)
        def on_input(self,name,msg):
            received=time.monotonic();previous=self.input_receipts.get(name,{})
            gap=None if 'received_mono_s' not in previous else received-previous['received_mono_s']
            self.input_receipts[name]={'received_mono_s':received,'received_wall_s':time.time(),
                'stamp_ns':msg.header.stamp.sec*1000000000+msg.header.stamp.nanosec,
                'receive_gap_s':gap,'max_receive_gap_s':max(previous.get('max_receive_gap_s',0.),gap or 0.),
                'count':previous.get('count',0)+1}
            setattr(self,name,msg)
        def on_map(self,msg,topic,reference):
            if self.map_sources.get(topic,{}).get('reference')!=reference:return
            try:
                p=msg.info.origin
                signature=map_signature(msg,reference)
                if self.map_signatures.get(topic)==signature:return
                meta,png=map_resource(msg.info.width,msg.info.height,msg.info.resolution,
                    [p.position.x,p.position.y,yaw(p.orientation)],msg.header.frame_id,msg.data)
                if meta['frame_id']!=cfg['map_frame']:raise ValueError('地图坐标系与配置不符')
                previous=self.map_values.get(topic)
                if not previous or previous['version']!=meta['version']:
                    atomic(folder/('map-'+meta['version']+'.png'),png)
                self.map_signatures[topic]=signature
                self.map_values[topic]=dict(meta,source_reference=reference,source_topic=topic);self.map_errors.pop(topic,None)
            except (ValueError,TypeError) as exc:self.map_errors[topic]=str(exc)
        def on_fusion(self,msg):
            try:self.fusion=json.loads(msg.data);self.fusion_received=time.monotonic()
            except (ValueError,TypeError):self.fusion=None
        def on_lidar_diagnostics(self,msg):
            try:self.lidar_diagnostics=summarize_diagnostics(msg)
            except (ValueError,TypeError,AttributeError):self.lidar_diagnostics={'statuses':[],'error':'雷达诊断消息格式无效'}
            self.lidar_diagnostics_received=time.monotonic()
        def inspect_graph(self,now):
            publishers={}
            for topic in dict.fromkeys([*map_topics,cfg['odom_topic'],cfg['scan_topic'],'/cmd_vel','/base_controller/status']):
                info=self.get_publishers_info_by_topic(topic)
                publishers[topic]=[{'node':v.node_name,'namespace':v.node_namespace,'type':v.topic_type,
                                     'gid':bytes(v.endpoint_gid).hex(),'durability':int(v.qos_profile.durability),
                                     'reliability':int(v.qos_profile.reliability)} for v in info]
            for topic in map_topics:
                source,_=select_map_source([topic],publishers,cfg['map_frame'])
                previous=self.map_sources.get(topic)
                if (source or {}).get('reference')!=(previous or {}).get('reference'):
                    self.map_values.pop(topic,None);self.map_errors.pop(topic,None)
                    old=self.map_subs.pop(topic,None)
                    if old is not None:self.destroy_subscription(old)
                    if source:
                        self.map_sources[topic]=source
                        offered=source['publisher']
                        qos=QoSProfile(depth=1,
                            reliability=ReliabilityPolicy.BEST_EFFORT if offered['reliability']==int(ReliabilityPolicy.BEST_EFFORT) else ReliabilityPolicy.RELIABLE,
                            durability=DurabilityPolicy.TRANSIENT_LOCAL if offered['durability']==int(DurabilityPolicy.TRANSIENT_LOCAL) else DurabilityPolicy.VOLATILE)
                        reference=source['reference']
                        self.map_subs[topic]=self.create_subscription(OccupancyGrid,topic,lambda m,t=topic,r=reference:self.on_map(m,t,r),qos)
                    else:self.map_sources.pop(topic,None)
                elif source:self.map_sources[topic]=source
            self.graph_publishers=publishers
            self.graph_nodes=[{'name':name,'namespace':namespace} for name,namespace in self.get_node_names_and_namespaces()]
            services={name for name,_ in self.get_service_names_and_types()}
            cartographer=any(n['name'] in ('h7_cartographer','cartographer_node') for n in self.graph_nodes)
            self.mapping={'running':'/slam_toolbox/save_map' in services or cartographer,
                          'engine':'cartographer' if cartographer else 'slam_toolbox' if '/slam_toolbox/save_map' in services else None}
            self.actions={name:all('/'+name+'/_action/'+suffix in services for suffix in ('send_goal','get_result','cancel_goal'))
                          for name in ('navigate_to_pose','compute_path_to_pose')}
            self.graph_checked=now
        def inspect_lifecycle(self,now):
            if now-self.lifecycle_checked<1:return
            self.lifecycle_checked=now
            active_names={n['name'] for n in self.graph_nodes}
            for name,client in self.lifecycle_clients.items():
                if name not in active_names:
                    self.lifecycle.pop(name,None)
                    entry=self.lifecycle_pending.pop(name,None)
                    if entry:entry[0].cancel()
                    continue
                entry=self.lifecycle_pending.get(name);pending=entry[0] if entry else None
                if pending is not None and pending.done():
                    try:
                        state=pending.result().current_state
                        self.lifecycle[name]={'id':int(state.id),'label':str(state.label),'received_mono_s':now}
                    except Exception:self.lifecycle.pop(name,None)
                    self.lifecycle_pending.pop(name,None);pending=None
                if not client.service_is_ready():
                    self.lifecycle.pop(name,None)
                    if pending is not None:pending.cancel();self.lifecycle_pending.pop(name,None)
                elif pending is not None and now-entry[1]>2:
                    pending.cancel();self.lifecycle_pending.pop(name,None);self.lifecycle.pop(name,None)
                elif pending is None:
                    self.lifecycle_pending[name]=(client.call_async(GetState.Request()),now)
            for name,value in list(self.lifecycle.items()):
                if now-value['received_mono_s']>3:self.lifecycle.pop(name,None)
        def age(self,stamp):
            return (self.get_clock().now().nanoseconds-stamp.sec*1000000000-stamp.nanosec)/1e9
        def tf(self,parent,child,stamp=None):
            return self.buffer.lookup_transform(parent,child,stamp or rclpy.time.Time())
        def snapshot(self):
            snapshot_started=time.monotonic();now=snapshot_started;checks=[];pose=scan=None
            if now-self.graph_checked>2:self.inspect_graph(now)
            self.inspect_lifecycle(now)
            # All message ages and the cache reference refer to the same instant.
            # Graph inspection may take time; account for it before sampling time.
            now=time.monotonic();reference_ros_ns=self.get_clock().now().nanoseconds
            timer_interval=None if self.last_snapshot_mono is None else now-self.last_snapshot_mono
            self.last_snapshot_mono=now
            def age_at_reference(stamp):
                return (reference_ros_ns-stamp.sec*1000000000-stamp.nanosec)/1e9
            self.map_source,source_error=select_map_source(map_topics,self.graph_publishers,cfg['map_frame'],self.map_values)
            self.map=self.map_values[self.map_source['topic']] if self.map_source else None
            self.error=None if self.map_source else next(iter(self.map_errors.values()),source_error)
            def check(key,label,ok,age=None,reason=None,optional=False):
                row={'id':key,'label':label,'ok':bool(ok)}
                if key=='fusion':row['max_age_s']=1.5
                if key=='lidar_diagnostics':row['max_age_s']=3.0
                if key=='localization':row['max_future_s']=.5
                if optional:row['optional']=True
                if age is not None:row['age_s']=age
                if reason:row['reason']=reason
                checks.append(row)
            fusion_age=None if self.fusion_received is None else now-self.fusion_received
            healthy=self.fusion and self.fusion.get('healthy') is True and not self.fusion.get('restart_required')
            fusion_ok=healthy and fresh(fusion_age,1.5)
            check('fusion','编码器/IMU 融合',fusion_ok,fusion_age,
                  '融合故障已锁存，需要维护恢复' if self.fusion and self.fusion.get('restart_required') else None,
                  optional=odom_source!='encoder_imu')
            lidar_age=None if self.lidar_diagnostics_received is None else now-self.lidar_diagnostics_received
            check('lidar_diagnostics','双雷达融合诊断',self.lidar_diagnostics is not None and fresh(lidar_age,3),lidar_age,optional=True)
            age=age_at_reference(self.odom.header.stamp) if self.odom else None
            odom_publishers=self.graph_publishers.get(cfg['odom_topic'],[])
            expected=cfg.get('odom_expected_node') if odom_source=='raw_encoder' else None
            source_ok=len(odom_publishers)==1 and (not expected or odom_publishers[0]['node']==expected)
            odom_ok=self.odom and self.odom.header.frame_id==cfg['odom_frame'] and self.odom.child_frame_id==cfg['base_frame'] and fresh(age) and source_ok
            check('odom','原始编码器里程计' if odom_source=='raw_encoder' else '融合里程计',odom_ok,age,
                  None if source_ok else '/odom 发布者数量或来源不符合配置')
            transforms={}
            for key,label,parent,child in [('odom_tf','odom → 底盘 TF',cfg['odom_frame'],cfg['base_frame']),
                                          ('localization','map → odom 定位',cfg['map_frame'],cfg['odom_frame'])]:
                try:
                    t=self.tf(parent,child);age=age_at_reference(t.header.stamp);transforms[key]=t
                    check(key,label,fresh(age,maximum_future=.5 if key=='localization' else .25),age)
                except Exception:check(key,label,False,reason=label+'不可用')
            transform_ok=len(transforms)==2 and fresh(age_at_reference(transforms['odom_tf'].header.stamp)) and fresh(age_at_reference(transforms['localization'].header.stamp),maximum_future=.5)
            if transform_ok and odom_ok and (odom_source=='raw_encoder' or fusion_ok):
                try:
                    t=self.tf(cfg['map_frame'],cfg['base_frame']);p=t.transform.translation;q=t.transform.rotation
                    pose={'x_m':p.x,'y_m':p.y,'yaw_rad':yaw(q),'frame_id':cfg['map_frame'],'age_s':age_at_reference(t.header.stamp)}
                except Exception:pass
            check('map','真实栅格地图',bool(self.map) and self.map_source is not None,reason=self.error)
            age=age_at_reference(self.scan.header.stamp) if self.scan else None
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
            scan_pubs=self.graph_publishers.get(cfg['scan_topic'],[])
            raw_scan_ok=self.scan is not None and fresh(age) and len(scan_pubs)==1
            check('scan','双雷达二维扫描',scan is not None and len(scan_pubs)==1,age,
                  '扫描未更新、发布者数量不为 1 或无法变换到地图坐标' if scan is None or len(scan_pubs)!=1 else None)
            value={'schema_version':1,'generated_mono_s':now,'map':self.map,'pose':pose,'scan':scan,
                   'checks':checks,'outline':self.outline,'bridge_error':self.error,'mapping':self.mapping,
                   'odom_source':odom_source,'publishers':self.graph_publishers,'actions':self.actions,'map_source':self.map_source,
                   'nodes':self.graph_nodes,'inputs':{'odom':{'ok':bool(odom_ok),'age_s':age_at_reference(self.odom.header.stamp) if self.odom else None},
                     'scan':{'ok':bool(raw_scan_ok),'age_s':age},'odom_tf':{'ok':bool('odom_tf' in transforms and fresh(age_at_reference(transforms['odom_tf'].header.stamp))),
                     'age_s':age_at_reference(transforms['odom_tf'].header.stamp) if 'odom_tf' in transforms else None}},
                   'lifecycle':{k:{'id':v['id'],'label':v['label'],'age_s':now-v['received_mono_s']} for k,v in self.lifecycle.items()},
                   'lidar_diagnostics':dict(self.lidar_diagnostics,age_s=lidar_age) if self.lidar_diagnostics else None}
            value['input_timing']={name:{**entry,'receive_age_s':now-entry['received_mono_s'],
                'header_age_s':(reference_ros_ns-entry['stamp_ns'])/1e9} for name,entry in self.input_receipts.items()}
            prepared=time.monotonic()
            value['snapshot_timing']={'reference_mono_s':now,'reference_ros_ns':reference_ros_ns,'prepared_mono_s':prepared,
                'build_duration_s':prepared-snapshot_started,'reference_to_prepare_s':prepared-now,
                'timer_interval_s':timer_interval,'target_period_s':.10}
            atomic(folder/'status.json',json.dumps(value,ensure_ascii=False,allow_nan=False).encode())
            if self.scan and fresh(age_at_reference(self.scan.header.stamp),.75):
                try:
                    transform=None if self.scan.header.frame_id==cfg['base_frame'] else self.tf(cfg['base_frame'],self.scan.header.frame_id,rclpy.time.Time.from_msg(self.scan.header.stamp)).transform
                    points=sample_scan_points(self.scan,cfg.get('maximum_cloud_points',2000),transform)
                    cloud={'generated_mono_s':now,'frame_id':cfg['base_frame'],'points':points,'age_s':age_at_reference(self.scan.header.stamp),
                           'sources':[cfg['scan_topic']],'kind':'laser_scan_2d','outline':self.outline,'beam_count':len(self.scan.ranges)}
                    atomic(folder/'cloud.json',json.dumps(cloud,allow_nan=False).encode())
                except Exception:pass
            # Files are disposable, versioned cache resources; retain recent versions for in-flight requests.
            images=sorted(folder.glob('map-*.png'),key=lambda p:p.stat().st_mtime,reverse=True)
            retained={'map-'+value['version']+'.png' for value in self.map_values.values()}
            for p in images[8:]:
                if p.name not in retained:p.unlink(missing_ok=True)
    rclpy.init();node=View()
    try:rclpy.spin(node)
    except KeyboardInterrupt:pass
    finally:node.destroy_node();rclpy.try_shutdown()


if __name__=='__main__':main()
