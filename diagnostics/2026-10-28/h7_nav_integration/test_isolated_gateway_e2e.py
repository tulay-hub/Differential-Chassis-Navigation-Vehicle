"""Exercise map goal, heartbeat and cancellation through real Humble actions with fake inputs."""
import json
from pathlib import Path
import os
import sys
import threading
import time
import rclpy
from geometry_msgs.msg import PoseWithCovarianceStamped
from nav2_msgs.action import NavigateToPose
from rclpy.action import ActionServer,CancelResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from std_msgs.msg import String

stage=Path(sys.argv[1]);sys.path.insert(0,str(stage/'app'))
from car_base.h7_gateway_core import JobRegistry,resolve_map
from car_base.h7_gateway_runtime import GatewayRuntime
from car_base.h7_motion_interlock import MotionInterlock
from car_base.h7_ros_adapter import H7RosAdapter
from car_base.map_store import MapStore
from car_base.navigation_data import map_resource

store=MapStore(stage/'store',stage/'maps');cells=[0]*400;cells[5*20+5]=100
meta,png=map_resource(20,20,.1,[0,0,0],'map',cells);saved=store.save_snapshot('sim',meta,png,'sim_map_12345')
identity={'map_id':saved['id'],'map_revision':1};resolved=resolve_map(store,saved['id'],1)
active={n:{'label':'active'} for n in ('map_server','amcl','controller_server','planner_server','bt_navigator','velocity_smoother')}
class Cache:
    def snapshot(self):return {'available':True,'data_ready':True,'map':meta,'pose':{'x_m':.25,'y_m':.25,'yaw_rad':0.,'age_s':.01},
        'scan':{'points':[[.55,.55]]*25,'age_s':.01},'inputs':{k:{'ok':True} for k in ('scan','odom','odom_tf')},
        'publishers':{'/map':[{'node':'map_server'}],'/cmd_vel':[{'node':'velocity_smoother'}],
                      '/base_controller/status':[{'node':'norco_car_base_bridge'}]},'nodes':[],
        'lifecycle':active,'actions':{'navigate_to_pose':True,'compute_path_to_pose':True}}
class Processes:
    def running(self,name):return name in ('navigation','localization')
    def identity(self,name):return 1 if self.running(name) else None
    def close(self):pass

rclpy.init();adapter=H7RosAdapter();server=Node('fake_h7_nav');group=ReentrantCallbackGroup();goals=[]
publisher=server.create_publisher(PoseWithCovarianceStamped,'/amcl_pose',10)
bridge_publisher=server.create_publisher(String,'/base_controller/status',10)
def publish_bridge():
    msg=String();msg.data=json.dumps({'bridge_source_id':'simulated-bridge'});bridge_publisher.publish(msg)
server.create_timer(.1,publish_bridge,callback_group=group)
def execute(handle):
    goals.append(handle.request.pose)
    while not handle.is_cancel_requested:
        f=NavigateToPose.Feedback();f.distance_remaining=.5;handle.publish_feedback(f);time.sleep(.05)
    handle.canceled();return NavigateToPose.Result()
action=ActionServer(server,NavigateToPose,'/navigate_to_pose',execute_callback=execute,
                    cancel_callback=lambda _:CancelResponse.ACCEPT,callback_group=group)
executor=MultiThreadedExecutor(num_threads=5);executor.add_node(adapter);executor.add_node(server)
thread=threading.Thread(target=executor.spin,daemon=True);thread.start()
interlock=MotionInterlock(stage/'runtime')
base=lambda:{'state':'DISABLED','owner':None,'allow_motion':True,'feedback_age_s':.01,'physical_feedback_rpm':[0.,0.]}
runtime=GatewayRuntime(store,Cache(),adapter,Processes(),interlock,JobRegistry(stage/'jobs.sqlite3'),base);runtime.resolved=resolved
result={}
try:
    deadline=time.monotonic()+8
    while not adapter.navigator.server_is_ready() and time.monotonic()<deadline:time.sleep(.05)
    assert adapter.navigator.server_is_ready()
    adapter.initial_pose({'x_m':.25,'y_m':.25,'yaw_rad':0.},{'x_m':.25,'y_m':.25,'yaw_rad':.2})
    msg=PoseWithCovarianceStamped();msg.header.frame_id='map';msg.pose.pose.orientation.w=1.
    msg.pose.covariance[0]=msg.pose.covariance[7]=msg.pose.covariance[35]=.01
    deadline=time.monotonic()+7
    while time.monotonic()<deadline:
        msg.header.stamp=server.get_clock().now().to_msg();publisher.publish(msg)
        status=runtime.status()
        if status['localization']['initialized'] and status['localization']['stable'] and status['localization']['scan_alignment']['passes']:break
        time.sleep(.2)
    assert status['localization']['stable'] and status['localization']['scan_alignment']['passes'],status
    assert not status['readiness']['can_send_goal']
    runtime.dispatch('confirm_localization',{**identity,'observed':True})
    status=runtime.status();assert status['readiness']['can_send_goal'],status
    request={**identity,'pose':{'x_m':1.25,'y_m':.25,'yaw_rad':.4},'request_id':'isolated_goal_001',
             'control_epoch':status['control_epoch'],'supervision_timeout_s':3}
    job=runtime.dispatch('goal',request);deadline=time.monotonic()+5
    while time.monotonic()<deadline and not goals:
        runtime.dispatch('heartbeat',{'job_id':job['job_id']});time.sleep(.1)
    assert goals and goals[0].header.frame_id=='map' and abs(goals[0].pose.position.x-1.25)<1e-8
    assert interlock.read()['mode']=='nav'
    runtime.dispatch('cancel',{});deadline=time.monotonic()+6
    while time.monotonic()<deadline:
        final=runtime.jobs.get(job['job_id'])
        if final['state'] in ('CANCELED','ABORTED','FAILED'):break
        time.sleep(.1)
    assert final['state']=='CANCELED' and not interlock.allowed(),final
    assert not runtime.status()['localization']['operator_confirmed']
    assert not adapter.get_publishers_info_by_topic('/cmd_vel')
    result={'map_goal_delivered':True,'requires_operator_confirmation':True,'heartbeat_and_cancel':True,
            'new_confirmation_after_goal':True,'isolated_domain':os.environ['ROS_DOMAIN_ID'],
            'input_lifecycle_and_base_simulated':True,'real_hardware_used':False,'motion_commands_sent':False}
    print(json.dumps(result))
finally:
    runtime.close();action.destroy();executor.shutdown(timeout_sec=3);adapter.destroy_node();server.destroy_node();rclpy.shutdown();thread.join(timeout=3)
