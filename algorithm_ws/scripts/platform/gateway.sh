#!/usr/bin/env bash
set -eo pipefail
source "$(dirname -- "${BASH_SOURCE[0]}")/env.sh"
exec "$H7_PLATFORM_ROOT/install/h7_web_gateway/lib/h7_web_gateway/gateway" \
  --runtime /run/h7-web-gateway \
  --navigation-cache /run/norco-navigation-view \
  --map-store "$H7_CAR_ROOT/data/map_workspace" \
  --export-directory "$H7_PLATFORM_ROOT/data/maps" \
  --job-db "$H7_CAR_ROOT/data/h7_gateway/jobs.sqlite3" \
  --log-directory "$H7_PLATFORM_ROOT/logs/platform" \
  --config "$H7_CAR_ROOT/config/base_controller.json" \
  --process-script "$H7_PLATFORM_ROOT/scripts/platform/component.sh"

