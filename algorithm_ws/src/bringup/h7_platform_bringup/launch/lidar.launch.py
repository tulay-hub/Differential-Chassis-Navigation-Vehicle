from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue

def generate_launch_description():
    share=get_package_share_directory('h7_platform_bringup')
    return LaunchDescription([Node(package='livox_ros_driver2',executable='livox_ros_driver2_node',
        name='livox_lidar_publisher',output='screen',parameters=[{
            'xfer_format':0,'multi_topic':1,'data_src':0,'publish_freq':20.0,
            'output_data_type':0,'frame_id':'livox_frame',
            'user_config_path':share+'/config/lidar/MID360s_config.json',
            'cmdline_input_bd_code':'livox0000000001'}])])
