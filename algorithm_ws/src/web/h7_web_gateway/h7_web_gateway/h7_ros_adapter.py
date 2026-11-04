"""ROS 2 Humble action and AMCL adapter; called outside executor callbacks."""
import math
from pathlib import Path
import json
import threading
import time

from action_msgs.msg import GoalStatus
from geometry_msgs.msg import PoseStamped, PoseWithCovarianceStamped
from nav2_msgs.action import ComputePathToPose, NavigateToPose
from nav2_msgs.msg import ParticleCloud
from rclpy.action import ActionClient
from rclpy.node import Node
from rclpy.callback_groups import MutuallyExclusiveCallbackGroup
from rclpy.qos import qos_profile_sensor_data
from std_srvs.srv import Empty
from std_msgs.msg import String


class H7RosAdapter(Node):
    def __init__(self):
        super().__init__('h7_web_gateway')
        self.navigator=ActionClient(self,NavigateToPose,'/navigate_to_pose')
        self.planner=ActionClient(self,ComputePathToPose,'/compute_path_to_pose')
        self.initial_pub=self.create_publisher(PoseWithCovarianceStamped,'/initialpose',10)
        self.amcl_sub=self.create_subscription(PoseWithCovarianceStamped,'/amcl_pose',self._amcl,qos_profile_sensor_data)
        self.particle_sub=self.create_subscription(ParticleCloud,'/particle_cloud',self._particles,qos_profile_sensor_data)
        self.bridge_callback_group=MutuallyExclusiveCallbackGroup()
        self.bridge_sub=self.create_subscription(String,'/base_controller/status',self._bridge_status,qos_profile_sensor_data,callback_group=self.bridge_callback_group)
        self.global_client=self.create_client(Empty,'/reinitialize_global_localization')
        self.nomotion_client=self.create_client(Empty,'/request_nomotion_update')
        self.guard=threading.RLock();self.pose_seq=0;self.pose_start_seq=None;self.pose_start_stamp=None
        self.evidence={'initialized':False,'covariance_ok':False}
        self.particles=[];self.particles_at=0.0
        self.bridge_source=None;self.bridge_received=0.0
        self.nav_handle=None;self.cancel_requested=False;self.cancel_unresolved=False

    def _amcl(self,msg):
        if msg.header.frame_id!='map':return
        cov=msg.pose.covariance
        values=[cov[0],cov[7],cov[35]]
        stamp=msg.header.stamp.sec+msg.header.stamp.nanosec*1e-9
        with self.guard:
            self.pose_seq+=1
            if self.pose_start_seq is None or self.pose_seq<=self.pose_start_seq or stamp<self.pose_start_stamp-.25:return
            self.evidence={'initialized':True,'covariance_ok':all(math.isfinite(v) and 0<=v<=limit for v,limit in zip(values,(.25,.25,.25))),
                           'covariance':values,'received_mono_s':time.monotonic()}

    def _reset_pose_baseline(self):
        with self.guard:
            self.pose_start_seq=self.pose_seq
            self.pose_start_stamp=self.get_clock().now().nanoseconds*1e-9
            self.evidence={'initialized':False,'covariance_ok':False}
            self.particles=[];self.particles_at=0.0

    def _particles(self,msg):
        if msg.header.frame_id!='map':return
        result=[];stride=max(1,math.ceil(len(msg.particles)/250))
        for item in msg.particles[::stride]:
            p=item.pose;q=p.orientation
            yaw=math.atan2(2*(q.w*q.z+q.x*q.y),1-2*(q.y*q.y+q.z*q.z))
            if all(math.isfinite(v) for v in (p.position.x,p.position.y,yaw,item.weight)):
                result.append([p.position.x,p.position.y,yaw,item.weight])
        with self.guard:self.particles=result;self.particles_at=time.monotonic()

    def clear_localization(self):
        with self.guard:
            self.pose_start_seq=None;self.evidence={'initialized':False,'covariance_ok':False}
            self.particles=[];self.particles_at=0.0

    def localization_evidence(self):
        with self.guard:
            return {**self.evidence,'particles':list(self.particles) if time.monotonic()-self.particles_at<=2 else []}

    def _bridge_status(self,msg):
        try:
            value=json.loads(msg.data);source=value.get('bridge_source_id')
            if not isinstance(source,str) or not source or len(source)>80:return
            with self.guard:self.bridge_source=source;self.bridge_received=time.monotonic()
        except (ValueError,TypeError,AttributeError):return

    def bridge_identity(self):
        with self.guard:
            age=time.monotonic()-self.bridge_received
            return {'source_id':self.bridge_source if age<=1.0 else None,'age_s':age if self.bridge_source else None}

    def publishers_for(self,topic):
        return [{'node':item.node_name,'namespace':item.node_namespace} for item in self.get_publishers_info_by_topic(topic)]

    def node_names(self):return {name for name,_ in self.get_node_names_and_namespaces()}

    def initial_pose(self,pose,std):
        self._reset_pose_baseline()
        msg=PoseWithCovarianceStamped();msg.header.frame_id='map';msg.header.stamp=self.get_clock().now().to_msg()
        msg.pose.pose.position.x=pose['x_m'];msg.pose.pose.position.y=pose['y_m']
        msg.pose.pose.orientation.z=math.sin(pose['yaw_rad']/2);msg.pose.pose.orientation.w=math.cos(pose['yaw_rad']/2)
        for index,key in ((0,'x_m'),(7,'y_m'),(35,'yaw_rad')):msg.pose.covariance[index]=std[key]**2
        self.initial_pub.publish(msg)

    @staticmethod
    def _future(future,timeout,supervise=None):
        event=threading.Event();future.add_done_callback(lambda _:event.set());end=time.monotonic()+timeout
        while not event.wait(.05):
            if supervise and not supervise():raise InterruptedError('任务监督失效')
            if time.monotonic()>=end:raise TimeoutError('ROS 服务或动作响应超时')
        return future.result()

    def _empty(self,client):
        if not client.service_is_ready():raise RuntimeError('AMCL 服务未就绪')
        self._future(client.call_async(Empty.Request()),1.0)

    def global_localization(self):
        self._empty(self.global_client);self._reset_pose_baseline()

    def nomotion_update(self):self._empty(self.nomotion_client)

    def _pose(self,pose):
        msg=PoseStamped();msg.header.frame_id='map';msg.header.stamp=self.get_clock().now().to_msg()
        msg.pose.position.x=pose['x_m'];msg.pose.position.y=pose['y_m']
        angle=pose['yaw_rad'] if pose.get('yaw_rad') is not None else pose.get('planning_yaw_rad',0.)
        msg.pose.orientation.z=math.sin(angle/2);msg.pose.orientation.w=math.cos(angle/2)
        return msg

    def preview(self,pose):
        if not self.planner.server_is_ready():raise RuntimeError('规划动作服务器未就绪')
        goal=ComputePathToPose.Goal();goal.goal=self._pose(pose);goal.use_start=False
        goal.planner_id='PositionOnlyGridBased' if pose.get('yaw_rad') is None else 'GridBased'
        handle=self._future(self.planner.send_goal_async(goal),5)
        if not handle.accepted:raise RuntimeError('规划目标被拒绝')
        try:wrapped=self._future(handle.get_result_async(),15)
        except TimeoutError:
            handle.cancel_goal_async();raise
        if wrapped.status!=GoalStatus.STATUS_SUCCEEDED:raise RuntimeError('规划失败，状态码 '+str(wrapped.status))
        path=wrapped.result.path
        if path.header.frame_id!='map':raise RuntimeError('规划路径不是地图坐标系')
        if len(path.poses)>10000:raise RuntimeError('规划路径过长')
        stride=max(1,math.ceil(len(path.poses)/2000));points=[]
        for entry in path.poses[::stride]:
            if entry.header.frame_id not in ('','map'):raise RuntimeError('路径位姿坐标系不一致')
            x,y=entry.pose.position.x,entry.pose.position.y
            if not math.isfinite(x) or not math.isfinite(y):raise RuntimeError('规划路径包含非法坐标')
            points.append([x,y])
        if not points:raise RuntimeError('规划器没有返回路径')
        return {'frame_id':'map','points':points,'total_poses':len(path.poses)}

    def _cancel_handle(self,handle):
        try:handle.cancel_goal_async()
        except Exception:pass

    def cancel(self):
        with self.guard:
            self.cancel_requested=True;handle=self.nav_handle
        if handle:self._cancel_handle(handle)

    def unresolved(self):
        with self.guard:return self.cancel_unresolved

    def clear_unresolved(self):
        with self.guard:
            self.cancel_unresolved=False;self.cancel_requested=False;self.nav_handle=None

    def navigate(self,pose,feedback,supervise,activate,accepted):
        with self.guard:
            if self.cancel_unresolved:raise RuntimeError('上次导航取消未确认；请停止并重新启动受管理的导航进程')
            self.cancel_requested=False;self.nav_handle=None
        if not self.navigator.server_is_ready():raise RuntimeError('导航动作服务器未就绪')
        goal=NavigateToPose.Goal();goal.pose=self._pose(pose)
        if pose.get('yaw_rad') is None:
            # Installed resources must also work without a symlinked source checkout.
            from ament_index_python.packages import get_package_share_directory
            tree=Path(get_package_share_directory('h7_web_gateway'))/'config/navigation_position_only.xml'
            if not tree.is_file():raise RuntimeError('不指定朝向的导航配置尚未安装')
            goal.behavior_tree=str(tree)
        accepted_event=threading.Event()
        def on_feedback(msg):
            if not accepted_event.is_set():return
            data=msg.feedback;distance=float(data.distance_remaining)
            if not math.isfinite(distance):return
            feedback({'distance_remaining_m':distance,'number_of_recoveries':int(data.number_of_recoveries),
                      'navigation_time_s':data.navigation_time.sec+data.navigation_time.nanosec*1e-9,
                      'estimated_time_remaining_s':data.estimated_time_remaining.sec+data.estimated_time_remaining.nanosec*1e-9})
        future=self.navigator.send_goal_async(goal,feedback_callback=on_feedback)
        try:handle=self._future(future,5,supervise)
        except (InterruptedError,TimeoutError):
            # A late accepted response must be canceled; block re-arming until the
            # managed action server has been stopped even if the reply is lost.
            with self.guard:self.cancel_unresolved=True;self.cancel_requested=True
            def cancel_late(done):
                try:
                    late=done.result()
                    if late and late.accepted:self._cancel_handle(late)
                except Exception:pass
            future.add_done_callback(cancel_late)
            return 'ABORTED'
        if not handle.accepted:return 'REJECTED'
        with self.guard:
            self.nav_handle=handle;cancel_now=self.cancel_requested
        if cancel_now or not supervise() or not activate():
            self.cancel_requested=True;self._cancel_handle(handle)
        else:
            accepted(bytes(handle.goal_id.uuid).hex());accepted_event.set()
        result=handle.get_result_async();cancel_time=None
        while not result.done():
            if self.cancel_requested or not supervise():
                if cancel_time is None:self._cancel_handle(handle);cancel_time=time.monotonic()
                if time.monotonic()-cancel_time>5:
                    with self.guard:self.cancel_unresolved=True
                    return 'ABORTED'
            time.sleep(.08)
        wrapped=result.result()
        with self.guard:self.nav_handle=None
        return {GoalStatus.STATUS_SUCCEEDED:'SUCCEEDED',GoalStatus.STATUS_CANCELED:'CANCELED',
                GoalStatus.STATUS_ABORTED:'ABORTED'}.get(wrapped.status,'ABORTED')
