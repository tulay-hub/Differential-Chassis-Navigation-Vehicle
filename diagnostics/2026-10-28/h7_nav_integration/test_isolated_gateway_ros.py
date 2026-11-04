"""Humble interface test on synthetic action servers; never publishes cmd_vel."""
import json
import math
import os
from pathlib import Path
import sys
import threading
import time

import rclpy
from geometry_msgs.msg import PoseStamped, PoseWithCovarianceStamped
from nav2_msgs.action import NavigateToPose, ComputePathToPose
from nav2_msgs.msg import Particle, ParticleCloud
from rclpy.action import ActionServer, CancelResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from std_srvs.srv import Empty

stage=Path(sys.argv[1]);sys.path.insert(0,str(stage/'app'))
from car_base.h7_ros_adapter import H7RosAdapter

rclpy.init();adapter=H7RosAdapter();server=Node('fake_nav_server');group=ReentrantCallbackGroup();received=[]
server.create_subscription(PoseWithCovarianceStamped,'/initialpose',lambda msg:received.append(msg),10)
server.create_service(Empty,'/reinitialize_global_localization',lambda req,res:res,callback_group=group)
server.create_service(Empty,'/request_nomotion_update',lambda req,res:res,callback_group=group)
amcl_pub=server.create_publisher(PoseWithCovarianceStamped,'/amcl_pose',10)
particle_pub=server.create_publisher(ParticleCloud,'/particle_cloud',10)

def nav_execute(handle):
    assert handle.request.pose.header.frame_id=='map'
    while not handle.is_cancel_requested:
        feedback=NavigateToPose.Feedback();feedback.distance_remaining=.7;handle.publish_feedback(feedback);time.sleep(.05)
    handle.canceled();return NavigateToPose.Result()

def plan_execute(handle):
    result=ComputePathToPose.Result();result.path.header.frame_id='map'
    for x in (0.,1.):
        pose=PoseStamped();pose.header.frame_id='map';pose.pose.position.x=x;pose.pose.orientation.w=1.;result.path.poses.append(pose)
    handle.succeed();return result

nav=ActionServer(server,NavigateToPose,'/navigate_to_pose',execute_callback=nav_execute,
                 cancel_callback=lambda req:CancelResponse.ACCEPT,callback_group=group)
plan=ActionServer(server,ComputePathToPose,'/compute_path_to_pose',execute_callback=plan_execute,callback_group=group)
executor=MultiThreadedExecutor(num_threads=5);executor.add_node(adapter);executor.add_node(server)
thread=threading.Thread(target=executor.spin,daemon=True);thread.start();result={}
try:
    end=time.monotonic()+8
    while time.monotonic()<end and not (adapter.navigator.server_is_ready() and adapter.planner.server_is_ready() and adapter.global_client.service_is_ready()):time.sleep(.05)
    assert adapter.navigator.server_is_ready() and adapter.planner.server_is_ready() and adapter.global_client.service_is_ready()
    target={'x_m':1.,'y_m':2.,'yaw_rad':math.pi/2}
    path=adapter.preview(target);assert path['points']==[[0.,0.],[1.,0.]] and path['frame_id']=='map'
    result['map_frame_preview']=True
    adapter.initial_pose(target,{'x_m':.25,'y_m':.3,'yaw_rad':.2})
    end=time.monotonic()+3
    while not received and time.monotonic()<end:time.sleep(.05)
    assert received and received[0].header.frame_id=='map' and abs(received[0].pose.covariance[7]-.09)<1e-8
    assert abs(received[0].pose.pose.orientation.z-math.sqrt(.5))<1e-8
    result['initial_pose_covariance']=True
    msg=PoseWithCovarianceStamped();msg.header.frame_id='map';msg.header.stamp=server.get_clock().now().to_msg();msg.pose.pose.orientation.w=1.
    msg.pose.covariance[0]=.1;msg.pose.covariance[7]=.1;msg.pose.covariance[35]=.1
    particles=ParticleCloud();particles.header.frame_id='map';particles.header.stamp=msg.header.stamp
    part=Particle();part.pose.orientation.w=1.;part.weight=.5;particles.particles=[part]*300
    end=time.monotonic()+3
    while time.monotonic()<end:
        amcl_pub.publish(msg);particle_pub.publish(particles);time.sleep(.1)
        ev=adapter.localization_evidence()
        if ev['initialized'] and ev['particles']:break
    assert ev['initialized'] and ev['covariance_ok'] and 0<len(ev['particles'])<=250
    result['amcl_particles_bounded']=True
    adapter.global_localization();adapter.nomotion_update();result['amcl_services_called_once']=True
    feedback=[];start=time.monotonic()
    accepted=[];state=adapter.navigate(target,lambda info:feedback.append(info),lambda:time.monotonic()-start<.6,lambda:True,accepted.append)
    assert state=='CANCELED' and feedback and not adapter.unresolved()
    assert accepted and len(accepted[0])==32
    result.update(navigation_canceled=True,feedback_received=True,goal_uuid_recorded=True,isolated_domain=os.environ['ROS_DOMAIN_ID'],
                  real_hardware_used=False,motion_commands_sent=False)
    print(json.dumps(result))
finally:
    nav.destroy();plan.destroy();executor.shutdown(timeout_sec=3);adapter.destroy_node();server.destroy_node();rclpy.shutdown();thread.join(timeout=3)
