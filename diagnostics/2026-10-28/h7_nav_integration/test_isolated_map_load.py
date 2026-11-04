"""Check MapStore YAML/PGM semantics against the installed Humble map_server."""
import json
import math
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
from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy

stage=Path(sys.argv[1]);app=stage/'app';sys.path.insert(0,str(app))
from car_base.h7_gateway_core import resolve_map,ros_map_matches
from car_base.map_store import MapStore
from car_base.navigation_data import map_resource,yaw

store=MapStore(stage/'db',stage/'maps')
meta,png=map_resource(3,2,.05,[1.2,-.7,math.pi/2],'map',[0,100,-1,50,0,100])
saved=store.save_snapshot('isolated',meta,png,'isolated_map_123');expected=resolve_map(store,saved['id'],1)
log=(stage/'map_server.log').open('w')
process=subprocess.Popen(['/opt/ros/humble/lib/nav2_map_server/map_server','--ros-args','-r','__node:=map_server',
                          '-p','yaml_filename:='+expected['yaml_path']],stdout=log,stderr=subprocess.STDOUT,env=os.environ.copy())
rclpy.init();node=rclpy.create_node('map_validation_client');maps=[]
qos=QoSProfile(depth=1,reliability=ReliabilityPolicy.RELIABLE,durability=DurabilityPolicy.TRANSIENT_LOCAL)
node.create_subscription(OccupancyGrid,'/map',lambda msg:maps.append(msg),qos)
client=node.create_client(ChangeState,'/map_server/change_state')
try:
    if not client.wait_for_service(timeout_sec=10):raise RuntimeError('map_server lifecycle service unavailable')
    for transition in (Transition.TRANSITION_CONFIGURE,Transition.TRANSITION_ACTIVATE):
        req=ChangeState.Request();req.transition.id=transition;future=client.call_async(req)
        rclpy.spin_until_future_complete(node,future,timeout_sec=8)
        if not future.done() or not future.result().success:raise RuntimeError('map_server lifecycle transition failed')
    deadline=time.monotonic()+8
    while not maps and time.monotonic()<deadline:rclpy.spin_once(node,timeout_sec=.1)
    if not maps:raise RuntimeError('map_server did not publish the loaded map')
    msg=maps[-1];p=msg.info.origin
    actual,_=map_resource(msg.info.width,msg.info.height,msg.info.resolution,[p.position.x,p.position.y,yaw(p.orientation)],msg.header.frame_id,msg.data)
    result={'expected_grid_digest':expected['expected_grid_digest'],'actual_grid_digest':actual['occupancy_digest'],
            'expected_origin':meta['origin'],'actual_origin':actual['origin'],
            'expected_resolution':meta['resolution_m'],'actual_resolution':actual['resolution_m'],
            'loaded_cells':list(msg.data),'semantic_match':ros_map_matches(expected,actual),
            'domain':os.environ.get('ROS_DOMAIN_ID'),'motion_commands_sent':False}
    assert result['semantic_match']
    (stage/'map_load_result.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result))
finally:
    node.destroy_node();rclpy.shutdown()
    if process.poll() is None:
        process.send_signal(signal.SIGINT)
        try:process.wait(timeout=5)
        except subprocess.TimeoutExpired:process.terminate();process.wait(timeout=5)
    log.close()
