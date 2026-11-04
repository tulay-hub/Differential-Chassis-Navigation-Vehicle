"""Exercise the real ROS view bridge in an isolated domain with synthetic inputs."""
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

import rclpy
from rclpy.duration import Duration
from rclpy.executors import SingleThreadedExecutor
from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy
from geometry_msgs.msg import TransformStamped
from lifecycle_msgs.srv import GetState
from nav_msgs.msg import OccupancyGrid, Odometry
from sensor_msgs.msg import LaserScan
from diagnostic_msgs.msg import DiagnosticArray,DiagnosticStatus
from tf2_ros import TransformBroadcaster

stage=Path(sys.argv[1]);app=stage/'app';cache=stage/'cache';cache.mkdir(exist_ok=True)
sys.path.insert(0,str(app))
from car_base.navigation_data import NavigationCache

rclpy.init();executor=SingleThreadedExecutor()
odom_node=rclpy.create_node('raw_encoder_odom');scan_node=rclpy.create_node('synthetic_scan')
tf_node=rclpy.create_node('synthetic_tf');map_node=rclpy.create_node('map_server')
for node in (odom_node,scan_node,tf_node,map_node):executor.add_node(node)
reliable=QoSProfile(depth=1,reliability=ReliabilityPolicy.RELIABLE,durability=DurabilityPolicy.TRANSIENT_LOCAL)
sensor=QoSProfile(depth=1,reliability=ReliabilityPolicy.BEST_EFFORT)
odom_pub=odom_node.create_publisher(Odometry,'/odom',sensor)
scan_pub=scan_node.create_publisher(LaserScan,'/scan_merged',sensor)
map_pub=map_node.create_publisher(OccupancyGrid,'/map',reliable)
diagnostic_pub=scan_node.create_publisher(DiagnosticArray,'/h7_mapping/diagnostics',sensor)
tf=TransformBroadcaster(tf_node)
def lifecycle(req,res):res.current_state.id=3;res.current_state.label='active';return res
map_node.create_service(GetState,'/map_server/get_state',lifecycle)
grid=OccupancyGrid();grid.header.frame_id='map';grid.info.width=12;grid.info.height=12;grid.info.resolution=.05
grid.info.origin.orientation.w=1.0;grid.data=[0]*144;grid.data[0]=100
env=os.environ.copy();env['TULAY_NAVIGATION_NODE']='tulay_view_isolated'
log=(stage/'view.log').open('w')
process=subprocess.Popen(['/usr/bin/python3','-B',str(app/'scripts/navigation_view_bridge.py'),
                          '--config',str(app/'config/navigation_view.json'),'--cache-dir',str(cache)],
                         env=env,stdout=log,stderr=subprocess.STDOUT)
duplicate=None;silent=None;result={}

def produce():
    now=odom_node.get_clock().now();stamp=now.to_msg()
    odom=Odometry();odom.header.frame_id='odom';odom.header.stamp=stamp;odom.child_frame_id='base_footprint'
    odom.pose.pose.orientation.w=1.0;odom_pub.publish(odom)
    scan=LaserScan();scan.header.frame_id='base_footprint';scan.header.stamp=stamp
    scan.angle_min=-math.pi;scan.angle_increment=2*math.pi/720;scan.range_min=.5;scan.range_max=20.0;scan.ranges=[1.0]*720;scan_pub.publish(scan)
    diagnostic=DiagnosticArray();diagnostic.header.stamp=stamp
    item=DiagnosticStatus();item.name='synthetic_lidar';item.level=b'\x01';item.message='warning';diagnostic.status=[item];diagnostic_pub.publish(diagnostic)
    a=TransformStamped();a.header.frame_id='odom';a.child_frame_id='base_footprint';a.header.stamp=stamp;a.transform.rotation.w=1.0
    b=TransformStamped();b.header.frame_id='map';b.child_frame_id='odom';b.header.stamp=(now+Duration(seconds=.3)).to_msg();b.transform.rotation.w=1.0
    tf.sendTransform([a,b]);grid.header.stamp=stamp;map_pub.publish(grid)
    executor.spin_once(timeout_sec=.01)

def wait_for(predicate,seconds=12):
    deadline=time.monotonic()+seconds;last=None
    while time.monotonic()<deadline:
        if process.poll() is not None:raise RuntimeError('bridge exited early; see view.log')
        produce();last=NavigationCache(cache).snapshot()
        if predicate(last):return last
        time.sleep(.08)
    raise AssertionError('condition failed: '+json.dumps(last,ensure_ascii=False))

try:
    first=wait_for(lambda v:v['data_ready'] and v.get('lifecycle',{}).get('map_server',{}).get('id')==3 and v.get('lidar_diagnostics',{}).get('statuses'))
    assert first['lidar_diagnostics']['statuses'][0]['level']==1;result['humble_byte_diagnostic_level']=True
    assert first['odom_source']=='raw_encoder' and not first['navigation_ready']
    assert next(row for row in first['checks'] if row['id']=='fusion')['optional']
    old_version=first['map']['version'];first_reference=first['map']['source_reference'];result['raw_encoder_without_imu_fusion']=True
    executor.remove_node(map_node);map_node.destroy_node()
    map_node=rclpy.create_node('h7_cartographer_grid',namespace='/cartographer');executor.add_node(map_node)
    map_pub=map_node.create_publisher(OccupancyGrid,'/cartographer/map',reliable)
    silent=rclpy.create_node('silent_primary_map');executor.add_node(silent)
    silent.create_publisher(OccupancyGrid,'/map',reliable)
    fallback=wait_for(lambda v:v['data_ready'] and v.get('map',{}).get('source_topic')=='/cartographer/map')
    assert fallback['map']['source_reference']!=first_reference
    reference=fallback['map']['source_reference'];version=fallback['map']['version'];grid.data[2]=100
    updated=wait_for(lambda v:v['data_ready'] and v.get('map',{}).get('version')!=version)
    assert updated['map']['source_reference']==reference
    result.update(cartographer_fallback_with_silent_primary=True,content_updates_keep_coordinate_reference=True)
    old_version=updated['map']['version']
    result['future_map_tf_age_s']=next(row['age_s'] for row in first['checks'] if row['id']=='localization')
    duplicate=rclpy.create_node('duplicate_odom');executor.add_node(duplicate)
    duplicate.create_publisher(Odometry,'/odom',sensor)
    wait_for(lambda v:len(v.get('publishers',{}).get('/odom',[]))==2 and not v['data_ready'])
    result['duplicate_odom_blocked']=True
    executor.remove_node(duplicate);duplicate.destroy_node();duplicate=None
    wait_for(lambda v:len(v.get('publishers',{}).get('/odom',[]))==1 and v['data_ready'])
    executor.remove_node(map_node);map_node.destroy_node()
    executor.remove_node(silent);silent.destroy_node();silent=None
    map_node=rclpy.create_node('replacement_map_source');executor.add_node(map_node)
    map_pub=map_node.create_publisher(OccupancyGrid,'/map',reliable);grid.data[1]=100
    changed=wait_for(lambda v:len(v.get('publishers',{}).get('/map',[]))==1 and
        v['publishers']['/map'][0]['node']=='replacement_map_source' and v.get('map') and
        v['map']['version']!=old_version and v['data_ready'] and 'map_server' not in v['lifecycle'])
    assert changed['publishers']['/map'][0]['node']=='replacement_map_source'
    assert changed['lifecycle'].get('map_server') is None
    result.update(map_publisher_replacement=True,lifecycle_cleared=True,
                  nav_action_available=changed['actions'].get('navigate_to_pose',False),
                  sensor_publishers=[p['node'] for p in changed['publishers']['/scan_merged']],
                  isolated_domain=os.environ.get('ROS_DOMAIN_ID'),real_hardware_used=False,motion_commands_sent=False)
    (stage/'isolated_view_result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(result,ensure_ascii=False))
finally:
    if duplicate is not None:executor.remove_node(duplicate);duplicate.destroy_node()
    if silent is not None:executor.remove_node(silent);silent.destroy_node()
    for node in (odom_node,scan_node,tf_node,map_node):executor.remove_node(node);node.destroy_node()
    executor.shutdown();rclpy.shutdown()
    if process.poll() is None:
        process.send_signal(signal.SIGINT)
        try:process.wait(timeout=6)
        except subprocess.TimeoutExpired:process.terminate();process.wait(timeout=5)
    log.close()
