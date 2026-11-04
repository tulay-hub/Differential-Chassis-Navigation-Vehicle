#!/usr/bin/env bash
# Rebuild the migrated C++ mapper and platform integration in this workspace.
set -eo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$root"
unset AMENT_PREFIX_PATH CMAKE_PREFIX_PATH COLCON_PREFIX_PATH ROS_PACKAGE_PATH
unset PYTHONPATH LD_LIBRARY_PATH
source /opt/ros/humble/setup.bash
export MAKEFLAGS=-j2
export CMAKE_BUILD_PARALLEL_LEVEL=2
colcon build --base-paths src/mapping src/bringup src/web \
  --packages-select cartographer_ros_msgs cartographer_ros h7_platform_bringup h7_web_gateway h7_telemetry \
  --symlink-install --executor sequential --event-handlers console_cohesion+ \
  --cmake-args -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF \
  -DPython3_EXECUTABLE=/usr/bin/python3 -DPYTHON_EXECUTABLE=/usr/bin/python3
