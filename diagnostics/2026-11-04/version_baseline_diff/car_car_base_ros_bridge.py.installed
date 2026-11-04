"""ROS 2 adapter: /cmd_vel -> local IPC, wheel odometry -> /odom + TF.

ROS imports are deferred so the serial controller does not depend on ROS.
"""
import json
import math
from pathlib import Path
import time
from .ipc import Client
from .model import finite, load_config
from .h7_motion_interlock import MotionInterlock
from .feedback_timestamp import FeedbackTimestampGate


def navigation_values(status, cfg):
    o = status["odometry"]
    angle = o["yaw_rad"]
    signs = cfg["geometry"]["physical_forward_to_urdf_joint_sign"]
    return {"position": [o["x_m"], o["y_m"], 0.0],
            "quaternion": [0.0, 0.0, math.sin(angle/2), math.cos(angle/2)],
            "linear_mps": o["linear_mps"], "angular_radps": o["angular_radps"],
            "joint_positions": [v*s for v, s in zip(o["wheel_positions_rad"], signs)]}


class CommandGate:
    """An interrupted or blocked command cannot be replayed after ownership changes."""
    def __init__(self):
        self.command = None
        self.received = None
        self.owns_motion = False

    def accept(self, v, w, now):
        finite(v, w, now)
        self.command, self.received = (v, w), now

    def clear(self):
        self.command = self.received = None

    def operation(self, status, owner_id, now, timeout):
        mine = status["owner"] == owner_id
        if self.owns_motion and not mine:
            self.clear()
            self.owns_motion = False
            return None
        fresh = self.received is not None and 0 <= now-self.received <= timeout
        blocked = (status["owner"] not in (None, owner_id) or
                   status["state"] not in ("DISABLED", "RUNNING"))
        if not fresh or blocked:
            self.clear()
            stop = self.owns_motion and mine
            self.owns_motion = False
            return ("stop", {}) if stop else None
        return "velocity", {"v": self.command[0], "w": self.command[1]}

    def accepted(self, status, owner_id):
        self.owns_motion = status["owner"] == owner_id
        if self.command == (0, 0):
            self.clear()


def main(args=None):
    import rclpy
    from rclpy.node import Node
    from rclpy.executors import ExternalShutdownException
    from geometry_msgs.msg import Twist, TwistStamped, TransformStamped
    from nav_msgs.msg import Odometry
    from sensor_msgs.msg import JointState
    from std_msgs.msg import String
    from tf2_ros import TransformBroadcaster

    class Bridge(Node):
        def __init__(self):
            super().__init__("norco_car_base_bridge")
            default = Path(__file__).resolve().parents[1]/"config/base_controller.json"
            self.declare_parameter("config", str(default))
            self.declare_parameter("enable_stamped_cmd_vel", False)
            self.cfg = load_config(self.get_parameter("config").value)
            nav = self.cfg["navigation"]
            self.client = None
            self.gate = CommandGate()
            self.interlock = MotionInterlock()
            self.feedback_stamps = FeedbackTimestampGate()
            self.last_warning = 0.0
            self.stamped = self.get_parameter("enable_stamped_cmd_vel").value
            self.subscription = self.create_subscription(TwistStamped if self.stamped else Twist,
                                                        nav["cmd_vel_topic"], self.on_command, 1)
            self.odom_pub = self.create_publisher(Odometry, nav["odom_topic"], 10)
            self.joint_pub = self.create_publisher(JointState, "/joint_states", 10)
            self.status_pub = self.create_publisher(String, "/base_controller/status", 10)
            self.tf = TransformBroadcaster(self) if nav["publish_tf"] else None
            self.timer = self.create_timer(0.1, self.on_timer)

        def warn(self, message):
            if time.monotonic()-self.last_warning > 2:
                self.get_logger().warning(message)
                self.last_warning = time.monotonic()

        def on_command(self, msg):
            if not self.interlock.allowed():
                self.gate.clear()
                return
            if self.stamped:
                if msg.header.frame_id not in ("", self.cfg["navigation"]["base_frame"]):
                    self.warn("拒绝未变换到底盘中心坐标系的速度指令")
                    return
                stamp = msg.header.stamp.sec+msg.header.stamp.nanosec*1e-9
                age = self.get_clock().now().nanoseconds*1e-9-stamp
                if not -0.05 <= age <= self.cfg["navigation"]["command_timeout_s"]:
                    self.warn("拒绝时间戳过期或来自未来的速度指令")
                    return
                msg = msg.twist
            try:
                finite(msg.linear.x, msg.angular.z)
            except ValueError as error:
                self.warn(str(error))
                return
            self.gate.accept(msg.linear.x, msg.angular.z, time.monotonic())

        def on_timer(self):
            try:
                if self.client is None:
                    self.client = Client(self.cfg["socket"])
                status = self.client.call("status")
                if not self.interlock.allowed():self.gate.clear()
                operation = self.gate.operation(status, self.client.owner_id, time.monotonic(),
                                                self.cfg["navigation"]["command_timeout_s"])
                if operation:
                    try:
                        status = self.client.call(operation[0], **operation[1])
                        self.gate.accepted(status, self.client.owner_id)
                    except ValueError as error:
                        self.gate.clear()
                        self.warn("导航速度未执行："+str(error))
                if status["feedback_age_s"] is None or status["feedback_age_s"] > 0.3:
                    self.warn("底盘反馈过期，暂停发布里程计和TF")
                    return
                self.publish_status(status)
            except (OSError, RuntimeError, ValueError) as error:
                self.warn("底盘接口异常："+str(error))
                if self.client is not None:
                    self.client.__exit__(None, None, None)
                self.client = None
                self.gate = CommandGate()

        def publish_status(self, status):
            nav = self.cfg["navigation"]
            # Status remains available even when the timer polls one sample twice.
            state = String()
            state.data = json.dumps({**status,"bridge_source_id":self.client.owner_id}, ensure_ascii=False)
            self.status_pub.publish(state)
            stamp_ns, reason = self.feedback_stamps.accept(status, self.get_clock().now().nanoseconds)
            if stamp_ns is None:
                if reason != 'duplicate':
                    self.warn('拒绝无效的反馈采样时间戳：'+reason)
                return
            values = navigation_values(status, self.cfg)
            msg = Odometry()
            stamp = msg.header.stamp
            stamp.sec, stamp.nanosec = divmod(stamp_ns, 1_000_000_000)
            msg.header.stamp, msg.header.frame_id = stamp, nav["odom_frame"]
            msg.child_frame_id = nav["base_frame"]
            msg.pose.pose.position.x, msg.pose.pose.position.y, msg.pose.pose.position.z = values["position"]
            q = msg.pose.pose.orientation
            q.x, q.y, q.z, q.w = values["quaternion"]
            msg.twist.twist.linear.x = values["linear_mps"]
            msg.twist.twist.angular.z = values["angular_radps"]
            # Nominal covariance, not a measured accuracy claim.
            msg.pose.covariance = [0.0]*36
            msg.twist.covariance = [0.0]*36
            for i, value in zip([0, 7, 14, 21, 28, 35], [0.01, 0.01, 1e6, 1e6, 1e6, 0.02]):
                msg.pose.covariance[i] = value
                msg.twist.covariance[i] = value
            self.odom_pub.publish(msg)
            joints = JointState()
            joints.header.stamp = stamp
            joints.name = self.cfg["geometry"]["wheel_joint_names"]
            joints.position = values["joint_positions"]
            self.joint_pub.publish(joints)
            if self.tf:
                tf = TransformStamped()
                tf.header, tf.child_frame_id = msg.header, msg.child_frame_id
                tf.transform.translation.x, tf.transform.translation.y, tf.transform.translation.z = values["position"]
                tf.transform.rotation = q
                self.tf.sendTransform(tf)

        def close(self):
            if self.client:
                try:
                    status = self.client.call("status")
                    if status["owner"] == self.client.owner_id:
                        self.client.call("stop")
                except (OSError, RuntimeError, ValueError) as error:
                    self.warn("关闭导航接口时未收到确认："+str(error))
                finally:
                    self.client.__exit__(None, None, None)

    rclpy.init(args=args)
    node = Bridge()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.close()
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
