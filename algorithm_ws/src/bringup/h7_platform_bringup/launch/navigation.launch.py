from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue


def generate_launch_description():
    share = get_package_share_directory('h7_platform_bringup')
    default_params = share + '/config/navigation/navigation.yaml'
    params = LaunchConfiguration('params_file')
    sim = ParameterValue(LaunchConfiguration('use_sim_time'), value_type=bool)
    return LaunchDescription([
        DeclareLaunchArgument('params_file', default_value=default_params),
        DeclareLaunchArgument('use_sim_time', default_value='false'),
        Node(package='nav2_controller', executable='controller_server',
             name='controller_server', output='screen', parameters=[params, {'use_sim_time': sim}],
             remappings=[('cmd_vel', '/cmd_vel_nav')]),
        Node(package='nav2_planner', executable='planner_server',
             name='planner_server', output='screen', parameters=[params, {'use_sim_time': sim}]),
        Node(package='nav2_bt_navigator', executable='bt_navigator',
             name='bt_navigator', output='screen', parameters=[params, {
                 'use_sim_time': sim,
                 'default_nav_to_pose_bt_xml': share + '/behavior_trees/navigate_to_pose.xml',
                 'default_nav_through_poses_bt_xml': share + '/behavior_trees/navigate_through_poses.xml'}]),
        Node(package='nav2_velocity_smoother', executable='velocity_smoother',
             name='velocity_smoother', output='screen', parameters=[params, {'use_sim_time': sim}],
             remappings=[('cmd_vel', '/cmd_vel_nav'), ('cmd_vel_smoothed', '/cmd_vel')]),
        Node(package='nav2_lifecycle_manager', executable='lifecycle_manager',
             name='lifecycle_manager_navigation', output='screen', parameters=[{
                 'use_sim_time': sim, 'autostart': True, 'bond_timeout': 4.0,
                 'node_names': ['controller_server', 'planner_server',
                                'bt_navigator', 'velocity_smoother']}]),
    ])
