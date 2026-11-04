#!/usr/bin/env bash
# Read-only RViz display for the managed platform; does not start ROS algorithms.
set -eo pipefail
[[ $# -eq 0 ]] || { echo "Usage: bash scripts/platform/rviz.sh" >&2; exit 2; }
source "$(dirname -- "${BASH_SOURCE[0]}")/env.sh"
if [[ -z "${DISPLAY:-}" && -z "${WAYLAND_DISPLAY:-}" ]]; then
  echo "Open a terminal in the board VNC desktop and run this command there." >&2
  exit 2
fi
# Visualization-only frame labels; algorithms continue using their original topics.
relay_pid=''
rviz_pid=''
cleanup() {
  [[ -z "$rviz_pid" ]] || kill "$rviz_pid" 2>/dev/null || true
  [[ -z "$relay_pid" ]] || kill "$relay_pid" 2>/dev/null || true
  [[ -z "$rviz_pid" ]] || wait "$rviz_pid" 2>/dev/null || true
  [[ -z "$relay_pid" ]] || wait "$relay_pid" 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
python3 "$H7_PLATFORM_ROOT/scripts/platform/rviz_raw_clouds.py" &
relay_pid=$!
rviz2 -d "$H7_PLATFORM_ROOT/src/bringup/h7_platform_bringup/config/mapping/mapping.rviz" &
rviz_pid=$!
wait "$rviz_pid"
