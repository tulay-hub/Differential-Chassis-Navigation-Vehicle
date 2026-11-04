#!/usr/bin/env bash
set -eo pipefail
car_project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
source /home/norco/h7_mapping_ws/scripts/env.sh
exec /usr/bin/python3 -B "$car_project_root/scripts/h7_web_gateway.py" "$@"
