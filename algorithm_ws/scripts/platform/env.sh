#!/usr/bin/env bash
# Clean underlay selection: never source the old mapping/driver workspace.
set -eo pipefail
export H7_PLATFORM_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
export H7_CAR_ROOT="${H7_CAR_ROOT:-/home/norco/car_controller}"
export H7_PLATFORM_RELEASE=2026.10.30
unset AMENT_PREFIX_PATH CMAKE_PREFIX_PATH COLCON_PREFIX_PATH ROS_PACKAGE_PATH
unset PYTHONPATH LD_LIBRARY_PATH
source /opt/ros/humble/setup.bash
test -f "$H7_PLATFORM_ROOT/install/local_setup.bash"
source "$H7_PLATFORM_ROOT/install/local_setup.bash"
export PYTHONPATH="$H7_CAR_ROOT${PYTHONPATH:+:$PYTHONPATH}"
export ROS_DOMAIN_ID="${ROS_DOMAIN_ID:-0}"
export ROS_LOCALHOST_ONLY="${ROS_LOCALHOST_ONLY:-0}"
export FASTRTPS_DEFAULT_PROFILES_FILE="$H7_PLATFORM_ROOT/src/bringup/h7_platform_bringup/config/transport/fastdds.xml"
export RMW_FASTRTPS_PUBLICATION_MODE=ASYNCHRONOUS

