#!/usr/bin/env bash
set -eo pipefail
root=/home/norco/algorithm_ws
export ROS_DOMAIN_ID=93 ROS_LOCALHOST_ONLY=1 H7_FIFO_TEST=1
source /home/norco/h7_mapping_ws/scripts/env.sh
out="$root/validation/lidar_20hz_20261028/fifo_regression"
test_args=()
if [[ "${H7_HEIGHT_WINDOW_TEST:-0}" == 1 ]]; then
 out="$root/validation/lidar_20hz_20261028/height_window_regression"
 test_args+=(--alternating-height --timestamp-jitter)
fi
mkdir -p "$out"
setsid ros2 run h7_lidar_fusion_cpp dual_fusion_cpp --ros-args \
 --params-file /home/norco/h7_mapping_ws/src/h7_lidar_mapping/config/fusion.yaml \
 -p use_sim_time:=true > "$out/fusion.log" 2>&1 &
fusion_pid=$!
cleanup() {
 kill -INT -- "-$fusion_pid" 2>/dev/null || true
 for i in {1..30}; do
  if ! kill -0 "$fusion_pid" 2>/dev/null; then break; fi
  sleep .1
 done
 kill -TERM -- "-$fusion_pid" 2>/dev/null || true
 wait "$fusion_pid" 2>/dev/null || true
}
trap cleanup EXIT
python3 "$root/scripts/fifo_regression.py" --output "$out" "${test_args[@]}"
