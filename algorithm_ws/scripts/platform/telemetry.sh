#!/usr/bin/env bash
set -eo pipefail
source "$(dirname -- "${BASH_SOURCE[0]}")/env.sh"
exec "$H7_PLATFORM_ROOT/install/h7_telemetry/lib/h7_telemetry/view" --config "$H7_PLATFORM_ROOT/src/bringup/h7_platform_bringup/config/web/navigation_view.json"

