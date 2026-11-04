"""Compare a copy of test05 against its web import using two real map_server nodes."""
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

import rclpy
from lifecycle_msgs.msg import Transition
from lifecycle_msgs.srv import ChangeState
from nav_msgs.msg import OccupancyGrid
from rclpy.qos import QoSProfile,ReliabilityPolicy,DurabilityPolicy

stage=Path(sys.argv[1]);sys.path.insert(0,str(stage/'app'))
from car_base.map_store import MapStore
from car_base.ros_map_import import import_ros_map
from car_base.navigation_data import map_resource,yaw

maps=stage/'maps';image=maps/'test05.pgm';yaml=maps/'test05.yaml'
before=[hashlib.sha256(f.read_bytes()).hexdigest() for f in (yaml,image)]
store=MapStore(stage/'db',maps);saved=import_ros_map(store,'test05.yaml','test05 副本','test05_import_01')
assert before==[hashlib.sha256(f.read_bytes()).hexdigest() for f in (yaml,image)]
logs=[];processes=[]
for name,topic,path in [('source_server','/map_source',str(yaml)),('import_server','/map_import',saved['files']['yaml'])]:
    log=(stage/(name+'.log')).open('w');logs.append(log)
    processes.append(subprocess.Popen(['/opt/ros/humble/lib/nav2_map_server/map_server','--ros-args','-r','__node:='+name,
                       '-r','/map:='+topic,'-p','yaml_filename:='+path],stdout=log,stderr=subprocess.STDOUT,env=os.environ.copy()))
rclpy.init();node=rclpy.create_node('real_map_import_check');received={}
qos=QoSProfile(depth=1,reliability=ReliabilityPolicy.RELIABLE,durability=DurabilityPolicy.TRANSIENT_LOCAL)
for key in ('source','import'):
    node.create_subscription(OccupancyGrid,'/map_'+key,lambda msg,k=key:received.__setitem__(k,msg),qos)
try:
    for name in ('source_server','import_server'):
        client=node.create_client(ChangeState,'/'+name+'/change_state')
        if not client.wait_for_service(timeout_sec=10):raise RuntimeError(name+' service unavailable')
        for transition in (Transition.TRANSITION_CONFIGURE,Transition.TRANSITION_ACTIVATE):
            req=ChangeState.Request();req.transition.id=transition;future=client.call_async(req)
            rclpy.spin_until_future_complete(node,future,timeout_sec=8)
            if not future.done() or not future.result().success:raise RuntimeError(name+' transition failed')
    deadline=time.monotonic()+8
    while len(received)<2 and time.monotonic()<deadline:rclpy.spin_once(node,timeout_sec=.1)
    assert len(received)==2
    def digest(msg):
        p=msg.info.origin
        result,_=map_resource(msg.info.width,msg.info.height,msg.info.resolution,[p.position.x,p.position.y,yaw(p.orientation)],msg.header.frame_id,msg.data)
        return result
    a,b=digest(received['source']),digest(received['import'])
    assert a['occupancy_digest']==b['occupancy_digest'] and a['width']==b['width'] and a['height']==b['height']
    assert a['origin']==b['origin'] and a['resolution_m']==b['resolution_m']
    print(json.dumps({'source_file':'test05.yaml','size':[a['width'],a['height']],'ros_grid_match':True,
      'source_files_unchanged':True,'domain':os.environ['ROS_DOMAIN_ID'],'motion_commands_sent':False}))
finally:
    node.destroy_node();rclpy.shutdown()
    for process in processes:
        if process.poll() is None:
            process.send_signal(signal.SIGINT)
            try:process.wait(timeout=5)
            except subprocess.TimeoutExpired:process.terminate();process.wait(timeout=5)
    for log in logs:log.close()
