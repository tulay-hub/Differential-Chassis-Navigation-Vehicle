from pathlib import Path
from launch import LaunchDescription
from launch.actions import ExecuteProcess
from launch_ros.actions import Node


def generate_launch_description():
    root = Path(__file__).resolve().parents[1]
    return LaunchDescription([
        ExecuteProcess(cmd=['/usr/bin/python3', '-u', str(root/'scripts/fusion_io.py')],
                       output='screen'),
        Node(package='robot_localization', executable='ekf_node', name='encoder_imu_ekf',
             namespace='fusion', parameters=[str(root/'config/ekf_runtime.yaml')],
             remappings=[('odometry/filtered', '/fusion/odom_candidate')], output='screen')])
