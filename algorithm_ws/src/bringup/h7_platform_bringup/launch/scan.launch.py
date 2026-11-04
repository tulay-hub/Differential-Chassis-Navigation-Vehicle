from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue

def generate_launch_description():
    share=get_package_share_directory('h7_platform_bringup')
    return LaunchDescription([
        DeclareLaunchArgument('use_sim_time',default_value='false'),
        Node(package='pointcloud_to_laserscan',executable='pointcloud_to_laserscan_node',name='pointcloud_to_laserscan',output='screen',
             parameters=[share+'/config/scan/scan.yaml',
                         {'use_sim_time':ParameterValue(LaunchConfiguration('use_sim_time'),value_type=bool)}], remappings=[('cloud_in','/points_merged'),('scan','/scan_merged')])])
