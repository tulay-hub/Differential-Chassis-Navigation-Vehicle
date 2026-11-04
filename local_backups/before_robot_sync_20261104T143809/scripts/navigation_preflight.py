#!/usr/bin/env python3
"""Read-only ROS navigation acceptance snapshot. Never publishes motion commands."""
import argparse
import json
import os
from pathlib import Path
import sys
import time


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seconds',type=float,default=6)
    parser.add_argument('--config',type=Path,default=Path(__file__).resolve().parents[1]/'config/base_controller.json')
    parser.add_argument('--output',type=Path)
    parser.add_argument('--dds-profile',type=Path,help='仅用于本次观察进程的 Fast DDS 配置')
    args=parser.parse_args()
    if not 3<=args.seconds<=30:parser.error('--seconds must be 3..30')
    if args.dds_profile:
        if not args.dds_profile.is_file():parser.error('DDS profile does not exist')
        os.environ['FASTRTPS_DEFAULT_PROFILES_FILE']=str(args.dds_profile.resolve())
    try:
        import rclpy
        from rclpy.qos import QoSProfile,ReliabilityPolicy,DurabilityPolicy,qos_profile_sensor_data
        from ament_index_python.packages import get_package_prefix,PackageNotFoundError
        from nav_msgs.msg import Odometry,OccupancyGrid
        from sensor_msgs.msg import PointCloud2,Imu,LaserScan
        from tf2_msgs.msg import TFMessage
        from std_msgs.msg import String
    except ImportError:
        parser.error('请先 source /opt/ros/humble/setup.bash，并使用 /usr/bin/python3')
    cfg=json.loads(args.config.read_text())
    rclpy.init(args=[]);node=rclpy.create_node('tulay_navigation_preflight')
    observations={};edges={};subscriptions=[]
    def receive(topic,msg):
        now=time.monotonic();entry=observations.setdefault(topic,{'count':0,'first':now})
        entry['count']+=1;entry['last']=now
        if hasattr(msg,'header'):
            entry['frame_id']=msg.header.frame_id
            entry['stamp_s']=msg.header.stamp.sec+msg.header.stamp.nanosec*1e-9
        if isinstance(msg,Odometry):entry['child_frame_id']=msg.child_frame_id
        if isinstance(msg,PointCloud2):entry.update(points=msg.width*msg.height,xyz_fields=all(k in {f.name for f in msg.fields} for k in ('x','y','z')))
        if isinstance(msg,LaserScan):entry['rays']=len(msg.ranges)
        if isinstance(msg,OccupancyGrid):entry.update(width=msg.info.width,height=msg.info.height,resolution=msg.info.resolution)
        if isinstance(msg,String):
            try:
                value=json.loads(msg.data)
                entry['fusion_status']={key:value.get(key) for key in ('healthy','restart_required','wheel_age_s','imu_age_s','output_topic','publish_tf')}
            except (ValueError,AttributeError):entry['parse_error']=True
        if isinstance(msg,TFMessage):
            for tf in msg.transforms:
                parent,child=tf.header.frame_id.lstrip('/'),tf.child_frame_id.lstrip('/')
                edge=edges.setdefault((parent,child),{'topic':topic})
                edge['stamp_s']=tf.header.stamp.sec+tf.header.stamp.nanosec*1e-9
    def subscribe(topic,kind,qos):
        subscriptions.append(node.create_subscription(kind,topic,lambda msg,t=topic:receive(t,msg),qos))
    try:
        subscribe('/tf',TFMessage,qos_profile_sensor_data)
        subscribe('/tf_static',TFMessage,QoSProfile(depth=100,durability=DurabilityPolicy.TRANSIENT_LOCAL,reliability=ReliabilityPolicy.RELIABLE))
        start=time.monotonic()
        while time.monotonic()-start<1:rclpy.spin_once(node,timeout_sec=.05)
        graph=dict(node.get_topic_names_and_types())
        kinds={'nav_msgs/msg/Odometry':Odometry,'sensor_msgs/msg/LaserScan':LaserScan,'nav_msgs/msg/OccupancyGrid':OccupancyGrid}
        cloud_topics=[]
        for topic,types in sorted(graph.items()):
            kind=next((kinds[t] for t in types if t in kinds),None)
            if kind:
                qos=QoSProfile(depth=1,durability=DurabilityPolicy.TRANSIENT_LOCAL,reliability=ReliabilityPolicy.RELIABLE) if kind is OccupancyGrid else qos_profile_sensor_data
                subscribe(topic,kind,qos)
            if 'sensor_msgs/msg/PointCloud2' in types and not topic.startswith('/livox/lidar_192_'):
                cloud_topics.append(topic)
        selected=list(dict.fromkeys(['/livox/points_116','/livox/points_197']+cloud_topics))[:4]
        for topic in selected:subscribe(topic,PointCloud2,qos_profile_sensor_data)
        subscribe('/livox/imu_192_168_1_116',Imu,qos_profile_sensor_data)
        subscribe('/fusion/status',String,10)
        sample_start=time.monotonic()
        while time.monotonic()-sample_start<args.seconds:rclpy.spin_once(node,timeout_sec=.05)
        ros_now=node.get_clock().now().nanoseconds*1e-9
        for topic,entry in observations.items():
            span=entry.pop('last')-entry.pop('first')
            entry['hz']=round((entry['count']-1)/span,2) if span>0 else 0
            if 'stamp_s' in entry:entry['age_s']=round(ros_now-entry.pop('stamp_s'),3)
            entry['publishers']=[p.node_name for p in node.get_publishers_info_by_topic(topic)]
        base=cfg['navigation']['base_frame'];odom_frame=cfg['navigation']['odom_frame']
        def fresh(entry):return entry.get('count',0)>=3 and -.05<=entry.get('age_s',999)<=.5
        def reaches(target):
            visited={base};front=[base]
            while front:
                parent=front.pop()
                for a,b in edges:
                    if a==parent and b not in visited:visited.add(b);front.append(b)
            return target.lstrip('/') in visited
        odoms={t:o for t,o in observations.items() if 'child_frame_id' in o and o['frame_id']==odom_frame and o['child_frame_id']==base}
        clouds={t:observations.get(t,{}) for t in selected}
        active_clouds={t:o for t,o in clouds.items() if fresh(o) and o.get('points',0)>0 and o.get('xyz_fields')}
        scans={t:o for t,o in observations.items() if 'rays' in o and fresh(o) and o['rays']>0}
        nodes=sorted(name for name,namespace in node.get_node_names_and_namespaces() if name!='tulay_navigation_preflight')
        packages={}
        for name in ('nav2_bringup','nav2_collision_monitor','slam_toolbox','robot_localization','pointcloud_to_laserscan'):
            try:packages[name]=get_package_prefix(name)
            except PackageNotFoundError:packages[name]=None
        tf=edges.get((odom_frame,base),{})
        checks=[
          {'id':'fusion_health','label':'融合输出健康','ok':observations.get('/fusion/status',{}).get('fusion_status',{}).get('healthy')},
          {'id':'odometry','label':'底盘里程计数据','ok':any(fresh(o) and o['hz']>=5 for o in odoms.values())},
          {'id':'odom_tf','label':'odom → 底盘 TF 新鲜且父节点唯一','ok':sum(child==base for parent,child in edges)==1 and -.05<=ros_now-tf.get('stamp_s',0)<=.5},
          {'id':'tf_authority','label':'每条 TF 的发布者独占性','ok':None,'note':'当前 Humble 回调没有逐消息来源信息，需结合运行配置核验'},
          {'id':'both_lidars','label':'两台雷达有效点云','ok':all(t in active_clouds for t in ('/livox/points_116','/livox/points_197'))},
          {'id':'sensor_tf','label':'点云可连接到底盘 TF','ok':bool(active_clouds) and all(reaches(o['frame_id']) for o in active_clouds.values())},
          {'id':'geometry_calibration','label':'轮径和轮距落地标定','ok':bool(cfg['geometry'].get('geometry_ground_calibrated'))},
          {'id':'scan','label':'供 2D 建图使用的有效 LaserScan','ok':bool(scans)},
          {'id':'localization','label':'map → odom 定位变换','ok':('map',odom_frame) in edges and -.05<=ros_now-edges[('map',odom_frame)]['stamp_s']<=.5},
          {'id':'nav2','label':'Nav2 规划与控制节点','ok':all(any(n==wanted for n in nodes) for wanted in ('planner_server','controller_server','bt_navigator'))},
          {'id':'collision_monitor','label':'障碍停车监视节点','ok':any('collision_monitor' in n for n in nodes)}]
        result={'observed_at':time.time(),'duration_s':round(time.monotonic()-sample_start,2),'read_only':True,
          'dds_profile':str(args.dds_profile) if args.dds_profile else None,
          'ready_for_navigation':all(c['ok'] for c in checks),'checks':checks,'packages':packages,'nodes':nodes,
          'topics':observations,'odometry_topics':sorted(odoms),'scan_topics':sorted(scans),
          'tf_edges':[{'parent':a,'child':b,'topic':e['topic']} for (a,b),e in sorted(edges.items())],
          'tf_topic_publishers':{topic:[p.node_name for p in node.get_publishers_info_by_topic(topic)] for topic in ('/tf','/tf_static')},
          'cmd_vel_publishers':[p.node_name for p in node.get_publishers_info_by_topic(cfg['navigation']['cmd_vel_topic'])],
          'limitations':['本检查不验证传感器实际安装外参精度、急停回路、制动距离或避障效果','节点存在不代表生命周期已激活或运动安全验收通过']}
        text=json.dumps(result,ensure_ascii=False,indent=2)
        if args.output:
            args.output.parent.mkdir(parents=True,exist_ok=True);temp=args.output.with_suffix('.new');temp.write_text(text+'\n');temp.replace(args.output)
        print(text)
    finally:
        node.destroy_node();rclpy.shutdown()


if __name__=='__main__':main()
