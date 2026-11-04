#!/usr/bin/env bash
# Restores the prior gateway and telemetry entry points; leaves all maps intact.
set -eo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
source "$root/scripts/platform/env.sh"
if [[ -f "$root/validation/exclusive_migration/backup_path.txt" ]]; then
  echo "Legacy sensor startup was retired. Automatic legacy rollback is disabled; inspect the exclusive migration backup first." >&2
  exit 2
fi
python3 - <<'PY'
from car_base.h7_gateway_client import GatewayClient
activity=GatewayClient().call('activity')
if activity.get('active_job') or activity.get('operation_job') or activity.get('unresolved'):
    raise SystemExit('Finish or cancel the active web operation before rollback')
PY
sudo -n systemctl disable h7-platform.service h7-platform-telemetry.service h7-platform.target
sudo -n systemctl stop h7-platform.target h7-platform.service h7-platform-telemetry.service
sudo -n systemctl enable car-navigation-view.service h7-web-gateway.service
sudo -n systemctl start car-navigation-view.service h7-web-gateway.service

