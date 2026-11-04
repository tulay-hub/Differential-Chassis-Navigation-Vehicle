"""Real Humble Nav2 processes with synthetic static odometry in a private domain."""
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time

import rclpy
from rclpy.executors import MultiThreadedExecutor
from geometry_msgs.msg import TransformStamped,Twist
from nav_msgs.msg import Odometry
from lifecycle_msgs.srv import ChangeState,GetState
from tf2_ros import TransformBroadcaster,StaticTransformBroadcaster
import yaml

assert os.environ.get('ROS_LOCALHOST_ONLY')=='1' and int(os.environ['ROS_DOMAIN_ID'])!=0
stage=Path(sys.argv[1]);app=stage/'app';sys.path.insert(0,str(app))
from car_base.h7_ros_adapter import H7RosAdapter as RosAdapter

size=200;resolution=.05;origin=-5.;pixels=bytearray([255]*(size*size))
for row in range(size):
    y=origin+(size-1-row+.5)*resolution
    for col in range(size):
        x=origin+(col+.5)*resolution
        if .8<=x<=1.0 and -.6<=y<=.6:pixels[row*size+col]=0
(stage/'obstacle.pgm').write_bytes(b'P5\n200 200\n255\n'+pixels)
map_path=stage/'obstacle.yaml';map_path.write_text(yaml.safe_dump({'image':'obstacle.pgm','resolution':resolution,'origin':[origin,origin,0.],
    'negate':0,'occupied_thresh':.65,'free_thresh':.196}))
fixed=stage/'fixed.xml';fixed.write_text('<root main_tree_to_execute="MainTree"><BehaviorTree ID="MainTree"><PipelineSequence><RateController hz="1.0"><ComputePathToPose goal="{goal}" path="{path}" planner_id="GridBased"/></RateController><FollowPath path="{path}" controller_id="FollowPath" goal_checker_id="goal_checker"/></PipelineSequence></BehaviorTree></root>')
through=stage/'through.xml';through.write_text(fixed.read_text().replace('ComputePathToPose goal="{goal}"','ComputePathThroughPoses goals="{goals}"'))
params=yaml.safe_load((stage/'navigation.yaml').read_text());params['map_server']={'ros__parameters':{'use_sim_time':False,'yaml_filename':str(map_path),'frame_id':'map'}}
params['bt_navigator']['ros__parameters'].update(default_nav_to_pose_bt_xml=str(fixed),default_nav_through_poses_bt_xml=str(through))
param_file=stage/'test_params.yaml';param_file.write_text(yaml.safe_dump(params))
log=(stage/'nav2_nodes.log').open('w');processes=[];rclpy.init();state=rclpy.create_node('isolated_static_chassis');adapter=RosAdapter()
executor=MultiThreadedExecutor(num_threads=3);executor.add_node(state);executor.add_node(adapter)
odom_pub=state.create_publisher(Odometry,'/odom',10);tf=TransformBroadcaster(state);static_tf=StaticTransformBroadcaster(state)
root=TransformStamped();root.header.frame_id='map';root.child_frame_id='odom';root.header.stamp=state.get_clock().now().to_msg();root.transform.rotation.w=1.;static_tf.sendTransform(root)
commands=[]
state.create_subscription(Twist,'/cmd_vel_nav',lambda msg:commands.append((time.monotonic(),msg.linear.x,msg.angular.z)),10)
def produce():
    stamp=state.get_clock().now().to_msg();odom=Odometry();odom.header.frame_id='odom';odom.child_frame_id='base_footprint';odom.header.stamp=stamp;odom.pose.pose.orientation.w=1.;odom_pub.publish(odom)
    t=TransformStamped();t.header.frame_id='odom';t.child_frame_id='base_footprint';t.header.stamp=stamp;t.transform.rotation.w=1.;tf.sendTransform(t)
timer=state.create_timer(.04,produce);thread=threading.Thread(target=executor.spin,daemon=True);thread.start()
def future_value(future,seconds=20):
    end=time.monotonic()+seconds
    while not future.done():
        if time.monotonic()>end:raise TimeoutError('isolated ROS future timeout')
        time.sleep(.02)
    return future.result()
def service(client,request,seconds=20):
    if not client.wait_for_service(timeout_sec=seconds):raise RuntimeError('isolated service unavailable: '+client.srv_name)
    return future_value(client.call_async(request),seconds)
def lifecycle(name,transition):
    client=state.create_client(ChangeState,'/'+name+'/change_state');request=ChangeState.Request();request.transition.id=transition
    if not service(client,request).success:raise RuntimeError('lifecycle transition rejected: '+name+' '+str(transition))
    state.destroy_client(client)
def start(package,executable,name,remaps=()):
    command=['ros2','run',package,executable,'--ros-args','-r','__node:='+name,'--params-file',str(param_file)]
    for source,target in remaps:command.extend(['-r',source+':='+target])
    processes.append(subprocess.Popen(command,stdout=log,stderr=subprocess.STDOUT,start_new_session=True))
result={}
try:
    start('nav2_map_server','map_server','map_server')
    start('nav2_planner','planner_server','planner_server')
    start('nav2_controller','controller_server','controller_server',[('cmd_vel','/cmd_vel_nav')])
    start('nav2_velocity_smoother','velocity_smoother','velocity_smoother',[('cmd_vel','/cmd_vel_nav'),('cmd_vel_smoothed','/cmd_vel')])
    start('nav2_bt_navigator','bt_navigator','bt_navigator')
    for name in ['map_server','planner_server','controller_server','velocity_smoother','bt_navigator']:
        lifecycle(name,1);lifecycle(name,3)
    time.sleep(1.2)
    if any(p.poll() is not None for p in processes):raise RuntimeError('isolated Nav2 node exited')
    path=adapter.preview({'x_m':2.,'y_m':0.,'yaw_rad':None,'planning_yaw_rad':0.})['points']
    assert len(path)>10 and max(abs(p[1]) for p in path)>.75
    assert all(not (.8<=x<=1.0 and -.6<=y<=.6) for x,y in path)
    result.update(real_static_map_planner_avoids_wall=True,path_points=len(path),maximum_lateral_m=max(abs(p[1]) for p in path))
    commands.clear();deadline=time.monotonic()+12;accepted=[]
    outcome=adapter.navigate({'x_m':0.,'y_m':0.,'yaw_rad':None,'planning_yaw_rad':math.pi},lambda info:None,
        lambda:time.monotonic()<deadline,lambda:True,accepted.append)
    assert outcome=='SUCCEEDED',outcome
    assert not any(abs(angular)>.01 for _,_,angular in commands),commands[-10:]
    result.update(position_only_goal_succeeds_without_final_rotation=True)
    commands.clear();stop=threading.Event();fixed_result={};fixed_accepted=threading.Event()
    def fixed_navigation():
        fixed_result['state']=adapter.navigate({'x_m':0.,'y_m':0.,'yaw_rad':math.pi},lambda info:None,
            lambda:not stop.is_set(),lambda:True,lambda _:fixed_accepted.set())
    worker=threading.Thread(target=fixed_navigation,daemon=True);worker.start();assert fixed_accepted.wait(6)
    end=time.monotonic()+4
    while time.monotonic()<end and not any(abs(a)>.01 for _,_,a in commands) and worker.is_alive():time.sleep(.05)
    assert any(abs(a)>.01 for _,_,a in commands),'fixed heading did not request rotation'
    assert fixed_result.get('state')!='SUCCEEDED'
    stop.set();adapter.cancel();worker.join(timeout=7);assert not worker.is_alive();assert fixed_result.get('state') in ('CANCELED','ABORTED')
    result.update(fixed_heading_remains_enforced=True,cancel_stops_isolated_goal=True,
        isolated_domain=os.environ['ROS_DOMAIN_ID'],real_hardware_used=False,real_motion_commands_sent=False,isolated_velocity_messages=len(commands))
    (stage/'isolated_nav2_result.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result))
finally:
    adapter.cancel()
    for process in reversed(processes):
        if process.poll() is None:
            os.killpg(process.pid,signal.SIGINT)
            try:process.wait(timeout=5)
            except subprocess.TimeoutExpired:os.killpg(process.pid,signal.SIGTERM);process.wait(timeout=5)
    executor.shutdown(timeout_sec=3);thread.join(timeout=3);adapter.destroy_node();state.destroy_node();rclpy.shutdown();log.close()
