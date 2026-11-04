#!/usr/bin/env bash
set -eo pipefail
fusion_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
source /opt/ros/humble/setup.bash
python3 "$fusion_root/scripts/initialize.py"
exec ros2 launch "$fusion_root/launch/fusion.launch.py"
