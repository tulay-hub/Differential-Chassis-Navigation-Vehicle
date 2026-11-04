from pathlib import Path
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, EmitEvent, RegisterEventHandler
from launch.event_handlers import OnProcessExit
from launch.events import Shutdown
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue


def generate_launch_description():
    share = Path(get_package_share_directory('h7_platform_bringup'))
    simulated = ParameterValue(LaunchConfiguration('use_sim_time'), value_type=bool)
    mapper = Node(
        package='cartographer_ros', executable='cartographer_node',
        name='h7_cartographer', namespace='cartographer', output='screen',
        arguments=['-configuration_directory', str(share/'config/mapping'),
                   '-configuration_basename', 'cartographer_2d.lua'],
        parameters=[{'use_sim_time': simulated}],
        remappings=[('points2', '/points_merged'), ('odom', '/odom')],
    )
    grid = Node(
        package='cartographer_ros', executable='cartographer_occupancy_grid_node',
        name='h7_cartographer_grid', namespace='cartographer', output='screen',
        arguments=['-resolution', '0.05', '-publish_period_sec', '1.0'],
        parameters=[{'use_sim_time': simulated}],
        remappings=[('map', '/map'), ('map_metadata', '/map_metadata')],
    )
    return LaunchDescription([
        DeclareLaunchArgument('use_sim_time', default_value='false'),
        RegisterEventHandler(OnProcessExit(target_action=mapper,
            on_exit=[EmitEvent(event=Shutdown(reason='Cartographer mapper exited'))])),
        RegisterEventHandler(OnProcessExit(target_action=grid,
            on_exit=[EmitEvent(event=Shutdown(reason='Cartographer grid publisher exited'))])),
        mapper, grid,
    ])
