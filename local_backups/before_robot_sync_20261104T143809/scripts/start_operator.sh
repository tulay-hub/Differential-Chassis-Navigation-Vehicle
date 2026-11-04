#!/usr/bin/env bash
set -euo pipefail
CAR_PROJECT_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 -B "$CAR_PROJECT_ROOT/scripts/start_operator.py" "$@"
