#!/usr/bin/env bash
# Fixed command allow-list. The ROS map argument is independently validated by the gateway.
set -eo pipefail
h7_root=/home/norco/h7_mapping_ws
source "$h7_root/scripts/env.sh"
case "${1:-}" in
  driver)
    [[ $# -eq 1 ]] || exit 2
    exec bash "$h7_root/scripts/start_driver.sh"
    ;;
  preflight)
    [[ $# -eq 1 ]] || exit 2
    exec ros2 run h7_lidar_mapping preflight --mode point --seconds 6
    ;;
  fusion)
    [[ $# -eq 1 ]] || exit 2
    exec ros2 launch h7_lidar_mapping fusion.launch.py mode:=point rviz:=false
    ;;
  scan)
    [[ $# -eq 1 ]] || exit 2
    exec ros2 run pointcloud_to_laserscan pointcloud_to_laserscan_node --ros-args \
      -r __node:=pointcloud_to_laserscan --params-file "$h7_root/src/h7_lidar_mapping/config/scan.yaml" \
      -r cloud_in:=/points_merged -r scan:=/scan_merged
    ;;
  mapping)
    [[ $# -eq 1 ]] || exit 2
    exec ros2 run slam_toolbox async_slam_toolbox_node --ros-args -r __node:=slam_toolbox \
      --params-file /opt/ros/humble/share/slam_toolbox/config/mapper_params_online_async.yaml \
      --params-file "$h7_root/src/h7_lidar_mapping/config/slam.yaml"
    ;;
  localization)
    [[ $# -eq 2 && "$2" =~ ^/home/norco/h7_mapping_ws/maps/webmap_[a-f0-9]{32}_r[0-9]{4,}\.yaml$ && -f "$2" ]] || exit 2
    exec bash "$h7_root/scripts/start_localization.sh" "$2"
    ;;
  navigation)
    [[ $# -eq 1 ]] || exit 2
    exec bash "$h7_root/scripts/start_navigation.sh"
    ;;
  *) echo 'unsupported gateway process' >&2; exit 2 ;;
esac
