#!/usr/bin/env bash
# Source this file; ROS-generated environment files are not nounset-safe.
H7_MAPPING_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
H7_ROS_DISTRO="${H7_ROS_DISTRO:-humble}"
H7_ALGORITHM_ROOT=/home/norco/algorithm_ws
if [[ -z "${H7_ALGORITHM_MODE:-}" ]]; then
  H7_ALGORITHM_MODE=binary
  if [[ -f "$H7_ALGORITHM_ROOT/config/default_mode" ]]; then
    read -r H7_ALGORITHM_MODE < "$H7_ALGORITHM_ROOT/config/default_mode"
  fi
fi
case "$H7_ALGORITHM_MODE" in
  binary)
    if [[ "${AMENT_PREFIX_PATH:-}" == *"$H7_ALGORITHM_ROOT/install/"* ]]; then
      echo 'Binary mode needs a clean shell: use algorithm_ws/scripts/with_algorithm.sh binary ...' >&2
      return 2
    fi
    ;;
  source)
    if [[ ! -f "$H7_ALGORITHM_ROOT/validation/offline_checks.passed" ]]; then
      echo 'Source overlay has not passed its offline checks' >&2
      return 2
    fi
    ;;
  *) echo 'H7_ALGORITHM_MODE must be binary or source' >&2; return 2;;
esac
source "/opt/ros/$H7_ROS_DISTRO/setup.bash"
if [[ "$H7_ALGORITHM_MODE" == source ]]; then
  source "$H7_ALGORITHM_ROOT/install/local_setup.bash"
fi
# local_setup preserves the selected underlay; setup would restore its old chain.
source "$H7_MAPPING_ROOT/install/local_setup.bash"
export H7_ALGORITHM_MODE
export ROS_DOMAIN_ID="${ROS_DOMAIN_ID:-0}"
export ROS_LOCALHOST_ONLY="${ROS_LOCALHOST_ONLY:-0}"
export FASTRTPS_DEFAULT_PROFILES_FILE="${FASTRTPS_DEFAULT_PROFILES_FILE:-$H7_MAPPING_ROOT/src/h7_lidar_mapping/config/fastdds.xml}"
