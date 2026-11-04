#!/usr/bin/env bash
# Build vendor SDK into a private prefix, then build only platform packages.
set -eo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$root"
unset AMENT_PREFIX_PATH CMAKE_PREFIX_PATH COLCON_PREFIX_PATH ROS_PACKAGE_PATH
unset PYTHONPATH LD_LIBRARY_PATH
source /opt/ros/humble/setup.bash
source "$root/install/local_setup.bash"
test -f "$root/third_party/Livox-SDK2/CMakeLists.txt"
cmake -S "$root/third_party/Livox-SDK2" -B "$root/build/platform_sdk" \
  -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$root/vendor_install/livox_sdk2"
cmake --build "$root/build/platform_sdk" --target livox_lidar_sdk_shared livox_lidar_sdk_static --parallel 2
cmake --install "$root/build/platform_sdk/sdk_core"
sdk_library="$(find "$root/vendor_install/livox_sdk2" -name liblivox_lidar_sdk_shared.so -print -quit)"
test -n "$sdk_library"
colcon build --base-paths src/drivers src/perception src/mapping src/bringup src/web src/chassis \
  --symlink-install --parallel-workers 2 --event-handlers console_cohesion+ \
  --cmake-args -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF \
  -DROS_EDITION=ROS2 -DDISTRO_ROS=humble \
  -DLIVOX_LIDAR_SDK_LIBRARY="$sdk_library" \
  -DLIVOX_LIDAR_SDK_INCLUDE_DIR="$root/vendor_install/livox_sdk2/include" \
  -DCMAKE_INSTALL_RPATH="$(dirname -- "$sdk_library")" \
  -DPython3_EXECUTABLE=/usr/bin/python3 -DPYTHON_EXECUTABLE=/usr/bin/python3

