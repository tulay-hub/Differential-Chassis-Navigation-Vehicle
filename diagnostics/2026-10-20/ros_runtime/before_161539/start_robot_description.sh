#!/usr/bin/env bash
set -eo pipefail
car_project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
car_ros_setup="${CAR_ROS_SETUP:-/home/norco/ros2_humble_isolated/setup.bash}"
if [[ ! -f "$car_ros_setup" ]]; then
  printf '未找到ROS环境脚本：%s\n' "$car_ros_setup" >&2
  exit 1
fi
source "$car_ros_setup"
car_description_params="$car_project_root/models/h7_10/navigation/robot_description.yaml"
if [[ ! -f "$car_description_params" ]]; then
  printf '缺少模型参数文件，请先运行：/usr/bin/python3 -B "%s/scripts/prepare_navigation_urdf.py"\n' "$car_project_root" >&2
  exit 1
fi
car_publisher_prefix="$(/usr/bin/python3 -c 'from ament_index_python.packages import get_package_prefix; print(get_package_prefix("robot_state_publisher"))')"
exec "$car_publisher_prefix/lib/robot_state_publisher/robot_state_publisher" --ros-args --params-file "$car_description_params" "$@"
