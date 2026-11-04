#!/usr/bin/env bash
set -eo pipefail
navigation_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
source /opt/ros/humble/setup.bash
export FASTRTPS_DEFAULT_PROFILES_FILE="$navigation_root/config/lidar_fastdds.xml"
export RMW_FASTRTPS_PUBLICATION_MODE=ASYNCHRONOUS
exec /usr/bin/python3 -B "$navigation_root/scripts/navigation_view_bridge.py" "$@"
