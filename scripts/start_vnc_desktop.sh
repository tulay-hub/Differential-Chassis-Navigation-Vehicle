#!/usr/bin/env bash
set -euo pipefail
export XAUTHORITY=/run/user/$(id -u)/gdm/Xauthority
for task_attempt in $(seq 1 30); do
  if [[ -r "$XAUTHORITY" ]]; then
    for task_socket in /tmp/.X11-unix/X*; do
      [[ -S "$task_socket" ]] || continue
      export DISPLAY=":${task_socket##*X}"
      if /usr/bin/xdpyinfo >/dev/null 2>&1; then
        /usr/bin/python3 -B /home/norco/car_controller/scripts/vnc_clipboard_bridge.py >/dev/null 2>&1 &
        exec /usr/bin/x11vnc -norc -display "$DISPLAY" -auth "$XAUTHORITY" \
          -localhost -no6 -rfbport 5900 -rfbauth /home/norco/.vnc/norco-desktop.passwd \
          -forever -shared -noshm -noxdamage -repeat
      fi
    done
  fi
  sleep 2
done
exit 1
