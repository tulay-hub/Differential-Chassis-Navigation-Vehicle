#!/usr/bin/env bash
# Fixed component entry points. No arbitrary command or shell argument forwarding.
set -eo pipefail
source "$(dirname -- "${BASH_SOURCE[0]}")/env.sh"
case "${1:-}" in
  driver|preflight|fusion|scan|mapping|navigation|odometry)
    [[ $# -eq 1 ]] || exit 2 ;;
  localization)
    [[ $# -eq 2 ]] || exit 2 ;;
  *) echo 'Unknown platform component' >&2; exit 2 ;;
esac
share="$H7_PLATFORM_ROOT/install/h7_platform_bringup/share/h7_platform_bringup"
case "$1" in
  driver) exec "$H7_PLATFORM_ROOT/install/livox_ros_driver2/lib/livox_ros_driver2/livox_ros_driver2_node" --ros-args \
      -r __node:=livox_lidar_publisher -p xfer_format:=0 -p multi_topic:=1 -p data_src:=0 \
      -p publish_freq:=20.0 -p output_data_type:=0 -p frame_id:=livox_frame \
      -p user_config_path:="$share/config/lidar/MID360s_config.json" -p cmdline_input_bd_code:=livox0000000001 ;;
  preflight) exec ros2 run h7_lidar_checks preflight --mode point --seconds 6 ;;
  fusion) exec "$H7_PLATFORM_ROOT/install/h7_lidar_fusion_cpp/lib/h7_lidar_fusion_cpp/dual_fusion_cpp" --ros-args \
      -r __node:=dual_lidar_fusion --params-file "$share/config/fusion/fusion.yaml" ;;
  scan) exec /opt/ros/humble/lib/pointcloud_to_laserscan/pointcloud_to_laserscan_node --ros-args \
      -r __node:=pointcloud_to_laserscan --params-file "$share/config/scan/scan.yaml" \
      -r cloud_in:=/points_merged -r scan:=/scan_merged ;;
  mapping) exec ros2 launch h7_platform_bringup mapping.launch.py ;;
  odometry) exec "$H7_PLATFORM_ROOT/install/h7_odometry/lib/h7_odometry/raw_encoder" ;;
  localization)
    python3 - "$2" "$H7_PLATFORM_ROOT/data/maps" <<'PY'
import re,sys
from pathlib import Path
p=Path(sys.argv[1]).resolve(strict=True)
root=Path(sys.argv[2]).resolve(strict=True)
if p.parent!=root or not re.fullmatch(r'webmap_[a-f0-9]{32}_r[0-9]{4,}\.yaml',p.name):
    raise SystemExit('Expected a map revision exported by the web map store')
PY
    exec ros2 launch h7_platform_bringup localization.launch.py map:="$2" ;;
  navigation)
    python3 "$H7_PLATFORM_ROOT/scripts/platform/verify_localization.py" --seconds 8 --require-pose
    python3 "$H7_PLATFORM_ROOT/scripts/platform/guard.py" navigation
    exec ros2 launch h7_platform_bringup navigation.launch.py ;;
esac

