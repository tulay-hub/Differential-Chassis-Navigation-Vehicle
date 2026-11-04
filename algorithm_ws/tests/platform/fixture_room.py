#!/usr/bin/env python3
"""Synthetic room fixture. Refuses to run outside isolated ROS domain 91."""
import os
if os.environ.get('ROS_DOMAIN_ID') != '91' or os.environ.get('H7_ALLOW_SYNTHETIC') != '1':
    raise SystemExit('Fixture is restricted to ROS_DOMAIN_ID=91 and H7_ALLOW_SYNTHETIC=1')

import numpy as np
import rclpy
from geometry_msgs.msg import TransformStamped
from nav_msgs.msg import Odometry
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import PointCloud2, PointField
from tf2_ros import StaticTransformBroadcaster, TransformBroadcaster
from h7_lidar_checks.core import transform_matrix, apply_transform


class Room(Node):
    def __init__(self):
        super().__init__('h7_SYNTHETIC_room_fixture')
        self.pub=[self.create_publisher(PointCloud2,'/livox/lidar_192_168_1_'+str(sid),qos_profile_sensor_data)
                  for sid in (116,197)]
        self.odom=self.create_publisher(Odometry,'/odom',qos_profile_sensor_data)
        self.wheel=self.create_publisher(Odometry,'/wheel/odom',qos_profile_sensor_data)
        self.dynamic=TransformBroadcaster(self);self.static=StaticTransformBroadcaster(self)
        self.frames=['lidar_front_left_scan','lidar_rear_right_scan']
        self.extrinsics=[];transforms=[]
        for xyz,yaw,frame in [([.2424,.2005,.2142],-3*np.pi/4,self.frames[0]),
                              ([-.2323,-.2138,.2156],np.pi/4,self.frames[1])]:
            q=[0.,0.,float(np.sin(yaw/2)),float(np.cos(yaw/2))]
            self.extrinsics.append(transform_matrix(xyz,q))
            t=TransformStamped();t.header.frame_id='base_footprint';t.child_frame_id=frame
            t.header.stamp=self.get_clock().now().to_msg()
            t.transform.translation.x,t.transform.translation.y,t.transform.translation.z=xyz
            t.transform.rotation.x,t.transform.rotation.y,t.transform.rotation.z,t.transform.rotation.w=q
            transforms.append(t)
        self.static.sendTransform(transforms)
        u=np.linspace(-3,3,220)
        self.room=np.vstack([np.column_stack([np.full_like(u,3),u,np.full_like(u,.30)]),
            np.column_stack([np.full_like(u,-3),u,np.full_like(u,.30)]),
            np.column_stack([u,np.full_like(u,3),np.full_like(u,.30)]),
            np.column_stack([u,np.full_like(u,-3),np.full_like(u,.30)])])
        self.tf_timer=self.create_timer(1/30,self.pose)
        self.cloud_timer=self.create_timer(.1,self.cloud)

    def pose(self):
        stamp=self.get_clock().now().to_msg()
        t=TransformStamped();t.header.stamp=stamp;t.header.frame_id='odom'
        t.child_frame_id='base_footprint';t.transform.rotation.w=1.
        self.dynamic.sendTransform(t)
        m=Odometry();m.header.stamp=stamp;m.header.frame_id='odom'
        m.child_frame_id='base_footprint';m.pose.pose.orientation.w=1.
        self.odom.publish(m);self.wheel.publish(m)

    def cloud(self):
        start=self.get_clock().now().nanoseconds-100_000_000
        raw_dtype=np.dtype({'names':['x','y','z','intensity','tag','line','timestamp'],
            'formats':['<f4','<f4','<f4','<f4','u1','u1','<f8'],
            'offsets':[0,4,8,12,16,17,18],'itemsize':26})
        for i in (0,1):
            xyz=apply_transform(self.room,np.linalg.inv(self.extrinsics[i]))
            a=np.zeros(len(xyz),dtype=raw_dtype)
            for j,k in enumerate(('x','y','z')):a[k]=xyz[:,j]
            a['intensity']=50.;a['timestamp']=start+i*500_000+np.linspace(0,99_000_000,len(a))
            m=PointCloud2();m.header.frame_id='livox_frame'
            m.header.stamp.sec,m.header.stamp.nanosec=divmod(start+i*500_000,10**9)
            m.height,m.width=1,len(a);m.point_step=26;m.row_step=26*len(a)
            m.fields=[PointField(name=k,offset=off,datatype=d,count=1) for k,off,d in
                [('x',0,7),('y',4,7),('z',8,7),('intensity',12,7),('tag',16,2),('line',17,2),('timestamp',18,8)]]
            m.is_dense=True;m.data=a.tobytes();self.pub[i].publish(m)


rclpy.init();node=Room()
try:rclpy.spin(node)
except KeyboardInterrupt:pass
finally:node.destroy_node();rclpy.try_shutdown()
