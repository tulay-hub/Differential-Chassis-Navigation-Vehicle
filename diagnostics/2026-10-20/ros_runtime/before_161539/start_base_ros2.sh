#!/usr/bin/env bash
set -eo pipefail
car_project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
car_ros_setup="${CAR_ROS_SETUP:-/home/norco/ros2_humble_isolated/setup.bash}"
if [[ ! -f "$car_ros_setup" ]]; then
  printf '未找到ROS环境脚本：%s\n可通过CAR_ROS_SETUP指定已安装的ROS 2环境。\n' "$car_ros_setup" >&2
  exit 1
fi
source "$car_ros_setup"
exec /usr/bin/python3 -B "$car_project_root/scripts/car_base_ros2.py" "$@"
