import os
from pathlib import Path
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import IncludeLaunchDescription
from launch.launch_description_sources import PythonLaunchDescriptionSource

def generate_launch_description():
    if os.environ.get('ROS_DOMAIN_ID')!='92' or os.environ.get('H7_OFFLINE_TEST')!='1':
        raise RuntimeError('Isolated test only')
    share=Path(get_package_share_directory('h7_platform_bringup'))
    output=Path(os.environ['H7_TEST_OUTPUT'])
    common={'use_sim_time':'true','params_file':str(output/'params.yaml')}
    return LaunchDescription([
        IncludeLaunchDescription(PythonLaunchDescriptionSource(str(share/'launch/localization.launch.py')),
                                 launch_arguments={**common,'map':str(output/'fixture_map.yaml')}.items()),
        IncludeLaunchDescription(PythonLaunchDescriptionSource(str(share/'launch/navigation.launch.py')),
                                 launch_arguments=common.items())])
