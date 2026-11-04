#!/usr/bin/env bash
set -eo pipefail
root=/home/norco/algorithm_ws
cd "$root"
unset AMENT_PREFIX_PATH CMAKE_PREFIX_PATH COLCON_PREFIX_PATH ROS_PACKAGE_PATH
unset PYTHONPATH LD_LIBRARY_PATH
source /opt/ros/humble/setup.bash
test -f sources.lock.json
test -f logs/fetch_sources.complete
if [[ -f logs/build.complete ]]; then
  mv logs/build.complete logs/build.previous
fi
if [[ -f validation/offline_checks.passed ]]; then
  mv validation/offline_checks.passed validation/offline_checks.previous
fi
mapfile -t targets < validation/build_targets.txt
mapfile -t overrides < <(cut -f1 validation/build_packages.tsv)
export MAKEFLAGS=-j2
export CMAKE_BUILD_PARALLEL_LEVEL=2
colcon build --base-paths src --symlink-install --packages-up-to "${targets[@]}" \
  --parallel-workers 2 --allow-overriding "${overrides[@]}" \
  --event-handlers console_cohesion+ \
  --cmake-args -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF \
    -DPython3_EXECUTABLE=/usr/bin/python3 -DPYTHON_EXECUTABLE=/usr/bin/python3
touch logs/build.complete
