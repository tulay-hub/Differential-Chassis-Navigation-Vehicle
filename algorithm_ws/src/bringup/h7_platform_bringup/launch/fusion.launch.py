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
        Node(package='h7_lidar_fusion_cpp',executable='dual_fusion_cpp',name='dual_lidar_fusion',output='screen',
             parameters=[share+'/config/fusion/fusion.yaml',
                         {'use_sim_time':ParameterValue(LaunchConfiguration('use_sim_time'),value_type=bool)}])])
