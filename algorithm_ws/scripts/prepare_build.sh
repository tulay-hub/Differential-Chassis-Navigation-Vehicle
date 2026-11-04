#!/usr/bin/env bash
set -eo pipefail
cd /home/norco/algorithm_ws
source /opt/ros/humble/setup.bash
for attempt in {1..120}; do
  if [[ -f logs/fetch_sources.complete ]]; then break; fi
  sleep 2
done
test -f logs/fetch_sources.complete
targets=(slam_toolbox nav2_amcl nav2_map_server nav2_lifecycle_manager
  nav2_controller nav2_planner nav2_bt_navigator nav2_navfn_planner
  nav2_regulated_pure_pursuit_controller nav2_velocity_smoother
  nav2_behaviors nav2_rviz_plugins)
colcon list --base-paths src --packages-up-to "${targets[@]}" --topological-order \
  > validation/build_packages.tsv
mapfile -t paths < <(cut -f2 validation/build_packages.tsv)
printf '%s\n' "${targets[@]}" > validation/build_targets.txt
rosdep install --from-paths "${paths[@]}" --ignore-src --rosdistro humble \
  -t build -t buildtool -t build_export -t buildtool_export -t exec --simulate \
  > validation/dependency_plan.txt 2>&1
touch logs/dependency_plan.complete
