#!/usr/bin/env bash
set -eo pipefail
source "$(dirname -- "${BASH_SOURCE[0]}")/env.sh"
exec /usr/bin/python3 "$H7_PLATFORM_ROOT/scripts/platform/ctl.py" "$@"

