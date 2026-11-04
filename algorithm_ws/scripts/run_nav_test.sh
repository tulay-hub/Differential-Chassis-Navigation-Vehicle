#!/usr/bin/env bash
set -eo pipefail
root=/home/norco/algorithm_ws
variant="${1:?binary or source}"
case "$variant" in
 binary) export ROS_DOMAIN_ID=91;;
 source) export ROS_DOMAIN_ID=92;;
 *) exit 2;;
esac
unset AMENT_PREFIX_PATH CMAKE_PREFIX_PATH COLCON_PREFIX_PATH ROS_PACKAGE_PATH
unset PYTHONPATH LD_LIBRARY_PATH
source /opt/ros/humble/setup.bash
if [[ "$variant" == source ]]; then source "$root/install/local_setup.bash"; fi
export ROS_LOCALHOST_ONLY=1 H7_OFFLINE_TEST=1
export FASTRTPS_DEFAULT_PROFILES_FILE=/home/norco/h7_mapping_ws/src/h7_lidar_mapping/config/fastdds.xml
export H7_TEST_OUTPUT="$root/validation/$variant/nav"
mkdir -p "$H7_TEST_OUTPUT"
python3 "$root/scripts/prepare_nav_fixture.py" --output "$H7_TEST_OUTPUT" \
 --map "$root/artifacts/fixtures/test05.yaml"
for pkg in nav2_amcl nav2_map_server nav2_controller nav2_planner nav2_bt_navigator nav2_velocity_smoother; do
 echo "$pkg $(ros2 pkg prefix "$pkg")"
done > "$H7_TEST_OUTPUT/package_prefixes.txt"
setsid ros2 launch "$root/scripts/nav_test.launch.py" > "$H7_TEST_OUTPUT/nav.log" 2>&1 &
nav_pid=$!
cleanup() {
 kill -INT -- "-$nav_pid" 2>/dev/null || true
 for attempt in {1..50}; do
  if ! kill -0 "$nav_pid" 2>/dev/null; then break; fi
  sleep .1
 done
 kill -TERM -- "-$nav_pid" 2>/dev/null || true
 wait "$nav_pid" 2>/dev/null || true
}
trap cleanup EXIT
python3 "$root/scripts/nav_smoke.py" --output "$H7_TEST_OUTPUT"
