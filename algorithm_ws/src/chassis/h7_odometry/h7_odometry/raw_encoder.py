#!/usr/bin/env python3
"""Temporary encoder-only A/B test: copy /wheel/odom to /odom and its TF.
No estimator, pose reset, velocity command, or chassis-control interface.
Stop this service before starting car-encoder-imu-fusion.service.
"""
import rclpy
import time
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from nav_msgs.msg import Odometry
from geometry_msgs.msg import TransformStamped
from tf2_ros import TransformBroadcaster

class RawEncoderOdometry(Node):
    def __init__(self):
        super().__init__('raw_encoder_odom')
        self.pub=self.create_publisher(Odometry,'/odom',20)
        self.tf=TransformBroadcaster(self)
        self.last_stamp_ns=None
        self.last_stamp_warning=0.0
        self.sub=self.create_subscription(Odometry,'/wheel/odom',self.receive,qos_profile_sensor_data)
    def receive(self,msg):
        stamp_ns=msg.header.stamp.sec*10**9+msg.header.stamp.nanosec
        age=(self.get_clock().now().nanoseconds-stamp_ns)/1e9
        if msg.header.frame_id!='odom' or msg.child_frame_id!='base_footprint' or not -.05<=age<=.5:
            return
        if self.last_stamp_ns is not None and stamp_ns<=self.last_stamp_ns:
            if stamp_ns<self.last_stamp_ns and time.monotonic()-self.last_stamp_warning>5:
                self.get_logger().warning('拒绝倒退的编码器时间戳；保留原采样时间，不重写为当前时间')
                self.last_stamp_warning=time.monotonic()
            return
        self.last_stamp_ns=stamp_ns
        self.pub.publish(msg)
        t=TransformStamped();t.header=msg.header;t.child_frame_id=msg.child_frame_id
        p=msg.pose.pose.position;t.transform.translation.x=p.x;t.transform.translation.y=p.y;t.transform.translation.z=p.z;t.transform.rotation=msg.pose.pose.orientation
        self.tf.sendTransform(t)

def main():
    rclpy.init();n=RawEncoderOdometry()
    try:rclpy.spin(n)
    except KeyboardInterrupt:pass
    finally:n.destroy_node();rclpy.try_shutdown()
if __name__=='__main__':main()
