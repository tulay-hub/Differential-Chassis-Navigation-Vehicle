from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue


def generate_launch_description():
    default_params = get_package_share_directory('h7_platform_bringup') + '/config/localization/localization.yaml'
    params = LaunchConfiguration('params_file')
    sim = ParameterValue(LaunchConfiguration('use_sim_time'), value_type=bool)
    return LaunchDescription([
        DeclareLaunchArgument('params_file', default_value=default_params),
        DeclareLaunchArgument('use_sim_time', default_value='false'),
        DeclareLaunchArgument('map', description='Absolute path of the real robot map YAML'),
        Node(package='nav2_map_server', executable='map_server', name='map_server',
             output='screen', parameters=[params, {'yaml_filename': LaunchConfiguration('map'), 'use_sim_time': sim}]),
        Node(package='nav2_amcl', executable='amcl', name='amcl',
             output='screen', parameters=[params, {'use_sim_time': sim}]),
        Node(package='nav2_lifecycle_manager', executable='lifecycle_manager',
             name='lifecycle_manager_localization', output='screen',
             parameters=[{'use_sim_time': sim, 'autostart': True,
                          'bond_timeout': 4.0, 'node_names': ['map_server', 'amcl']}]),
    ])
