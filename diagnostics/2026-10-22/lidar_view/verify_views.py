"""Check managed RViz modes and graph contracts without publishing commands."""
import json
import os
from pathlib import Path
import subprocess
import time
import rclpy
from rclpy.qos import QoSProfile, DurabilityPolicy, ReliabilityPolicy
from visualization_msgs.msg import Marker

root=Path('/home/norco/car_controller')
rclpy.init(args=[])
node=rclpy.create_node('tulay_lidar_view_verifier')
results=[]
markers=[]
marker_sub=node.create_subscription(Marker,'/chassis/outline',markers.append,
    QoSProfile(depth=1,durability=DurabilityPolicy.TRANSIENT_LOCAL,
               reliability=ReliabilityPolicy.RELIABLE))
for mode in ('alignment','height','odom','overview'):
    logpath=Path.home()/'.cache/norco_car'/('lidar_view_'+mode+'.log')
    offset=logpath.stat().st_size if logpath.exists() else 0
    launch=subprocess.run(['/usr/bin/python3',str(root/'scripts/start_lidar_view.py'),mode,'--local'],
                          capture_output=True,text=True,timeout=15)
    if launch.returncode:
        results.append({'mode':mode,'passed':False,'error':launch.stderr});continue
    state=json.loads(launch.stdout)
    start=time.monotonic()
    while time.monotonic()-start<3:
        rclpy.spin_once(node,timeout_sec=.1)
    try:
        subs=dict(node.get_subscriber_names_and_types_by_node('tulay_lidar_view','/'))
        pubs=dict(node.get_publisher_names_and_types_by_node('tulay_lidar_view','/'))
    except Exception as error:
        results.append({'mode':mode,'passed':False,'error':str(error)});continue
    log=logpath.read_bytes()[offset:].decode(errors='replace')
    required={'/livox/points_116','/livox/points_197','/chassis/outline'}
    forbidden={'/cmd_vel','/goal_pose','/move_base_simple/goal','/initialpose','/clicked_point'}
    alive=Path('/proc')/str(state['pid'])/'cmdline'
    passed=(required.issubset(subs) and '/robot_description' not in subs and
            not forbidden.intersection(pubs) and alive.exists())
    results.append({'mode':mode,'passed':passed,'state':state,'subscriptions':subs,
                    'publishers':pubs,'current_startup_log':log,
                    'render_error':any(x in log for x in ('[ERROR]','OGRE EXCEPTION','Failed to load'))})
outline={}
if markers:
    m=markers[-1]
    outline={'type':m.type,'frame':m.header.frame_id,'frame_locked':m.frame_locked,
        'points':[[p.x,p.y,p.z] for p in m.points],
        'length_m':max(p.x for p in m.points)-min(p.x for p in m.points),
        'width_m':max(p.y for p in m.points)-min(p.y for p in m.points)}
    outline['passed']=(m.type==Marker.LINE_STRIP and m.frame_locked and len(m.points)==5 and
        m.points[0]==m.points[-1] and m.header.frame_id=='base_footprint' and
        abs(outline['length_m']-.67836465)<1e-8 and abs(outline['width_m']-.54)<1e-8)
print(json.dumps({'views':results,'outline':outline,'passed':len(results)==4 and
    outline.get('passed',False) and all(r['passed'] and not r.get('render_error',False)
                                      for r in results)},indent=2))
node.destroy_node()
rclpy.shutdown()
