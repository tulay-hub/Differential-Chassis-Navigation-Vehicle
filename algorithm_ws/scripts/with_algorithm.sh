#!/usr/bin/env bash
# Execute one command with a clean ROS overlay selection.
set -eo pipefail
mode="${1:?Usage: with_algorithm.sh source|binary command [args...]}"
shift
case "$mode" in source|binary) ;; *) echo 'Expected source or binary' >&2; exit 2;; esac
if (( $# == 0 )); then echo 'A command is required' >&2; exit 2; fi
unset AMENT_PREFIX_PATH CMAKE_PREFIX_PATH COLCON_PREFIX_PATH ROS_PACKAGE_PATH
unset PYTHONPATH LD_LIBRARY_PATH PKG_CONFIG_PATH
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/snap/bin
export H7_ALGORITHM_MODE="$mode"
source /home/norco/h7_mapping_ws/scripts/env.sh
exec "$@"
