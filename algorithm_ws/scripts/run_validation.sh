#!/usr/bin/env bash
# Run only while domains 91 and 92 are otherwise unused on this board.
set -eo pipefail
root=/home/norco/algorithm_ws
for variant in binary source; do
  bash "$root/scripts/run_slam_replay.sh" "$variant"
  bash "$root/scripts/run_nav_test.sh" "$variant"
done
/usr/bin/python3 "$root/scripts/compare_replay.py"
/usr/bin/python3 "$root/scripts/accept_offline.py"
for variant in binary source; do
  bash "$root/scripts/with_algorithm.sh" "$variant" /usr/bin/python3 \
    "$root/scripts/check_overlay.py" --output "$root/validation/overlay_$variant.json"
done
