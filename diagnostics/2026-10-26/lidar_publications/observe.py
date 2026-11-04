"""Read-only graph and lidar publication observer for the running robot."""
import json,math,os,time
from pathlib import Path
profile=Path('/home/norco/car_controller/config/lidar_fastdds.xml')
if profile.is_file():os.environ['FASTRTPS_DEFAULT_PROFILES_FILE']=str(profile)
import rclpy
from rclpy.qos import QoSProfile,ReliabilityPolicy,DurabilityPolicy
from sensor_msgs.msg import PointCloud2,Imu,LaserScan
from nav_msgs.msg import OccupancyGrid,Odometry
from std_msgs.msg import String
from geometry_msgs.msg import PoseWithCovarianceStamped

rclpy.init();node=rclpy.create_node('tulay_lidar_publication_observer')
primary={'livox_lidar_publisher','lidar_frame_bridge_v3','dual_lidar_fusion','pointcloud_to_laserscan'}
downstream={'slam_toolbox','encoder_imu_io','encoder_imu_ekf'}
subscriptions=[];messages={};publications={}
classes={'sensor_msgs/msg/PointCloud2':PointCloud2,'sensor_msgs/msg/Imu':Imu,'sensor_msgs/msg/LaserScan':LaserScan,
 'nav_msgs/msg/OccupancyGrid':OccupancyGrid,'nav_msgs/msg/Odometry':Odometry,
 'std_msgs/msg/String':String,'geometry_msgs/msg/PoseWithCovarianceStamped':PoseWithCovarianceStamped}
def receive(topic,msg):
 now=time.monotonic();entry=messages.setdefault(topic,{'count':0,'first':now});entry['count']+=1;entry['last']=now
 if hasattr(msg,'header'):
  entry['frame_id']=msg.header.frame_id;entry['stamp']=msg.header.stamp.sec+msg.header.stamp.nanosec*1e-9
 if isinstance(msg,PointCloud2):entry.update(points=msg.width*msg.height,fields=[field.name for field in msg.fields],bytes=len(msg.data))
 elif isinstance(msg,Imu):entry['orientation_covariance_first']=msg.orientation_covariance[0]
 elif isinstance(msg,LaserScan):entry.update(rays=len(msg.ranges),finite_rays=sum(math.isfinite(v) for v in msg.ranges),range_min=msg.range_min,range_max=msg.range_max,angle_min=msg.angle_min,angle_max=msg.angle_max)
 elif isinstance(msg,OccupancyGrid):entry.update(width=msg.info.width,height=msg.info.height,resolution_m=msg.info.resolution)
 elif isinstance(msg,Odometry):entry['child_frame_id']=msg.child_frame_id
 elif isinstance(msg,String):
  try:
   value=json.loads(msg.data)
   if isinstance(value,dict):entry['summary']={k:value[k] for k in ('healthy','restart_required','wheel_age_s','imu_age_s','output_topic','publish_tf') if k in value}
  except ValueError:pass
try:
 start=time.monotonic()
 while time.monotonic()-start<1.5:rclpy.spin_once(node,timeout_sec=.05)
 graph=dict(node.get_topic_names_and_types())
 for topic,types in sorted(graph.items()):
  if topic in ('/parameter_events','/rosout'):continue
  publishers=node.get_publishers_info_by_topic(topic)
  matching=[p for p in publishers if p.node_name in primary|downstream]
  if not matching:continue
  publications[topic]={'types':types,'publishers':[{'node':(p.node_namespace.rstrip('/')+'/'+p.node_name),'qos':{'reliability':p.qos_profile.reliability.name,'durability':p.qos_profile.durability.name,'depth':p.qos_profile.depth}} for p in matching],
   'category':'sensor_and_processing' if any(p.node_name in primary for p in matching) else 'downstream'}
  kind=next((classes[t] for t in types if t in classes),None)
  if kind is None:continue
  durability=publishers[0].qos_profile.durability
  qos=QoSProfile(depth=2,reliability=ReliabilityPolicy.BEST_EFFORT,durability=durability)
  subscriptions.append(node.create_subscription(kind,topic,lambda msg,t=topic:receive(t,msg),qos))
 sample_start=time.monotonic()
 while time.monotonic()-sample_start<8:rclpy.spin_once(node,timeout_sec=.05)
 ros_now=node.get_clock().now().nanoseconds*1e-9
 for topic,entry in messages.items():
  span=entry.pop('last')-entry.pop('first');entry['hz']=round((entry['count']-1)/span,2) if span>0 else 0
  if 'stamp' in entry:entry['age_s']=round(ros_now-entry.pop('stamp'),3)
  publications[topic]['sample']=entry
 result={'observed_at':time.time(),'duration_s':round(time.monotonic()-sample_start,3),'read_only':True,'observer_dds_profile':str(profile) if profile.is_file() else None,
 'nodes':[{'name':name,'namespace':namespace} for name,namespace in node.get_node_names_and_namespaces() if name in primary|downstream],
 'publications':publications}
 print(json.dumps(result,ensure_ascii=False))
finally:node.destroy_node();rclpy.shutdown()
