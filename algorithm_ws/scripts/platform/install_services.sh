#!/usr/bin/env bash
# Install units only. Activation is a separate, checked migration step.
set -eo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
[[ "$root" == /home/norco/algorithm_ws ]] || { echo 'Unexpected deployment root' >&2; exit 2; }
for name in h7-platform.service h7-platform-telemetry.service h7-platform-lidar.service h7-platform-odometry.service h7-platform-fusion.service h7-platform-scan.service h7-platform.target; do
  sudo -n install -m 0644 "$root/deployment/platform/$name" "/etc/systemd/system/$name"
done
sudo -n systemctl daemon-reload
systemd-analyze verify "$root/deployment/platform/h7-platform.service" \
  "$root/deployment/platform/h7-platform-telemetry.service" "$root/deployment/platform/h7-platform.target"

