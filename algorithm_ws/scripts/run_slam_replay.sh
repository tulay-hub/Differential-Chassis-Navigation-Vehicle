#!/usr/bin/env bash
set -eo pipefail
root=/home/norco/algorithm_ws
variant="${1:?binary or source}"
case "$variant" in
  binary) export ROS_DOMAIN_ID=91 ;;
  source) export ROS_DOMAIN_ID=92 ;;
  *) exit 2 ;;
esac
unset AMENT_PREFIX_PATH CMAKE_PREFIX_PATH COLCON_PREFIX_PATH ROS_PACKAGE_PATH
unset PYTHONPATH LD_LIBRARY_PATH
source /opt/ros/humble/setup.bash
if [[ "$variant" == source ]]; then source "$root/install/local_setup.bash"; fi
export ROS_LOCALHOST_ONLY=1 H7_OFFLINE_TEST=1
export FASTRTPS_DEFAULT_PROFILES_FILE=/home/norco/h7_mapping_ws/src/h7_lidar_mapping/config/fastdds.xml
export RMW_FASTRTPS_PUBLICATION_MODE=ASYNCHRONOUS
out="$root/validation/$variant/slam"
mkdir -p "$out"
ros2 pkg prefix slam_toolbox > "$out/package_prefix.txt"
setsid ros2 run slam_toolbox async_slam_toolbox_node --ros-args -r __node:=slam_toolbox \
  --params-file /opt/ros/humble/share/slam_toolbox/config/mapper_params_online_async.yaml \
  --params-file /home/norco/h7_mapping_ws/src/h7_lidar_mapping/config/slam.yaml \
  -p use_sim_time:=true > "$out/slam.log" 2>&1 &
slam_pid=$!
cleanup() {
  kill -INT -- "-$slam_pid" 2>/dev/null || true
  for attempt in {1..50}; do
    if ! kill -0 "$slam_pid" 2>/dev/null; then break; fi
    sleep .1
  done
  kill -TERM -- "-$slam_pid" 2>/dev/null || true
  wait "$slam_pid" 2>/dev/null || true
}
trap cleanup EXIT
python3 "$root/scripts/replay_dataset.py" \
  --input "$root/artifacts/turn_audit_20261026.npz" \
  --output "$out" --rate 2.0
